"""
Shared utilities for My Spam Sieve: settings, message reading, logs, and
running a script so that whatever stops it is reported.

Version: 2.0.0

Change log:
  - v2.0.6 (2026-12-17): The "already running" message has a name, so the control panel
    can tell it from a problem.
  - v2.0.2 (2026-12-17): Messages no longer point to config.json.example, which has
    been removed.
  - v2.0.0 (2026-12-17): Rules moved to rules.py, sign-in to accounts.py, and everything
    that talks to a mail server to mailbox.py. Added locks, so that two runs
    can't clash and a run can't undo a settings change made while it's going;
    a copy of config.json from before 2.0 and of the last one that could be
    read; and state.json, which remembers when things last ran. A digest
    clears only the deletion records it covered.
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
import contextlib
import fcntl
import html
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import time
import traceback
import unicodedata
from datetime import datetime
from email import message_from_bytes
from email.errors import HeaderParseError
from email.header import decode_header
from email.message import Message
from email.utils import parseaddr
from typing import Optional
from zoneinfo import ZoneInfo

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CREDENTIALS_PATH = os.path.join(BASE_DIR, "credentials.json")
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
LOG_JSONL_PATH = os.path.join(BASE_DIR, "log.jsonl")
ERROR_LOG_PATH = os.path.join(BASE_DIR, "errors.log")
RUN_LOG_PATH = os.path.join(BASE_DIR, "run.log")
VERSION_PATH = os.path.join(BASE_DIR, "VERSION")
STATE_PATH = os.path.join(BASE_DIR, "state.json")
CONFIG_BEFORE_2_PATH = os.path.join(BASE_DIR, "config.before-2.0.json")
CONFIG_LAST_GOOD_PATH = os.path.join(BASE_DIR, "config.last-good.json")
RUN_LOCK_PATH = os.path.join(BASE_DIR, "run.lock")
CONFIG_LOCK_PATH = os.path.join(BASE_DIR, "config.lock")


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


class CannotRecord(UserFacingError):
    """A deletion couldn't be written down, so nothing more may be deleted."""


class Busy(UserFacingError):
    """Another run, or another settings change, is going on."""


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


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def _last_good() -> str:
    if not os.path.exists(CONFIG_LAST_GOOD_PATH):
        return " The Rules section of README.md shows how a rule is written."
    return " Or open the control panel, which can put back the last version that worked."


def load_config(path: str = CONFIG_PATH) -> dict:
    """Load and shape-check config.json.

    A missing file, invalid JSON, or the wrong shape (not a { ... } object,
    or "rules" not a list) is a hard stop with a plain-words
    UserFacingError -- there's nothing safe to run without a usable config.
    Individual bad rules are handled later, by compile_rules().
    """
    if not os.path.exists(path):
        raise UserFacingError(
            f"config.json is missing from {BASE_DIR}. Open the control panel, which puts back the last "
            "version that worked, or makes a new one if there isn't one."
        )
    with open(path, "r", encoding="utf-8") as f:
        try:
            config = json.load(f)
        except json.JSONDecodeError as e:
            raise UserFacingError(
                f"config.json is not valid JSON: {e.msg} at line {e.lineno}, column {e.colno}. "
                "Fix that spot (a missing comma or quote is the usual cause)." + _last_good()
            ) from e
    if not isinstance(config, dict):
        raise UserFacingError(
            "config.json must be one { ... } object holding your settings and a "
            '"rules" list, as the Rules section of README.md shows.' + _last_good()
        )
    if not isinstance(config.get("rules", []), list):
        raise UserFacingError(
            'In config.json, "rules" must be a list in square brackets [ ... ], '
            "as the Rules section of README.md shows." + _last_good()
        )
    return config


def _write_json(value: dict, path: str) -> None:
    """Write a file in one go: to a temporary file in the same folder, then
    swapped in, so a crash or sleep mid-write can't leave it half-written."""
    try:
        mode = os.stat(path).st_mode & 0o777
    except OSError:
        mode = 0o600
    fd, tmp_path = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".new-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp_path)
        raise


def save_config(config: dict) -> None:
    """Write config.json. Before 2.0 first changes it, the file as it was is
    kept as config.before-2.0.json."""
    if os.path.exists(CONFIG_PATH) and not os.path.exists(CONFIG_BEFORE_2_PATH):
        shutil.copy2(CONFIG_PATH, CONFIG_BEFORE_2_PATH)
    _write_json(config, CONFIG_PATH)


@contextlib.contextmanager
def _locked(path: str, wait: float, busy: str):
    """Hold a lock file. It's let go however the program ends, even a crash."""
    with open(path, "a") as lock:
        until = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= until:
                    raise Busy(busy)
                time.sleep(0.1)
        yield


ALREADY_RUNNING = "A sweep or digest is already running, so this one didn't start. Try again in a minute."


def one_run_at_a_time(wait: float = 0):
    """Held while sweeping or sending a digest, so that two runs never delete
    from the same folder or report the same deletions."""
    return _locked(RUN_LOCK_PATH, wait, ALREADY_RUNNING)


@contextlib.contextmanager
def changing_config():
    """Yields the config as it is now, and saves it afterwards. Everything
    that changes config.json uses this, so no change undoes another."""
    with _locked(CONFIG_LOCK_PATH, 10, "Settings are being changed somewhere else, so nothing was saved. Try again in a minute."):
        config = load_config()
        before = json.dumps(config)
        yield config
        if json.dumps(config) != before:
            save_config(config)


