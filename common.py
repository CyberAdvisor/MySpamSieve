"""
Shared utilities for My Spam Sieve: settings, message reading, logs, and
running a script so that whatever stops it is reported.

Version: 3.0.0

Change log:
  - v3.0.0 (2026-12-31): Separate display cleanup from rule matching and preserve mailbox text.
  - v3.0.0 (2026-12-31): Identify the single From mailbox independently of recipients.
  - v3.0.0 (2026-12-31): Accept display-name periods without loosening mailbox checks.
  - v3.0.0 (2026-12-30): Check original address headers and guard recovery state reads.
  - v3.0.0 (2026-12-30): Preserve prior settings, assign rule IDs and clean displayed subjects.
  - v2.2.0 (2026-12-29): without_repeats() shows a problem that keeps happening once,
    with how often it did.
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
import secrets
import sys
import tempfile
import time
import traceback
import unicodedata
from datetime import datetime
from email import message_from_bytes
from email.errors import HeaderParseError, InvalidBase64PaddingDefect, ObsoleteHeaderDefect
from email.header import decode_header
from email.headerregistry import HeaderRegistry
from email.message import Message
from email.utils import parseaddr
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
SEEN_PATH = os.path.join(BASE_DIR, "seen.json")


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
        except UnicodeDecodeError as e:
            raise UserFacingError("Settings must be UTF-8. Restore a readable copy.") from e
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


PREVIOUS = os.path.join(BASE_DIR, "before-3.0")


def preserve_previous():
    """Publish a complete local recovery folder only after all copies succeed."""
    if os.path.isdir(PREVIOUS):
        if os.path.islink(PREVIOUS) or not os.path.isfile(os.path.join(PREVIOUS, "config.json")):
            raise UserFacingError("The before-3.0 recovery folder is incomplete. Keep it and check the backup before upgrading.")
        return
    with tempfile.TemporaryDirectory(dir=BASE_DIR, prefix=".migration-") as folder:
        for source in (CONFIG_PATH, CONFIG_LAST_GOOD_PATH, STATE_PATH, SEEN_PATH, LOG_JSONL_PATH, ERROR_LOG_PATH):
            if os.path.isfile(source):
                target = os.path.join(folder, os.path.basename(source))
                shutil.copyfile(source, target)
                os.chmod(target, 0o600)
        os.rename(folder, PREVIOUS)


def assign_ids(config):
    items = [r for r in config.get("rules", []) if isinstance(r, dict)]
    ids = [r.get("id") for r in items]
    changed = False
    for item, key in zip(items, ids):
        if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key) or ids.count(key) != 1:
            item["id"] = secrets.token_hex(16)
            changed = True
    return changed


def valid_recipient(value):
    if not isinstance(value, str):
        return False
    address = value.strip()
    if len(address) > 254 or address.lower() == "you@example.com" or address.count("@") != 1:
        return False
    local, domain = address.split("@")
    return (len(local) <= 64 and all(re.fullmatch(r"[a-zA-Z0-9!#$%&'*+/=?^_`{|}~-]+", part)
                                    for part in local.split(".")) and "." in domain and
            all(re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
                for label in domain.split(".")))


def save_config(config: dict) -> None:
    """Write config.json. Before 2.0 first changes it, the file as it was is
    kept as config.before-2.0.json."""
    preserve_previous()
    assign_ids(config)
    if os.path.exists(CONFIG_PATH) and not os.path.exists(CONFIG_BEFORE_2_PATH):
        shutil.copy2(CONFIG_PATH, CONFIG_BEFORE_2_PATH)
    _write_json(config, CONFIG_PATH)
    keep_last_good(config)


def settings_lock():
    return _locked(CONFIG_LOCK_PATH, 10, "Settings are busy. Try again in a minute.")


def active_account(account, config):
    import accounts
    if not account.enabled or account not in accounts.load_accounts(config)[0]:
        raise UserFacingError("The account changed or was switched off. Nothing was moved. Refresh the list.")


def refresh_spare():
    with settings_lock():
        current = load_config()
        preserve_previous()
        if assign_ids(current):
            save_config(current)
        else:
            keep_last_good(current)
        return current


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


# seconds something asked for by hand waits for an automatic sweep to finish
MOMENT = 10


def one_run_at_a_time(wait: float = 0):
    """Held while sweeping or sending a digest, so that two runs never delete
    from the same folder or report the same deletions."""
    return _locked(RUN_LOCK_PATH, wait, ALREADY_RUNNING)


@contextlib.contextmanager
def changing_config():
    """Yields the config as it is now, and saves it afterwards. Everything
    that changes config.json uses this, so no change undoes another."""
    with settings_lock():
        config = load_config()
        before = json.dumps(config)
        yield config
        if json.dumps(config) != before:
            previous = json.loads(before)
            for key in ("spam_domain_perm_delete", "sweep_automatically"):
                if previous.get(key) is True and config.get(key) is not True:
                    config[key + "_epoch"] = secrets.token_hex(12)
            save_config(config)


def keep_last_good(config: dict) -> None:
    """Remember a config.json that could be read, to go back to if a later
    edit breaks it. A failure here never stops a run."""
    try:
        _write_json(config, CONFIG_LAST_GOOD_PATH)
    except OSError as e:
        logger.warning("Could not keep a spare copy of config.json: %s", e)


def load_state(*, strict=False) -> dict:
    """Read display data conservatively. A lost reporting history makes mail new again."""
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            state = json.load(f)
        if not isinstance(state, dict):
            raise ValueError("Unexpected state format")
        return state
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        if strict:
            raise UserFacingError("Could not read incomplete move records. Check iCloud Junk and Trash.")
        return {}


@contextlib.contextmanager
def edit_state():
    with _locked(STATE_PATH + ".lock", 10, "Activity is busy. Try again shortly."):
        try:
            with open(STATE_PATH, encoding="utf-8") as source:
                state = json.load(source)
            if not isinstance(state, dict):
                raise ValueError("Unexpected state format")
        except FileNotFoundError:
            state = {}
        except ValueError:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            # Never silently overwrite history that may be recoverable.
            with tempfile.TemporaryDirectory(dir=BASE_DIR, prefix=".migration-") as temp:
                shutil.copyfile(STATE_PATH, os.path.join(temp, "state.json"))
                os.rename(temp, os.path.join(BASE_DIR, "damaged-state-" + stamp + "-" + secrets.token_hex(4)))
            logger.warning("Saved unreadable activity history separately. Counts are incomplete and remaining mail may appear again.")
            state = {}
        yield state
        _write_json(state, STATE_PATH)


def note_state(**changes) -> None:
    try:
        with edit_state() as state:
            state.update(changes)
    except (Busy, OSError) as e:
        logger.warning("Could not save when this ran: %s", e)


def record_rule_hit(config: dict, rule_id: str, date_str: str, caught: int) -> None:
    """Note on a rule when it last caught something, and add to its total.
    The total counts from the first sweep with 2.0: 1.x kept only the date."""
    for rule in config.get("rules", []):
        if isinstance(rule, dict) and rule.get("id") == rule_id:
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
    yields nothing usable. Used only for the panel display."""
    _, addr = parseaddr(from_header or "")
    return addr or (from_header or "")


