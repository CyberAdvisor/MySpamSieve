"""
Shared utilities for My Spam Sieve, a Gmail Spam folder cleaner.

Uses plain IMAP (to read/trash Spam) and SMTP (to send the digest),
authenticated with a Gmail address + an App Password -- no OAuth, no
Google Cloud Console setup required.

Used by sweep.py (deletes matching spam) and digest.py (sends the daily
summary).

Version: 1.1.6

Change log:
  - v1.1.6 (2026-12-12): Messages that point to the documentation now name
    a step in the new INSTALL.md or a named section of README.md, since the
    README's numbered setup sections moved to INSTALL.md.
  - v1.1.0 (2026-12-12): Docstring names the project My Spam Sieve.
    Safer config handling: a rule with a missing, empty or non-text
    pattern is skipped (an empty pattern used to match every message), a
    non-true/false 'enabled' value disables the rule, non-object rules are
    skipped, and duplicate rule names are reported. match_rule() returns
    the matched rule itself, so each rule's own perm_delete is applied
    (get_rule_perm_delete() looked rules up by name and could apply another
    rule's setting). load_config()/load_credentials() stop with a plain
    message for a missing file, invalid JSON or the wrong shape.
    save_config() writes atomically. read_log_entries() skips and reports
    an unreadable log.jsonl line instead of stopping the digest. Added
    select_spam_folder(), which finds Spam by its \\Junk flag (for
    "[Google Mail]" accounts), and run_safely(), which records why a run
    stopped in errors.log, in plain words, so the next digest reports it.
  - v1.0.8 (2026-11-19): Docstrings for compile_rules(), match_message(),
    and extract_fields() now list the 'to' field alongside subject/from/body.
  - v1.0.7 (2026-11-19): permanently_delete_message() now expunges only the
    target message (UID EXPUNGE) instead of every \\Deleted-flagged message
    in Spam. clear_error_log() now removes only the lines a digest reported,
    keeping anything logged during the digest run. Added get_bool_setting()
    for validated top-level true/false settings (replaces
    get_spam_domain_perm_delete()). Removed unused state.json handling
    (STATE_PATH, load_state(), save_state()).
  - v1.0.5 (2026-08-17): Exposed the project version to operational logs and
    digest output so each recorded action identifies its release.
  - v1.0.4 (2026-08-17): Synchronized module version metadata for the
    release that makes Spam Domain deletions honor the configured recovery
    policy and treats non-definitive DNS failures as inconclusive.
  - v1.0.1 (2026-08-13): Removed unused rules_need_body() -- it was never
    called anywhere in the codebase (sweep.py always decodes the full
    body via extract_fields() regardless of whether any rule needs it,
    so the early-skip optimization the function was meant to enable was
    never actually wired up).
"""
import html
import imaplib
import json
import logging
import os
import re
import smtplib
import socket
import ssl
import sys
import tempfile
import traceback
from dataclasses import dataclass
from datetime import datetime
from email import message_from_bytes
from email.errors import HeaderParseError
from email.header import decode_header
from email.message import Message
from email.utils import parseaddr
from typing import Optional
from zoneinfo import ZoneInfo

IMAP_HOST = "imap.gmail.com"
IMAP_PORT = 993
SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 465

# Fallback only: select_spam_folder() looks the folder up by its \\Junk
# flag, since some accounts (e.g. UK and German) call it "[Google Mail]/Spam".
SPAM_FOLDER = '"[Gmail]/Spam"'

VALID_FIELDS = {"subject", "from", "to", "body"}

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CREDENTIALS_PATH = os.path.join(BASE_DIR, "credentials.json")
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
LOG_JSONL_PATH = os.path.join(BASE_DIR, "log.jsonl")
ERROR_LOG_PATH = os.path.join(BASE_DIR, "errors.log")
RUN_LOG_PATH = os.path.join(BASE_DIR, "run.log")
VERSION_PATH = os.path.join(BASE_DIR, "VERSION")