def keep_last_good(config: dict) -> None:
    """Remember a config.json that could be read, to go back to if a later
    edit breaks it. A failure here never stops a run."""
    try:
        _write_json(config, CONFIG_LAST_GOOD_PATH)
    except OSError as e:
        logger.warning("Could not keep a spare copy of config.json: %s", e)


def load_state() -> dict:
    """When things last ran. It's only for telling people, so an unreadable
    file counts as an empty one."""
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            state = json.load(f)
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def note_state(**changes) -> None:
    try:
        _write_json({**load_state(), **changes}, STATE_PATH)
    except OSError as e:
        logger.warning("Could not save when this ran: %s", e)


def record_rule_hit(config: dict, rule_name: str, date_str: str, caught: int) -> None:
    """Note on a rule when it last caught something, and add to its total.
    The total counts from the first sweep with 2.0: 1.x kept only the date."""
    for rule in config.get("rules", []):
        if isinstance(rule, dict) and rule.get("name") == rule_name:
            rule["last_hit"] = date_str
            rule["total_hits"] = total_hits(rule) + caught
            return


def total_hits(rule: dict) -> int:
    total = rule.get("total_hits")
    return total if isinstance(total, int) and not isinstance(total, bool) and total > 0 else 0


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


def sender_domain(from_header: str) -> str:
    """The domain of the sender's address in lower case, or '' if it can't be
    told."""
    address = email_address(from_header)
    return address.split("@", 1)[1].strip().lower() if "@" in address else ""


def one_line(text) -> str:
    """Text as a person sees it: on one line, with single ordinary spaces and
    no hidden characters."""
    text = "".join("" if unicodedata.category(c) == "Cf" else " " if unicodedata.category(c)[0] == "C" else c for c in str(text or ""))
    return re.sub(r"\s+", " ", text).strip()


def printable(text, limit: int = 200) -> str:
    """Text from a stranger's email, made safe to store and show."""
    text = one_line(text)
    return text if len(text) <= limit else text[:limit - 1] + "\u2026"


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
    try:
        with open(LOG_JSONL_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
    except OSError as e:
        raise CannotRecord(f"The sweep stopped because it couldn't record what it deleted ({e.strerror}). One message was "
                              "deleted without being counted. Check that the Mac's disk isn't full and that the project "
                              f"folder {BASE_DIR} belongs to you.") from e


def _log_lines() -> list[str]:
    try:
        with open(LOG_JSONL_PATH, "r", encoding="utf-8", errors="replace") as f:
            return f.read().splitlines()
    except FileNotFoundError:
        return []


def read_log_entries() -> tuple[list[dict], int]:
    """Return every deletion record in log.jsonl, and how many lines they came
    from, to pass to clear_log().

    A line that can't be read (e.g. half-written when the Mac slept
    mid-run) is skipped and reported in errors.log, so one bad line can
    never stop the digest.
    """
    lines, entries = _log_lines(), []
    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            entry = None
        if not isinstance(entry, dict):
            logger.warning("log.jsonl line %d could not be read and was skipped, so the counts of deleted mail "
                           "may be one short", line_number)
            continue
        entries.append(entry)
    return entries, len(lines)


def clear_log(reported_count: int) -> None:
    """Remove the first reported_count lines: the ones a digest covered."""
    remaining = _log_lines()[reported_count:]
    with open(LOG_JSONL_PATH, "w", encoding="utf-8") as f:
        f.writelines(line + "\n" for line in remaining)


def read_error_log() -> list[str]:
    """Return each non-blank line currently in errors.log, in order."""
    if not os.path.exists(ERROR_LOG_PATH):
        return []
    with open(ERROR_LOG_PATH, "r", encoding="utf-8", errors="replace") as f:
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

    run.log is written by the Shortcut's own `>> run.log 2>&1`, which nothing
    else ever resets. Emptying it here is safe: that redirect appends, so
    this run's own lines still land in it.
    """
    open(RUN_LOG_PATH, "w", encoding="utf-8").close()


# ---------------------------------------------------------------------------
# Running a script safely
# ---------------------------------------------------------------------------

def describe_failure(error: BaseException) -> str:
    """Say in plain words why a run stopped, and what to do about it."""
    if isinstance(error, UserFacingError):
        return str(error)
    if isinstance(error, PermissionError):
        return (
            f"Could not read or write {error.filename}: permission denied. Make sure the "
            f"project folder {BASE_DIR} and its files belong to you."
        )
    return (
        f"Unexpected error ({type(error).__name__}: {error}). The full details are in "
        "run.log in the project folder."
    )


def attempt(name: str, run) -> bool:
    """Run one step. Whatever stops it is recorded in errors.log in plain
    words, and so reported in the next digest. Returns whether it finished
    without a problem; run() may also return False to say it didn't.

    The full traceback of anything unexpected still goes to stderr (run.log
    under Shortcuts) for troubleshooting.
    """
    try:
        return run() is not False
    except Busy as error:  # nothing is wrong: another run is doing the work
        print(f"[{local_timestamp()}] {error}", file=sys.stderr)
        return False
    except Exception as error:
        reason = describe_failure(error)
        logger.error("%s stopped: %s", name, reason)
        if not isinstance(error, UserFacingError):
            traceback.print_exc()
        print(f"[{local_timestamp()}] {name} v{PROJECT_VERSION} stopped: {reason}", file=sys.stderr)
        return False


def run_safely(name: str, run) -> None:
    """attempt(), for a whole script: exits with status 1 if it failed."""
    if not attempt(name, run):
        sys.exit(1)