def one_line(text) -> str:
    """Text as a person sees it: on one line, with single ordinary spaces and
    no hidden characters."""
    text = "".join("" if unicodedata.category(c) == "Cf" else " " if unicodedata.category(c)[0] == "C" else c for c in str(text or ""))
    return re.sub(r"\s+", " ", text).strip()


# Unicode Emoji property ranges generated with Node's Unicode tables.
# Preserve digits, punctuation and copyright symbols outside emoji sequences.
_EMOJI = re.compile(
    r"[0-9#*]\ufe0f?\u20e3|[©®™]\ufe0f|[\ufe0e\ufe0f\u20e3"
    r"\U0000203c\U00002049\U00002139\U00002194-\U00002199\U000021a9-\U000021aa"
    r"\U0000231a-\U0000231b\U00002328\U000023cf\U000023e9-\U000023f3\U000023f8-\U000023fa"
    r"\U000024c2\U000025aa-\U000025ab\U000025b6\U000025c0\U000025fb-\U000025fe"
    r"\U00002600-\U00002604\U0000260e\U00002611\U00002614-\U00002615\U00002618"
    r"\U0000261d\U00002620\U00002622-\U00002623\U00002626\U0000262a"
    r"\U0000262e-\U0000262f\U00002638-\U0000263a\U00002640\U00002642\U00002648-\U00002653"
    r"\U0000265f-\U00002660\U00002663\U00002665-\U00002666\U00002668\U0000267b"
    r"\U0000267e-\U0000267f\U00002692-\U00002697\U00002699\U0000269b-\U0000269c\U000026a0-\U000026a1"
    r"\U000026a7\U000026aa-\U000026ab\U000026b0-\U000026b1\U000026bd-\U000026be\U000026c4-\U000026c5"
    r"\U000026c8\U000026ce-\U000026cf\U000026d1\U000026d3-\U000026d4\U000026e9-\U000026ea"
    r"\U000026f0-\U000026f5\U000026f7-\U000026fa\U000026fd\U00002702\U00002705"
    r"\U00002708-\U0000270d\U0000270f\U00002712\U00002714\U00002716"
    r"\U0000271d\U00002721\U00002728\U00002733-\U00002734\U00002744"
    r"\U00002747\U0000274c\U0000274e\U00002753-\U00002755\U00002757"
    r"\U00002763-\U00002764\U00002795-\U00002797\U000027a1\U000027b0\U000027bf"
    r"\U00002934-\U00002935\U00002b05-\U00002b07\U00002b1b-\U00002b1c\U00002b50\U00002b55"
    r"\U00003030\U0000303d\U00003297\U00003299\U0001f004"
    r"\U0001f0cf\U0001f170-\U0001f171\U0001f17e-\U0001f17f\U0001f18e\U0001f191-\U0001f19a"
    r"\U0001f1e6-\U0001f1ff\U0001f201-\U0001f202\U0001f21a\U0001f22f\U0001f232-\U0001f23a"
    r"\U0001f250-\U0001f251\U0001f300-\U0001f321\U0001f324-\U0001f393\U0001f396-\U0001f397\U0001f399-\U0001f39b"
    r"\U0001f39e-\U0001f3f0\U0001f3f3-\U0001f3f5\U0001f3f7-\U0001f4fd\U0001f4ff-\U0001f53d\U0001f549-\U0001f54e"
    r"\U0001f550-\U0001f567\U0001f56f-\U0001f570\U0001f573-\U0001f57a\U0001f587\U0001f58a-\U0001f58d"
    r"\U0001f590\U0001f595-\U0001f596\U0001f5a4-\U0001f5a5\U0001f5a8\U0001f5b1-\U0001f5b2"
    r"\U0001f5bc\U0001f5c2-\U0001f5c4\U0001f5d1-\U0001f5d3\U0001f5dc-\U0001f5de\U0001f5e1"
    r"\U0001f5e3\U0001f5e8\U0001f5ef\U0001f5f3\U0001f5fa-\U0001f64f"
    r"\U0001f680-\U0001f6c5\U0001f6cb-\U0001f6d2\U0001f6d5-\U0001f6d8\U0001f6dc-\U0001f6e5\U0001f6e9"
    r"\U0001f6eb-\U0001f6ec\U0001f6f0\U0001f6f3-\U0001f6fc\U0001f7e0-\U0001f7eb\U0001f7f0"
    r"\U0001f90c-\U0001f93a\U0001f93c-\U0001f945\U0001f947-\U0001f9ff\U0001fa70-\U0001fa7c\U0001fa80-\U0001fa8a"
    r"\U0001fa8e-\U0001fac6\U0001fac8\U0001facd-\U0001fadc\U0001fadf-\U0001faea\U0001faef-\U0001faf8"
    r"]")