def load_project_version(path: str = VERSION_PATH) -> str:
    """Return the canonical release version from VERSION.

    The value is included in operational logs and digest output so behavior
    can be traced to the exact code release that produced it.
    """
    with open(path, "r", encoding="utf-8") as f:
        version = f.read().strip()
    if not version:
        raise RuntimeError(f"VERSION is empty at {path}.")
    return version


PROJECT_VERSION = load_project_version()

# Errors go to a dedicated file so a broken rule or connection hiccup never
# gets lost in stdout when run as a background automation.
logging.basicConfig(
    filename=ERROR_LOG_PATH,
    level=logging.WARNING,
    format=f"%(asctime)s %(levelname)s version={PROJECT_VERSION} %(message)s",
)
logger = logging.getLogger("gmail_spam_cleaner")

MOUNTAIN_TZ = ZoneInfo("America/Denver")


class UserFacingError(RuntimeError):
    """A problem the user can fix themselves. The message says, in plain
    words, what is wrong and what to do; run_safely() records it as-is."""


def local_timestamp() -> str:
    """Current time in Mountain Time, formatted for log lines, e.g.
    '2026-07-19 08:00 MDT'. Automatically shows MDT or MST depending on
    the time of year -- America/Denver handles the daylight saving
    transition correctly, no manual offset math needed."""
    return datetime.now(MOUNTAIN_TZ).strftime("%Y-%m-%d %H:%M %Z")


def local_date() -> str:
    """Current date in Mountain Time, formatted as YYYY-MM-DD (e.g.
    '2026-07-19'). Used for the config.json 'last_hit' field -- see
    record_rule_hit()."""
    return datetime.now(MOUNTAIN_TZ).strftime("%Y-%m-%d")


@dataclass
class CompiledRule:
    name: str
    field: str
    pattern: re.Pattern
    perm_delete: bool = False


# ---------------------------------------------------------------------------
# Config / rules
# ---------------------------------------------------------------------------

def load_config(path: str = CONFIG_PATH) -> dict:
    """Load and shape-check config.json.

    A missing file, invalid JSON, or the wrong shape (not a { ... } object,
    or "rules" not a list) is a hard stop with a plain-words
    UserFacingError -- there's nothing safe to run without a usable config.
    Individual bad rules are handled later, by compile_rules().
    """
    if not os.path.exists(path):
        raise UserFacingError(
            f"config.json is missing from {BASE_DIR}. Create it from the example "
            "(cp config.json.example config.json) -- see INSTALL.md, step 6."
        )
    with open(path, "r", encoding="utf-8") as f:
        try:
            config = json.load(f)
        except json.JSONDecodeError as e:
            raise UserFacingError(
                f"config.json is not valid JSON: {e.msg} at line {e.lineno}, column {e.colno}. "
                "Fix that spot (a missing comma or quote is the usual cause) -- "
                "compare with config.json.example and the Rules section of README.md."
            ) from e
    if not isinstance(config, dict):
        raise UserFacingError(
            "config.json must be one { ... } object holding your settings and a "
            '"rules" list, as in config.json.example -- see the Rules section of README.md.'
        )
    if not isinstance(config.get("rules", []), list):
        raise UserFacingError(
            'In config.json, "rules" must be a list in square brackets [ ... ], '
            "as in config.json.example -- see the Rules section of README.md."
        )
    return config


def save_config(config: dict, path: str = CONFIG_PATH) -> None:
    """Write config back to config.json, matching the file's original
    2-space-indent style. Used by sweep.py to persist 'last_hit' updates
    (see record_rule_hit()) -- config.json is otherwise hand-edited by the
    user, so this is only called when a rule was actually hit this run.

    Writes to a temporary file in the same folder and then swaps it in, so
    a crash or sleep mid-write can never leave config.json half-written.
    """
    folder = os.path.dirname(path) or "."
    try:
        mode = os.stat(path).st_mode & 0o777
    except OSError:
        mode = 0o644
    fd, tmp_path = tempfile.mkstemp(dir=folder, prefix=".config.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise


def record_rule_hit(config: dict, rule_name: str, date_str: str) -> bool:
    """Set 'last_hit' = date_str on the config.json rule named rule_name.

    Returns True only if this actually changed the stored value -- if the
    rule already has last_hit == date_str (e.g. hit more than once in the
    same run, or hit again later the same day in a separate run),
    returns False so sweep.py doesn't rewrite config.json for a no-op
    change. Also returns False if rule_name has no corresponding
    config.json entry -- e.g. the hardcoded "Spam Domain" check.
    """
    for rule in config.get("rules", []):
        if isinstance(rule, dict) and rule.get("name") == rule_name:
            if rule.get("last_hit") == date_str:
                return False
            rule["last_hit"] = date_str
            return True
    return False


def get_bool_setting(config: dict, key: str) -> bool:
    """Read a top-level true/false setting from config.json, e.g.
    'spam_domain_perm_delete' or 'rule_deleted_summary_only'.

    Missing means False. Any non-boolean value (e.g. the string "false",
    which would otherwise be truthy) is logged and treated as False -- the
    safe default, so a config mistake can never silently escalate to
    permanent, unrecoverable deletion."""
    value = config.get(key, False)
    if not isinstance(value, bool):
        logger.warning("'%s' must be true/false, got %r -- defaulting to false", key, value)
        return False
    return value


def compile_rules(config: dict) -> list[CompiledRule]:
    """Validate and compile every enabled rule's regex (field in
    subject/from/to/body + pattern).

    A rule that isn't a { ... } object, has a bad field name, or has a
    missing, empty, non-text or uncompilable pattern is logged to
    errors.log and skipped -- it never silently matches everything (an
    empty pattern would match every message), and it never crashes the
    whole sweep.

    "enabled" defaults to true when omitted. Any value other than true or
    false (e.g. the string "false", which would otherwise be truthy) is
    logged and the rule is treated as disabled -- the safe side.

    Two enabled rules with the same name are both kept (each applies its
    own perm_delete -- see match_rule()), but a warning is logged because
    last_hit and the digest can't tell them apart.

    Optional "perm_delete" (bool): if true, a match permanently deletes
    the message instead of moving it to Trash. Defaults to False. Any
    non-boolean value is logged and treated as False -- a config mistake
    must never silently escalate a rule to irreversible deletion.
    """
    compiled = []
    seen_names = set()
    for index, rule in enumerate(config.get("rules", []), start=1):
        if not isinstance(rule, dict):
            logger.warning(
                "Skipping rule #%d in config.json: each rule must be a { ... } object "
                "like the examples in config.json.example (the Rules section of README.md)", index,
            )
            continue

        name = rule.get("name", f"<unnamed rule #{index}>")

        enabled = rule.get("enabled", True)
        if not isinstance(enabled, bool):
            logger.warning(
                "Rule '%s' is not running: 'enabled' must be true or false without quotes, "
                "got %r -- treated as disabled. Fix it in config.json (the Rules section of README.md)",
                name, enabled,
            )
            continue
        if not enabled:
            continue

        field = rule.get("field")

        if field not in VALID_FIELDS:
            logger.warning(
                "Skipping rule '%s': field '%s' must be one of %s",
                name, field, sorted(VALID_FIELDS),
            )
            continue

        pattern_str = rule.get("pattern")
        if not isinstance(pattern_str, str) or not pattern_str:
            logger.warning(
                "Skipping rule '%s': 'pattern' must be a non-empty regex in quotes, got %r "
                "(an empty pattern would match every message). Fix it in config.json (the Rules section of README.md)",
                name, pattern_str,
            )
            continue
        try:
            pattern = re.compile(pattern_str, re.IGNORECASE)
        except re.error as e:
            logger.warning(
                "Skipping rule '%s': its pattern '%s' is not a valid regex (%s). "
                "Fix it in config.json (the Rule examples section of README.md)", name, pattern_str, e,
            )
            continue

        perm_delete = rule.get("perm_delete", False)
        if not isinstance(perm_delete, bool):
            logger.warning(
                "Rule '%s': 'perm_delete' must be true/false, got %r -- defaulting to false (Trash, not permanent)",
                name, perm_delete,
            )
            perm_delete = False

        if name in seen_names:
            logger.warning(
                "Two enabled rules are named '%s' in config.json: each still uses its own "
                "perm_delete, but give them different names so last_hit and the digest "
                "can tell them apart", name,
            )
        seen_names.add(name)

        compiled.append(CompiledRule(name=name, field=field, pattern=pattern, perm_delete=perm_delete))

    return compiled


def match_rule(fields: dict, rules: list[CompiledRule]) -> Optional[CompiledRule]:
    """Return the first rule that matches, or None.

    Returns the rule itself (not just its name) so the caller applies that
    exact rule's perm_delete -- looking a rule up again by name could pick
    a different rule that happens to share the name.

    `fields` is a dict with keys subject/from/to/body (values may be empty
    strings if unavailable).
    """
    for rule in rules:
        value = fields.get(rule.field, "") or ""
        if rule.pattern.search(value):
            return rule
    return None


def match_message(fields: dict, rules: list[CompiledRule]) -> Optional[str]:
    """Return the name of the first rule that matches, or None."""
    rule = match_rule(fields, rules)
    return rule.name if rule else None


# ---------------------------------------------------------------------------
# Credentials / connections
# ---------------------------------------------------------------------------

def load_credentials() -> dict:
    """Load {"email": ..., "app_password": ...} from credentials.json."""
    if not os.path.exists(CREDENTIALS_PATH):
        raise UserFacingError(
            f"credentials.json is missing from {BASE_DIR}. Create it from the example "
            "(cp credentials.json.example credentials.json) with your Gmail address and "
            "app password -- see INSTALL.md, steps 3 and 5."
        )
    with open(CREDENTIALS_PATH, "r", encoding="utf-8") as f:
        try:
            creds = json.load(f)
        except json.JSONDecodeError as e:
            raise UserFacingError(
                f"credentials.json is not valid JSON: {e.msg} at line {e.lineno}, column {e.colno}. "
                "Compare it with credentials.json.example -- see INSTALL.md, step 5."
            ) from e

    if (not isinstance(creds, dict)
            or not isinstance(creds.get("email"), str) or not creds.get("email")
            or not isinstance(creds.get("app_password"), str) or not creds.get("app_password")):
        raise UserFacingError(
            'credentials.json must contain both "email" and "app_password" as text in quotes, '
            "as in credentials.json.example -- see INSTALL.md, step 5."
        )

    return creds


def get_imap_connection() -> imaplib.IMAP4_SSL:
    """Open and log in an IMAP connection to Gmail."""
    creds = load_credentials()
    imap = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT)
    imap.login(creds["email"], creds["app_password"])
    return imap