def clean_subject(value):
    text = _EMOJI.sub("", str(value or ""))
    return " ".join("".join(c for c in text if c.isprintable() or c.isspace()).split())


# Presentation only. Keep clean_subject() unchanged for existing rules.
# Bullets, arrows, box drawing, shapes, dingbats and ornamental symbols.
_DECORATION = re.compile(
    r"[\u2022\u2023\u2043\u204c\u204d\u2055\u2059-\u205e"
    r"\u2190-\u21ff\u2500-\u27bf\u2900-\u297f\u2b00-\u2bff"
    r"\U0001f650-\U0001f67f\U0001f780-\U0001f8ff]"
)
# Keep the spelling of mailboxes, including quoted local parts, plus tags
# and international characters. Never use this display split to route mail.
_MAILBOX_TEXT = re.compile(
    r'(?:<|(?<![^\s<,;:(]))(?:"(?:[^"\\\r\n]|\\.)*"|[^\s<>,;:()"@]+)'
    r'@(?:[\w.-]+|\[[^\]\r\n]+\])>?'
)


def _undecorated(value):
    text = _DECORATION.sub("", _EMOJI.sub("", value))
    return "".join(c for c in text if c.isprintable() or c.isspace())


def _display_text(value):
    return " ".join(_undecorated(value).split())