def get_smtp_connection() -> smtplib.SMTP_SSL:
    """Open and log in an SMTP connection to Gmail."""
    creds = load_credentials()
    smtp = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT)
    smtp.login(creds["email"], creds["app_password"])
    return smtp


# One line of an IMAP LIST reply: (flags) "delimiter" mailbox-name
_LIST_LINE_RE = re.compile(r'^\((?P<flags>[^)]*)\) (?:"(?:[^"\\]|\\.)*"|NIL) (?P<name>.+)$')


def find_spam_folder(imap) -> str:
    """Return the quoted name of the account's Spam folder.

    Gmail marks Spam with the \\Junk special-use flag in its LIST reply.
    Looking it up that way works for accounts whose folders are called
    "[Google Mail]/..." (e.g. UK and German accounts) as well as
    "[Gmail]/...". Falls back to SPAM_FOLDER if the lookup fails.
    """
    try:
        status, lines = imap.list()
    except imaplib.IMAP4.error as e:
        logger.warning("Could not list Gmail folders (%s) -- trying %s", e, SPAM_FOLDER)
        return SPAM_FOLDER
    if status == "OK":
        for line in lines or []:
            if not isinstance(line, bytes):
                continue
            match = _LIST_LINE_RE.match(line.decode("utf-8", "replace"))
            if match and "\\junk" in match.group("flags").lower().split():
                name = match.group("name").strip()
                return name if name.startswith('"') else f'"{name}"'
    return SPAM_FOLDER


def select_spam_folder(imap) -> str:
    """Find and select the Spam folder; return its quoted name.

    Raises UserFacingError, in plain words, if it can't be opened.
    """
    folder = find_spam_folder(imap)
    status, _ = imap.select(folder)
    if status != "OK":
        raise UserFacingError(
            f"Could not open the Gmail Spam folder ({folder}). Check that IMAP is on in "
            "Gmail settings and that the Spam label is shown in IMAP "
            "(Settings > Labels > Spam > Show in IMAP) -- see INSTALL.md, step 4."
        )
    return folder


def trash_message(imap, uid: bytes) -> bool:
    """Move a message out of Spam and into Trash on Gmail.

    Uses Gmail's IMAP label extension (X-GM-LABELS) to add the \\Trash
    label and remove the \\Spam label directly, in one checked round trip
    each. This is more reliable than the classic copy-to-Trash-folder +
    flag-\\Deleted + expunge sequence, because that sequence has a silent
    failure mode: if the STORE \\Deleted call isn't checked and happens to
    fail, the message ends up copied into Trash *without* ever being
    removed from Spam -- so it appears "deleted" in the log but is still
    sitting in Spam.

    Returns True only if BOTH label operations report OK. If either one
    fails, the caller should NOT count the message as deleted.
    """
    status_add, _ = imap.uid("store", uid, "+X-GM-LABELS", "(\\Trash)")
    status_remove, _ = imap.uid("store", uid, "-X-GM-LABELS", "(\\Spam)")
    return status_add == "OK" and status_remove == "OK"


def permanently_delete_message(imap, uid: bytes) -> bool:
    """Permanently delete a message while it is in the Spam folder.

    IRREVERSIBLE -- there is no 30-day Trash recovery window for a message
    deleted this way, unlike trash_message(). Per Gmail's documented IMAP
    behavior, deleting a message (flag \\Deleted + expunge) while it is
    currently in the Spam or Trash label causes true permanent deletion;
    doing the same from any other label just removes that label and
    leaves the message in All Mail. This function assumes the caller has
    the Spam folder selected (see select_spam_folder()) when it's called.

    Uses UID EXPUNGE (UIDPLUS extension, supported by Gmail) so only this
    message is expunged -- a plain EXPUNGE would also remove any other
    message in Spam left flagged \\Deleted (e.g. by an earlier run whose
    expunge failed), with no log entry for it.

    Returns True only if BOTH the flag and expunge operations report OK.
    """
    store_status, _ = imap.uid("store", uid, "+FLAGS", "(\\Deleted)")
    if store_status != "OK":
        return False
    expunge_status, _ = imap.uid("expunge", uid)
    return expunge_status == "OK"


# ---------------------------------------------------------------------------
# Message parsing
# ---------------------------------------------------------------------------

def parse_message(raw_bytes: bytes) -> Message:
    """Parse raw RFC822 bytes (as returned by an IMAP FETCH) into an
    email.message.Message."""
    return message_from_bytes(raw_bytes)