def _visible_address(value):
    return "".join(c for c in value if c.isprintable())


def display_names(value, limit=200):
    """Clean display names. Shorten a long name before sacrificing its address."""
    text = str(value or "")
    shown = ""
    start = 0
    for match in _MAILBOX_TEXT.finditer(text):
        name = _display_text(text[start:match.start()])
        if name in ('""', "''", "()"):
            name = ""
        address = _visible_address(match[0])
        if shown and len(shown) + len(name) + len(address) + 1 > limit:
            return shown + "…"
        if name:
            shown += printable(name, max(1, limit - len(address) - 1)) + " "
        shown += address
        start = match.end()
    tail = _display_text(text[start:])
    if not shown:
        return printable(tail, limit)
    if tail and tail != "()":
        space = "" if tail.startswith((",", ";", ")")) else " "
        shown += space + printable(tail, max(1, limit - len(shown) - len(space)))
    return shown


def display_subject(value, limit=200):
    text = str(value or "")
    # An address can also appear in a subject. Leave its printable characters
    # intact, including symbols that would otherwise look like decorations.
    parts = []
    start = 0
    for match in _MAILBOX_TEXT.finditer(text):
        parts.append(_undecorated(text[start:match.start()]))
        parts.append(_visible_address(match[0]))
        start = match.end()
    parts.append(_undecorated(text[start:]))
    return printable("".join(parts), limit) or "(no subject)"


def printable(text, limit: int = 200) -> str:
    """Text from a stranger's email, made safe to store and show."""
    text = one_line(text)
    return text if len(text) <= limit else text[:limit - 1] + "\u2026"


def parse_mailboxes(name, value):
    """Return verified mailboxes, or None if the address header is ambiguous."""
    try:
        value = re.sub(r"\r?\n[ \t]+", " ", str(value))
        if name.lower() == "from":
            # Ignore decorative text only when it cannot hide another mailbox.
            # Quoting, comments and list syntax need the complete RFC parser.
            single = re.fullmatch(r'[^<>@,;:"()\\\r\n]*(<[^<>\r\n]+>)[ \t]*', value)
            if single:
                value = single[1]
        header = HeaderRegistry()(name, value)
        people = header.addresses
        if not header.groups or any(not a.domain or not a.username for a in people):
            return None
        if name.lower() == "from" and (len(people) != 1 or header.groups[0].display_name is not None):
            return None

        # Python flags periods in unquoted names such as Dr. Smith. A final
        # period followed by whitespace can also trigger a comment warning.
        # Keep rejecting other obsolete syntax and all mailbox defects.
        dotted_name = any("." in a.display_name for a in people)
        period_seen = False
        for defect in header.defects:
            if isinstance(defect, InvalidBase64PaddingDefect):
                continue
            if not dotted_name or not isinstance(defect, ObsoleteHeaderDefect):
                return None
            if str(defect) == "period in 'phrase'":
                period_seen = True
            elif not (period_seen and str(defect) == "comment found without atom"):
                return None
        return [a.addr_spec for a in people]
    except Exception:
        return None


def sender_address(msg: Message):
    """Require exactly one From header identifying one mailbox, independently of To."""
    values = msg.get_all("From", [])
    if len(values) != 1:
        return None
    addresses = parse_mailboxes("From", values[0])
    return addresses[0] if addresses else None


def header_addresses(msg: Message):
    """Rules and manual moves also need unambiguous recipients. Blind copies may omit To."""
    sender = sender_address(msg)
    values = msg.get_all("To", [])
    if not sender or len(values) > 1:
        return None
    recipients = parse_mailboxes("To", values[0]) if values else []
    return {"from": [sender], "to": recipients} if recipients is not None else None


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

    addresses = header_addresses(msg)
    return {
        "addresses": addresses,
        **({"unreadable": True} if addresses is None else {}),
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


_LOGGED = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d):\d\d,\d+ [A-Z]+ version=\S+ (.*)")


def without_repeats(lines: list) -> list[str]:
    """The same lines, but a problem reported several times is shown once,
    where it last happened, with how often and since when. Sweeping all day,
    one problem would otherwise fill the digest."""
    times: dict = {}
    for line in lines:
        found = _LOGGED.fullmatch(line)
        what = found.group(2) if found else line
        count, since, _ = times.pop(what, (0, found and found.group(1), None))
        times[what] = (count + 1, since, line)
    return [line if count == 1 or not since else f"{line} ({count} times since {since})" for count, since, line in times.values()]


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