def _safe_decode(data: bytes, charset: str) -> str:
    """Decode bytes using the given charset, falling back gracefully if the
    charset name isn't a real Python codec.

    Some mail servers (Gmail included) label parts with placeholder charset
    names like 'unknown-8bit' or 'x-unknown' that aren't valid codecs --
    Python raises LookupError for these rather than a decode error. In that
    case, or if the named codec simply fails, fall back to utf-8 and then
    latin-1 (which never fails, since every byte value is a valid latin-1
    code point), always replacing undecodable bytes rather than crashing.
    """
    charset = charset or "utf-8"
    for candidate in (charset, "utf-8", "latin-1"):
        try:
            return data.decode(candidate, errors="replace")
        except (LookupError, UnicodeDecodeError):
            continue
    # Should be unreachable since latin-1 always succeeds, but guard anyway.
    return data.decode("latin-1", errors="replace")


def _decode_header_value(value: str) -> str:
    """Decode a possibly MIME-encoded header (e.g. '=?UTF-8?B?...?=') into
    a plain string.

    Some spam messages contain malformed encoded-words -- e.g. base64 data
    with invalid padding -- which makes Python's decode_header() raise
    HeaderParseError instead of degrading gracefully. In that case (or any
    other decoding failure), fall back to the raw header text rather than
    crashing; it's still usable for regex matching even if it
    isn't fully "cleaned" of encoding artifacts.
    """
    if not value:
        return ""
    try:
        parts = decode_header(value)
    except (HeaderParseError, ValueError):
        return value

    decoded = []
    for text, charset in parts:
        if isinstance(text, bytes):
            decoded.append(_safe_decode(text, charset))
        else:
            decoded.append(text)
    return "".join(decoded)


def _extract_body_text(msg: Message) -> str:
    """Walk a parsed email message (single-part or multipart) and return its
    text content for regex matching.

    Concatenates BOTH text/plain and text/html content -- not just
    whichever comes first. Some spam messages include a garbage/decoy
    text/plain part specifically to defeat text-based filters, while the
    actual link or content (e.g. a tracking-pixel URL) sits in the
    text/html part. Searching only "whichever part exists first" would
    miss that. Regex matching against raw HTML still works fine for
    finding a substring like a URL, since we're not trying to render it.
    """
    plain_chunks = []
    html_chunks = []

    if msg.is_multipart():
        for part in msg.walk():
            content_type = part.get_content_type()
            disposition = str(part.get("Content-Disposition") or "")
            if "attachment" in disposition:
                continue
            payload = part.get_payload(decode=True)
            if payload is None:
                continue
            text = _safe_decode(payload, part.get_content_charset())
            if content_type == "text/plain":
                plain_chunks.append(text)
            elif content_type == "text/html":
                html_chunks.append(text)
    else:
        content_type = msg.get_content_type()
        payload = msg.get_payload(decode=True)
        if payload is not None:
            text = _safe_decode(payload, msg.get_content_charset())
            if content_type == "text/plain":
                plain_chunks.append(text)
            elif content_type == "text/html":
                html_chunks.append(text)
            elif content_type.startswith("multipart/"):
                # Content-Type claims multipart, but Python's parser
                # couldn't actually split it into separate parts here --
                # msg.is_multipart() came back False despite the header,
                # which happens when the 'boundary' parameter is missing
                # or malformed (something spam senders do deliberately to
                # defeat content scanners). Rather than silently returning
                # an empty body, fall back to treating the raw undivided
                # content as searchable text -- it still contains the
                # actual message content, just with MIME part headers and
                # boundary delimiters mixed in as literal text alongside it.
                plain_chunks.append(text)

    text_chunks = plain_chunks + html_chunks
    combined = "\n".join(text_chunks)

    # Normalize HTML entities: &nbsp; -> non-breaking space -> regular
    # space, &amp; -> &, etc. Without this, a rule matching a plain phrase
    # like "you are our winner" fails against HTML where the spaces are
    # literally "&nbsp;" markup rather than space characters -- something
    # that renders identically to a normal space in an email client but
    # defeats a literal-text regex on the raw extracted content.
    combined = html.unescape(combined)
    combined = combined.replace("\xa0", " ")

    return combined


def email_address(from_header: str) -> str:
    """Extract the bare email address (local-part@domain) out of a raw
    From header like 'Some Name <foo@bar.com>' or a bare address, with any
    display name stripped. Falls back to the original string if parsing
    yields nothing usable. Used to isolate the sender's domain for the
    Spam Domain check (see sweep.py/domain_check.py)."""
    _, addr = parseaddr(from_header or "")
    return addr or (from_header or "")


def extract_fields(msg: Message) -> dict:
    """Pull subject/from/to/body out of a parsed email.message.Message.

    Spam senders produce all kinds of malformed MIME (bad encoded-word
    padding, invalid charsets, broken multipart structure, etc.), and new
    variants of "malformed" surface over time -- there's no way to
    anticipate every one in advance. Rather than chase each case
    individually, every field here is computed independently and guarded:
    if decoding one field fails in some new way we haven't seen yet, that
    field falls back to a safe default (empty string) and a warning is
    logged, but the other fields -- and the message overall -- are still
    usable rather than the whole run crashing.
    """
    try:
        subject = _decode_header_value(msg.get("Subject", ""))
    except Exception as e:
        logger.warning("Failed to decode Subject header, using raw value: %s", e)
        subject = str(msg.get("Subject", "") or "")

    try:
        from_ = _decode_header_value(msg.get("From", ""))
    except Exception as e:
        logger.warning("Failed to decode From header, using raw value: %s", e)
        from_ = str(msg.get("From", "") or "")

    try:
        to_ = _decode_header_value(msg.get("To", ""))
    except Exception as e:
        logger.warning("Failed to decode To header, using raw value: %s", e)
        to_ = str(msg.get("To", "") or "")

    try:
        body = _extract_body_text(msg)
    except Exception as e:
        logger.warning("Failed to extract message body, using empty body: %s", e)
        body = ""

    return {
        "subject": subject,
        "from": from_,
        "to": to_,
        "body": body,
    }


# ---------------------------------------------------------------------------
# Log persistence
# ---------------------------------------------------------------------------

def append_log(entry: dict) -> None:
    with open(LOG_JSONL_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def read_log_entries() -> list[dict]:
    """Return every deletion record in log.jsonl.

    A line that can't be read (e.g. half-written when the Mac slept
    mid-run) is skipped and reported in errors.log, so one bad line can
    never stop the digest.
    """
    if not os.path.exists(LOG_JSONL_PATH):
        return []
    entries = []
    with open(LOG_JSONL_PATH, "r", encoding="utf-8", errors="replace") as f:
        for line_number, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                entry = None
            if not isinstance(entry, dict):
                logger.warning(
                    "log.jsonl line %d could not be read and was skipped -- one deletion "
                    "may be missing from this digest (the message itself is in Trash, or "
                    "was permanently deleted, as its rule says)", line_number,
                )
                continue
            entries.append(entry)
    return entries


def clear_log() -> None:
    open(LOG_JSONL_PATH, "w", encoding="utf-8").close()


def read_error_log() -> list[str]:
    """Return each non-blank line currently in errors.log, in order."""
    if not os.path.exists(ERROR_LOG_PATH):
        return []
    with open(ERROR_LOG_PATH, "r", encoding="utf-8") as f:
        return [line.rstrip("\n") for line in f if line.strip()]


def clear_error_log(reported_count: int) -> None:
    """Remove the first reported_count lines of errors.log -- the ones a
    digest just reported -- and keep any lines logged after that (e.g.
    warnings raised during the digest run itself), so they're reported in
    the next digest instead of being lost.

    Safe to call even though the logging module's FileHandler keeps its own
    file descriptor open in append mode: on POSIX, append-mode writes always
    seek to end-of-file first, so a subsequent write from that handler lands
    correctly after this rewrite rather than leaving a gap.
    """
    remaining = read_error_log()[reported_count:]
    with open(ERROR_LOG_PATH, "w", encoding="utf-8") as f:
        f.writelines(line + "\n" for line in remaining)


def clear_run_log() -> None:
    """Truncate run.log so it doesn't grow forever.

    run.log isn't written by this Python code directly -- it's populated by
    the scheduled Shortcuts' own `>> run.log 2>&1` redirect around each
    sweep.py/digest.py invocation (see INSTALL.md, step 8). Because
    that's a plain append with nothing ever resetting it, the file would
    otherwise accumulate one line per run indefinitely.

    Called at the start of digest.py's run, before its own completion
    line is printed. Safe due to the same append-mode semantics as
    clear_error_log(): truncating the file here doesn't disturb the
    current process's own stdout redirect, which is a separate,
    already-open file description that will still append correctly (at
    the new, now-empty end of file) when this run's completion line is
    printed later. The net effect is that run.log ends up containing just
    that one fresh entry for this digest run.
    """
    open(RUN_LOG_PATH, "w", encoding="utf-8").close()


# ---------------------------------------------------------------------------
# Running a script safely
# ---------------------------------------------------------------------------

def describe_failure(error: BaseException) -> str:
    """Say in plain words why a run stopped, and what to do about it."""
    if isinstance(error, UserFacingError):
        return str(error)
    if isinstance(error, smtplib.SMTPAuthenticationError) or (
        isinstance(error, imaplib.IMAP4.error)
        and any(word in str(error).upper() for word in ("AUTHENTICATIONFAILED", "INVALID CREDENTIALS"))
    ):
        return (
            "Gmail refused the sign-in. Check the email and app password in credentials.json; "
            "if you changed your Google password or revoked the app password, create a new "
            "one -- see INSTALL.md, steps 3 and 5."
        )
    if isinstance(error, imaplib.IMAP4.error):
        return (
            f"Gmail's mail server reported a problem: {error}. If it mentions IMAP being "
            "disabled, turn IMAP on in Gmail settings (INSTALL.md, step 4); otherwise the next "
            "scheduled run will try again."
        )
    if isinstance(error, smtplib.SMTPException):
        return (
            f"Gmail could not send the digest email: {error}. Check digest_recipient in "
            "config.json; otherwise the next scheduled run will try again."
        )
    if isinstance(error, (socket.gaierror, socket.timeout, ConnectionError, ssl.SSLError)):
        return (
            f"Could not reach Gmail ({error}). Check this Mac's internet connection; the next "
            "scheduled run will try again."
        )
    if isinstance(error, PermissionError):
        return (
            f"Could not read or write {error.filename}: permission denied. Make sure the "
            f"project folder {BASE_DIR} and its files belong to you."
        )
    return (
        f"Unexpected error ({type(error).__name__}: {error}). The full details are in "
        "run.log in the project folder."
    )


def run_safely(script_name: str, run) -> None:
    """Run a script's run() so that, whatever stops it, the reason is
    recorded in errors.log in plain words -- and so reported in the next
    digest -- rather than only in run.log, which the digest empties.

    The full traceback still goes to stderr (run.log under Shortcuts) for
    troubleshooting, and the script exits with status 1.
    """
    try:
        run()
    except KeyboardInterrupt:
        raise
    except SystemExit as stop:
        if isinstance(stop.code, str):
            logger.error("%s stopped: %s", script_name, stop.code)
        raise
    except Exception as error:
        reason = describe_failure(error)
        logger.error("%s stopped: %s", script_name, reason)
        traceback.print_exc()
        print(f"[{local_timestamp()}] {script_name} v{PROJECT_VERSION} stopped: {reason}", file=sys.stderr)
        sys.exit(1)
