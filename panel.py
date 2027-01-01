"""
The control panel: a web page for seeing what was deleted and why, running a
sweep or digest, and changing rules and settings.

    python3 panel.py

It answers only on this Mac (127.0.0.1). Opening it needs a key that works
once, put in the address after the #, a part browsers never send. The page
swaps it for a longer one, held by that browser tab alone and sent with each
request. There are no cookies, so another website has nothing to borrow. It
stops by itself a few minutes after the page is closed.

Opening it runs sweep.py, as Sweep now and the daily run do. The only mail this program
changes by itself is one message at a time, moved to Trash by Trash it.

Version: 3.1.0

Change log:
  - v3.1.0 (2027-01-01): Preview and save rules matching any or all conditions.
  - v3.0.2 (2027-01-01): Read diagnostics since the last successful digest.
  - v3.0.1 (2026-12-31): Include the running monitor’s start time in Home status.
  - v3.0.0 (2026-12-31): Separate message explanations from operational problems on Home.
  - v3.0.0 (2026-12-31): Clean mail display names on Home and in rule previews.
  - v3.0.0 (2026-12-30): Prepare safe support diagnostics and control weekly reporting.
  - v3.0.0 (2026-12-30): Show monitoring, statistics and preview coverage. Verify settings recovery and manual actions.
  - v2.2.0 (2026-12-29): Settings has automatic sweeping, and opening the panel starts it
    if it's on and had stopped. What's left is read again after an automatic
    sweep. Trash it, Sweep now and Send digest now wait a moment for a sweep
    that's running.
  - v2.0.6 (2026-12-17): Opening it starts a sweep, once each time.
  - v2.0.5 (2026-12-17): What a rule caught is listed only if the rule's own switch is on,
    as in the digest. Otherwise it's only counted.
  - v2.0.4 (2026-12-17): Tells the page when a sweep's results aren't all in yet, so it
    can keep the messages hidden until they are.
  - v2.0.3 (2026-12-17): The version is on every screen, linked to the README.
  - v2.0.2 (2026-12-17): If config.json has gone, offers the last version that worked
    instead of starting with no rules.
  - v2.0.0 (2026-12-17): New file.
"""
import contextlib
import hashlib
import hmac
import http.client
import http.server
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import traceback
from collections import Counter
from datetime import datetime, timezone

import activity
import accounts
import common
import daily
import digest
import keychain
import mailbox_io
import sweep
import sweeper
import usage
from accounts import KINDS, LABELS, Account
from common import Busy, UserFacingError, changing_config, describe_failure, load_config, load_state, printable
from rules import Mistake, compile_rule, listed_in_digest, evaluate

IDLE = 300            # seconds without a sign of the page before it stops; a hidden tab checks in once a minute
BIGGEST = 200_000     # bytes in one request
TRY_SECONDS = 10      # how long a rule being tried may take
ABOUT_PATH = os.path.join(common.BASE_DIR, "panel.json")
WEB = os.path.join(common.BASE_DIR, "web")
FILES = {"/": ("index.html", "text/html; charset=utf-8"), "/panel.css": ("panel.css", "text/css; charset=utf-8"),
         "/panel.js": ("panel.js", "text/javascript; charset=utf-8")}
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
                               "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin", "Cross-Origin-Opener-Policy": "same-origin", "Cache-Control": "no-store"}
NEW_CONFIG = {"digest_recipient": "", "spam_domain_perm_delete": False, "rules": []}


TRASHED_BY_YOU = "Trashed by you"
CAUGHT = ("last_hit", "total_hits")  # what a sweep notes on a rule


class Refused(UserFacingError):
    """What was asked can't be done; nothing was changed."""


# ---------------------------------------------------------------------------
# Things that take a while: reading Spam, and running a sweep or digest
# ---------------------------------------------------------------------------

class Work:
    """What's going on in the background. One of each at a time."""

    def __init__(self):
        self.lock = threading.Lock()
        self.reading, self.again, self.read_at, self.left = False, False, None, []
        self.running, self.finished = None, None  # "sweep"/"digest"; {"n", "ok", "text"}
        self.settling = False  # a sweep has finished, but what it left hasn't been read yet
        self.count = 0
        self.swept = None  # when the last sweep before the last reading was

    def read_mail(self) -> None:
        with self.lock:
            if self.reading:
                self.again = True  # something changed since it started
                return
            self.reading = True
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        while True:
            swept = last_swept(load_state())
            try:
                found, _ = accounts.load_accounts(load_config())
                left = [digest.list_remaining(a) for a in found if a.enabled]
            except Exception:  # the state request reports an unreadable config
                left = []
            with self.lock:
                self.left, self.read_at, self.swept = left, time.time(), swept
                if not self.again:
                    self.reading = self.settling = False
                    return
                self.again = False

    def keep_up(self, swept) -> None:
        """Read again if there's been a sweep this panel didn't start."""
        with self.lock:
            behind = self.read_at and self.swept != swept and not (self.running or self.reading or self.settling)
        if behind:
            self.read_mail()

    def find(self, mark) -> tuple:
        """The account and message with this mark on the page's list."""
        with self.lock:
            for one in self.left:
                for m in one.get("mail", []):
                    if m["mark"] == mark:
                        return one["account"], m
        raise Refused("That message isn't on the list any more, so nothing was moved. The list is up to date now.")

    def gone(self, mark: str) -> None:
        """Take a message off the list without reading all of Spam again."""
        with self.lock:
            self.left = [{**one, "total": one["total"] - 1, "mail": [m for m in one["mail"] if m["mark"] != mark]}
                         if any(m["mark"] == mark for m in one.get("mail", [])) else one for one in self.left]
            reading = self.reading
        if reading:  # it may have read that message before it went
            self.read_mail()

    def run(self, what: str, opening: bool = False) -> None:
        with self.lock:
            if self.running:
                raise Refused("A sweep or digest is already running. Wait for it to finish.")
            self.running = what
        threading.Thread(target=self._run, args=(what, opening), daemon=True).start()

    def _run(self, what: str, opening: bool) -> None:
        ok, text = False, ""
        try:
            done = subprocess.run([sys.executable, "-B", os.path.join(common.BASE_DIR, what + ".py")] + ([] if opening else ["--wait"]), stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
            ok, text = done.returncode == 0, outcome(what, done.returncode == 0, done.stdout)
            if opening and text == common.ALREADY_RUNNING:
                ok = True  # nobody asked for this one, so it's news, not a problem
        except OSError as e:
            text = f"The {what} couldn't be started ({e.strerror}). Restart the Mac, then try again."
        finally:
            with self.lock:
                self.count += 1
                self.running, self.finished = None, {"n": self.count, "ok": ok, "text": text}
                if what == "sweep":
                    self.settling, self.again = True, self.reading  # a reading already under way may be out of date
        self.read_mail()


def outcome(what: str, ok: bool, said: str) -> str:
    """One sentence on how a run went, from what it printed."""
    lines = [re.sub(r"^\[[^\]]*\] (?:(?:Sweep|Digest) v\S+ stopped: )?", "", x) for x in said.splitlines() if x.startswith("[")]
    counts = [m for m in (re.match(r"Sweep v\S+: (\d+) of \d+ message", x) for x in lines) if m]
    total = sum(int(m.group(1)) for m in counts)
    deleted = f"{total} message{'' if total == 1 else 's'} deleted."
    if what == "digest":
        return "Digest sent." if ok else (lines[-1] if lines else "The digest wasn't sent. See Problems on Home.")
    if ok:
        return f"Sweep finished: {deleted}" if counts else "Nothing was cleaned, because both accounts are off."
    trouble = [x for x in lines if not re.match(r"Sweep v\S+: ", x)]
    return (deleted + " " if counts else "") + (" ".join(trouble) or "Some mail couldn't be dealt with. See Problems on Home.")


work = Work()


# ---------------------------------------------------------------------------
# What the page shows
# ---------------------------------------------------------------------------

def last_swept(state: dict):
    entry = state.get("sweep")
    return entry.get("at") if isinstance(entry, dict) else None


def _when(moment) -> "str | None":
    """A saved time, as words."""
    try:
        then = datetime.fromisoformat(moment).astimezone(common.MOUNTAIN_TZ)
    except (TypeError, ValueError):
        return None
    days = (datetime.now(common.MOUNTAIN_TZ).date() - then.date()).days
    day = "Today" if days == 0 else "Yesterday" if days == 1 else then.strftime("%Y-%m-%d")
    return f"{day}, {then.strftime('%H:%M')}"


def _ran(state: dict, what: str):
    entry = state.get(what)
    return _when(entry.get("at")) if isinstance(entry, dict) else None


def _conditions(items) -> list:
    if not isinstance(items, list) or not all(isinstance(c, dict) for c in items):
        raise ValueError
    return [{"field": str(c.get("field", "")), "match": str(c.get("match", "regex")), "pattern": str(c.get("pattern", ""))} for c in items]


def rule_view(item, number: int, config: dict) -> dict:
    """One rule as the page shows it. "broken" ones can only be deleted."""
    broken = {"name": f"Rule {number}", "on": False, "all": [], "except": [], "hit": None, "total": 0, "listed": False, "broken": True,
              "problem": "This rule can't be read, so it isn't used. Delete it, and make it again if you need it."}
    if not isinstance(item, dict):
        return broken
    mode = "any" if "any" in item else "all"
    try:
        view = {"name": str(item.get("name") or broken["name"]), "on": item.get("enabled", True) is True,
                "mode": mode, "all": _conditions(item.get(mode, [item])), "except": _conditions(item.get("except", [])),
                "hit": item.get("last_hit") if isinstance(item.get("last_hit"), str) else None, "total": common.total_hits(item),
                "listed": listed_in_digest(item, config), "broken": False, "problem": None}
    except ValueError:
        return {**broken, "name": str(item.get("name") or broken["name"])}
    try:
        compile_rule(item)
    except Mistake as e:
        view["problem"] = f"This rule isn't used: {e}."
    if not isinstance(item.get("enabled", True), bool):
        view["problem"] = "This rule is off, because its on/off setting couldn't be read. Switch it on to use it."
    return view


def revision(config: dict) -> str:
    """Changes whenever the rules do, so a page showing older ones can't
    change the wrong rule. A sweep noting a rule's last catch doesn't count."""
    rules = [{k: v for k, v in r.items() if k not in CAUGHT and k != "id"} if isinstance(r, dict) else r for r in config.get("rules", [])]
    return hashlib.sha256(json.dumps(rules).encode()).hexdigest()[:16]


def _problem(line: str) -> dict:
    """A line of errors.log, without the parts only a programmer wants."""
    found = re.match(r"(\d{4}-\d\d-\d\d \d\d:\d\d):\d\d,\d+ [A-Z]+ version=\S+ (.*)", line)
    return {"at": found.group(1), "text": found.group(2)} if found else {"at": None, "text": line}


def _deleted(config: dict) -> list:
    """What's been deleted since the last digest, grouped by why. Mail from
    domains that don't exist is only counted, as in the digest: it's mostly
    obscene, so none of its words go to the page. A rule's messages are only
    sent to the page if its switch is on, as in the digest."""
    listed = digest.rules_listed(config)
    groups: dict = {}
    total: Counter = Counter()
    counts = {"permanent": 0, "trash": 0}
    for e in common.read_log_entries()[0]:
        forever = e.get("deletion_type") == "permanent"
        if digest.by_domain(e):
            counts["permanent" if forever else "trash"] += 1
            continue
        rule, by_hand = printable(e.get("matched_rule")), e.get("check") == "hand"
        why = TRASHED_BY_YOU if by_hand else f"Your rule: {rule}"
        total[why] += 1
        mail = groups.setdefault(why, [])
        if not by_hand and e.get("rule_id") not in listed:
            continue
        mail.append({
            "from": common.display_names(e.get("from")), "subject": common.display_subject(e.get("subject")),
            "account": LABELS.get(e.get("account", "gmail"), "?"), "forever": forever})
    shown = [{"why": why, "count": total[why], "note": "", "mail": mail[::-1][:200]} for why, mail in groups.items()]
    if any(counts.values()):
        note = ", ".join(f"{n} {words}" for n, words in ((counts["permanent"], "deleted permanently"), (counts["trash"], "in Trash")) if n)
        shown.insert(0, {"why": "The sender's domain doesn't exist", "count": sum(counts.values()), "note": note, "mail": []})
    return shown


# Match only message notices, including older wording still in errors.log.
# Filter before grouping so repeated notices do not get a count suffix.
_MESSAGE_NOTICE = re.compile(
    r"Message [0-9]+ in (?:Gmail Spam|iCloud Junk) (?:has an ambiguous From or To header|"
    r"has no unambiguous sender|could not be read|could not be evaluated safely for rules) and was left untouched\."
    r"|A sender in (?:Gmail Spam|iCloud Junk)(?:, .*,)? has no well-formed domain, "
    r"so only your rules were used(?: on that message)?\."
    r"|A message in (?:Gmail Spam|iCloud Junk) \(number [0-9]+\) was too malformed to check, so it was left alone: .*"
)

_REASONS = {
    "sender": "The sender address was unclear.",
    "recipient": "The recipient list was unclear.",
    "unreadable": "The message could not be read safely.",
    "dns": "The domain check was inconclusive. A later sweep will retry.",
    "domain": "The sender’s domain was malformed and no rule applied.",
    "exception": "A rule exception kept this message.",
    "partial": "Some rules could not be checked.",
    "unmatched": "No rule matched.",
    "no_rules": "No rules were enabled.",
    "blocked": "The mail account did not allow removal.",
    "refused": "The mail server refused removal.",
    "unconfirmed": "Removal could not be confirmed.",
    "interrupted": "The sweep stopped before it could finish.",
}


def _reason(entry, item):
    reasons = entry.get("reasons") if isinstance(entry, dict) else None
    saved = reasons.get(str(item.get("uid"))) if isinstance(reasons, dict) else None
    if (isinstance(saved, list) and len(saved) == 2 and saved[0] == item["mark"]
            and isinstance(saved[1], str) and saved[1] in _REASONS):
        return _REASONS[saved[1]]
    return "No result yet. Choose Sweep now to check."


def _left(config=None) -> dict:
    with work.lock:
        left, reading, at = work.left, work.reading, work.read_at
    shown = []
    seen = sweep.load_seen(sweep.checked_with(config if config is not None else load_config())) if left else {}
    for one in left:
        entry = seen.get(one["account"].kind)
        mail = [{"reason": _reason(entry, x), "id": x["mark"], "from": common.display_names(x["from"]), "subject": common.display_subject(x["subject"]),
                 "address": printable(common.email_address(x["from"]))} for x in one.get("mail", [])]
        shown.append({"folder": one["account"].folder, "label": one["account"].label, "total": one.get("total", 0), "mail": mail[::-1],
                      "problem": one.get("problem")})
    return {"reading": reading, "read": at is not None, "folders": shown}


def _auto(config: dict, ran: dict, found: list) -> dict:
    """How automatic sweeping is going, for each account that's on."""
    on, wrong = sweeper.setting(config)
    alive = on and sweeper.running()
    saved = sweeper.details()
    watched = sweeper.monitoring(config, found, saved=saved, alive=alive)
    started = saved.get("started") if alive else None
    if type(started) not in (float, int) or not 0 < started <= time.time():
        started = None
    return {"on": on, "problem": wrong, "stopped": on and not alive, "started": started,
            "last": _ran(ran, "auto"), "watched": watched}


def support_problem(text):
    """Only fixed descriptions may leave the panel. Never interpolate a log line."""
    for fragment, summary in (
        ("move a message to Trash", "Trash move failed"),
        ("Unconfirmed action", "Mail action could not be confirmed"),
        ("app password", "Account sign-in problem"),
        ("connection dropped", "Mail connection dropped"),
        ("declined real-time", "Real-time monitoring unavailable"),
        ("DNS", "Domain check problem"),
        ("digest", "Digest problem"),
        ("has no well-formed domain", "Malformed sender domain"),
        ("The rule \"", "Rule problem"),
        ("No working rules", "No working rules enabled"),
    ):
        if fragment.casefold() in text.casefold():
            return summary
    return "Other error or warning (details omitted)"


def support_details(ran, auto, problems, shown):
    # Build from known values only. Addresses, raw errors and mail stay local.
    version = platform.mac_ver()[0]
    mac = version if re.fullmatch(r"[0-9]+(?:\.[0-9]+){0,2}", version) else "Unknown"
    lines = [f"My Spam Sieve {common.PROJECT_VERSION}", f"macOS: {mac}",
             "Automatic sweeping: " + ("On" if auto["on"] else "Off")]
    modes = ("Real-time", "15-minute fallback", "Authentication failed", "Reconnecting",
             "Connecting", "Stopped", "Off")
    for kind in KINDS:
        row = next((w for w in auto["watched"] if w["folder"] == accounts.FOLDERS[kind]), None)
        mode = "Not configured"
        if row:
            mode = row["mode"] if row["mode"] in modes else "Unknown"
            if row["overdue"]:
                mode += " (overdue)"
            if row["problem"]:
                mode += " (monitoring issue)"
        lines.append(f"{LABELS[kind]}: {mode}")
    try:
        last = datetime.fromisoformat(ran["successful_sweep"]["at"]).astimezone(timezone.utc)
        when = last.strftime("%Y-%m-%d %H:%M UTC")
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        when = "Not recorded"
    lines.append("Last successful sweep: " + when)
    issues = [LABELS[a["kind"]] + " sweep failed" for a in shown if a["problem"]]
    if ran.get("delivery_problem"):
        issues.append("Digest delivery problem")
    issues.extend(p["summary"] for p in problems)
    lines.append("Recent issues: " + (", ".join(list(dict.fromkeys(issues))[:5]) or "None recorded"))
    return "\n".join(lines)


def state() -> dict:
    config, ran = load_config(), load_state()
    work.keep_up(last_swept(ran))
    found, wrong = accounts.load_accounts(config)
    by_kind = {a.kind: a for a in found}
    given = config.get("accounts") if isinstance(config.get("accounts"), dict) else {}
    last = ran.get("sweep") if isinstance(ran.get("sweep"), dict) else {}
    results = last.get("results") if isinstance(last.get("results"), dict) else {}
    shown = []
    for kind in KINDS:
        account, result = by_kind.get(kind), results.get(kind) if isinstance(results.get(kind), dict) else {}
        shown.append({"kind": kind, "label": LABELS[kind], "folder": accounts.FOLDERS[kind], "address": account.address if account else "",
                      "on": bool(account and account.enabled), "set": account is not None, "old": account is not None and kind not in given,
                      "problem": result.get("problem") if account and account.enabled else None})
    recipient = config.get("digest_recipient")
    with work.lock:
        running, finished, settling = work.running, work.finished, work.settling
    stats, recent, tracked = activity.overview(ran)
    auto = _auto(config, ran, found)
    operational = [line for line in common.read_error_log(ran.get("diagnostic_position", 0)) if not _MESSAGE_NOTICE.fullmatch(_problem(line)["text"])]
    problems = [_problem(x) for x in common.without_repeats(operational)][-100:][::-1]
    for problem in problems:
        problem["summary"] = support_problem(problem["text"])
    views = []
    for n, item in enumerate(config.get("rules", []), 1):
        view = rule_view(item, n, config)
        key = item.get("id") if isinstance(item, dict) else None
        view["id"] = key if isinstance(key, str) else None
        view["recent"] = recent[key] if isinstance(key, str) else 0
        views.append(view)
    return {
        "month": stats, "trackedDays": tracked,
        "accounts": shown, "wrong": wrong,
        "delivery": ("No enabled account can send the digest. Enable an account in Settings. Unreported activity is kept."
                     if found and not any(a.enabled for a in found) else
                     "Set exactly one valid digest recipient in Settings. Unreported activity is kept."
                     if found and not common.valid_recipient(recipient) else ran.get("delivery_problem")),
        "rules": views, "revision": revision(config),
        "usage": usage.enabled(config),
        "attentionOnly": config.get("attention_only") is True,
        "recipient": recipient if isinstance(recipient, str) and recipient != "you@example.com" else "",
        "forever": config.get("spam_domain_perm_delete") is True, "swept": _ran(ran, "sweep"), "sent": _ran(ran, "digest"), "daily": _ran(ran, "daily"),
        "missed": daily.missed_since(datetime.now(timezone.utc)), "auto": auto, "problems": problems,
        "support": support_details(ran, auto, problems, shown),
        "deleted": _deleted(config), "left": _left(config), "running": running, "finished": finished, "settling": settling,
        "oldFile": bool(_verified_file and "gmail" in given and "gmail" in by_kind
                        and legacy_identity(by_kind["gmail"].address) == _verified_file)}


# ---------------------------------------------------------------------------
# What the page can ask for. Each returns what to tell the person.
# ---------------------------------------------------------------------------

def _text(value, what: str, most: int = 2000) -> str:
    if not isinstance(value, str) or len(value) > most:
        raise Refused(f"{what} is missing or too long.")
    return value


def _made_rule(asked) -> dict:
    """The rule on the page, checked and in the form it's saved in."""
    if not isinstance(asked, dict):
        raise Refused("That rule couldn't be read. Reload the page and try again.")
    name = " ".join(_text(asked.get("name"), "The rule's name", 100).split())
    if not name:
        raise Refused("Give the rule a name.")
    made = {"name": name, "enabled": asked.get("on") is True, "list_in_digest": asked.get("listed") is True}
    # The editor always sends the condition rows in "all". Store only one
    # group key so older versions skip an unsupported OR rule safely.
    mode = asked.get("mode", "all")
    if mode not in ("all", "any") or "any" in asked:
        raise Refused("Choose whether all or any conditions must match.")
    for key, what in (("all", "condition"), ("except", "exception")):
        items = asked.get(key)
        if not isinstance(items, list) or len(items) > 50 or not all(isinstance(c, dict) for c in items):
            raise Refused("That rule couldn't be read. Reload the page and try again.")
        for number, c in enumerate(items, 1):
            if not _text(c.get("pattern"), f"What to look for in {what} {number}").strip():
                raise Refused(f"{what.capitalize()} {number} is empty. Fill it in or remove it.")
        made[key] = [{k: c.get(k) for k in ("field", "match", "pattern")} for c in items]
    if not made["all"]:
        raise Refused("Add at least one condition, or the rule has nothing to look for.")
    if mode == "any":
        made["any"] = made.pop("all")
    if not made["except"]:
        del made["except"]
    try:
        rule = compile_rule(made)
    except Mistake as e:
        raise Refused(f"This rule won't work: {e}. Fix the pattern (a missing bracket is the usual cause), or choose "
                      "\u201ccontains\u201d to look for plain words.")
    if evaluate(rule, {"addresses": {"from": [], "to": []}}) in ("matched", "excluded"):
        raise Refused("This rule would catch every message, even an empty one. Make its conditions more exact.")
    return made


@contextlib.contextmanager
def _changing_rules(asked: dict):
    with changing_config() as config:
        if asked.get("revision") != revision(config):
            raise Refused("The rules have changed since this page showed them, so nothing was saved. They're up to date now: try again.")
        yield config.setdefault("rules", [])


def _index(asked: dict, rules: list) -> int:
    index = asked.get("index")
    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(rules):
        raise Refused("That rule isn't there any more. Reload the page.")
    return index


def save_rule(asked: dict) -> str:
    made = _made_rule(asked.get("rule"))
    with _changing_rules(asked) as rules:
        index = None if asked.get("index") is None else _index(asked, rules)
        if any(isinstance(r, dict) and str(r.get("name", "")).lower() == made["name"].lower() for n, r in enumerate(rules) if n != index):
            raise Refused(f"There's already a rule called \u201c{made['name']}\u201d. Give this one another name.")
        if index is None:
            rules.append(made)
        else:
            if isinstance(rules[index], dict):
                made.update({k: rules[index][k] for k in (*CAUGHT, "id") if k in rules[index]})
            rules[index] = made
    return f"Saved \u201c{made['name']}\u201d. It's used from the next sweep."


def delete_rule(asked: dict) -> str:
    with _changing_rules(asked) as rules:
        gone = rule_view(rules.pop(_index(asked, rules)), 0, {})
    return f"Deleted the rule \u201c{gone['name']}\u201d."


def switch_rule(asked: dict) -> str:
    with _changing_rules(asked) as rules:
        index = _index(asked, rules)
        if not isinstance(rules[index], dict):
            raise Refused("That rule can't be read. Delete it instead.")
        rules[index]["enabled"] = asked.get("on") is True
    return ""


def move_rule(asked: dict) -> str:
    with _changing_rules(asked) as rules:
        index, to = _index(asked, rules), asked.get("to")
        if to not in (index - 1, index + 1) or not 0 <= to < len(rules):
            raise Refused("That rule can't move any further.")
        rules[index], rules[to] = rules[to], rules[index]
    return ""


def try_rule(asked: dict) -> dict:
    """Which messages now in Spam a rule would catch. The matching runs in a
    process of its own, as a badly made pattern can take hours and only a
    process can be stopped."""
    made = _made_rule(asked.get("rule"))
    with work.lock:
        left, ready = work.left, work.read_at is not None and not work.reading
    if not ready:
        raise Refused("Your Spam is still being read. Try again in a moment.")
    unread = [one["account"].folder for one in left if "problem" in one]
    mail = [m for one in left for m in one.get("mail", [])]
    try:
        done = subprocess.run([sys.executable, "-B", os.path.abspath(__file__), "try"], input=json.dumps({"rule": made, "mail": mail}),
                              capture_output=True, text=True, timeout=TRY_SECONDS)
        outcomes = json.loads(done.stdout)
        caught = [n for n, result in enumerate(outcomes) if result == "matched"]
    except subprocess.TimeoutExpired:
        raise Refused("This rule takes too long to check, so a sweep would skip it. Simplify its pattern: avoid repeats inside "
                      "repeats, such as (a+)+.")
    except ValueError:
        raise Refused("The rule couldn't be tried. Close the control panel, open it again and try once more.")
    coverage = [{"folder": row["account"].folder, "tested": len(row["mail"]),
                 "omitted": max(0, row["total"] - len(row["mail"]))} for row in left if "mail" in row]
    return {"total": len(mail), "unread": unread, "coverage": coverage,
            "excluded": outcomes.count("excluded"), "unknown": outcomes.count("unknown"),
            "caught": [{"from": common.display_names(mail[n]["from"]), "subject": common.display_subject(mail[n]["subject"])} for n in caught]}


def _kind(asked: dict) -> str:
    if asked.get("kind") not in KINDS:
        raise Refused("That account isn't one this program knows. Reload the page.")
    return asked["kind"]


def _address(value, what: str) -> str:
    address = _text(value, what, 254).strip()
    if not re.fullmatch(r"[^\s@<>\",;]+@[^\s@<>\",;]+\.[^\s@<>\",;]+", address):
        raise Refused(f"{what} isn't an email address. Check it for typing mistakes.")
    return address


_verified_file = None


def legacy_identity(address):
    try:
        stat = os.stat(common.CREDENTIALS_PATH)
        creds = accounts.load_credentials()
        if creds and creds["email"].strip().casefold() == address.casefold():
            return (address, stat.st_ino, stat.st_mtime_ns, stat.st_size)
    except (OSError, UserFacingError):
        pass
    return None


def save_account(asked: dict) -> str:
    """Sign in first, and save only what worked."""
    kind = _kind(asked)
    address = _address(asked.get("address"), f"The {LABELS[kind]} address")
    password = "".join(_text(asked.get("password", ""), "The app password", 200).split())  # Google shows it with spaces
    account = Account(kind, address)
    if password and not keychain.usable(password):
        raise Refused("That app password has characters they never contain. Copy it again from the page where it was made.")
    if not password:
        password = accounts.password(account)
    with mailbox_io.opened(account, password=password) as box:
        login = box.login
    keychain.save(address, password)
    global _verified_file
    if kind == "gmail":
        _verified_file = None
        original = legacy_identity(address)
        if original:
            saved = keychain.read(address)
            if not saved:
                raise Refused("Verify the Keychain password before removing the old file.")
            with mailbox_io.opened(account, password=saved):
                _verified_file = original
    with changing_config() as config:
        if not isinstance(config.get("accounts"), dict):
            config["accounts"] = {}
        before = config["accounts"].get(kind)
        before = before if isinstance(before, dict) else {}
        config["accounts"][kind] = {"address": address, "enabled": before.get("enabled", True) is True}
        if login != address:
            config["accounts"][kind]["login"] = login
        if config.get("digest_recipient") in (None, "", "you@example.com"):
            config["digest_recipient"] = address
        on = config["accounts"][kind]["enabled"]
    _forget_problem(kind)
    common.note_state(delivery_problem=None)
    work.read_mail()
    return f"Signed in to {LABELS[kind]} and saved. " + (f"The next sweep cleans {account.folder}." if on else f"{account.folder} is off, so it's left alone.")


def _forget_problem(kind: str) -> None:
    """The last sweep's trouble with this account has been put right."""
    last = load_state().get("sweep")
    if isinstance(last, dict) and isinstance(last.get("results"), dict) and last["results"].pop(kind, None):
        common.note_state(sweep=last)


def switch_account(asked: dict) -> str:
    kind, on = _kind(asked), asked.get("on") is True
    with changing_config() as config:
        found = {a.kind: a for a in accounts.load_accounts(config)[0]}
        if kind not in found:
            raise Refused(f"Set up {LABELS[kind]} first: fill in its address and app password, then choose Save and test sign-in.")
        if not isinstance(config.get("accounts"), dict):
            config["accounts"] = {}
        item = config["accounts"].get(kind)
        config["accounts"][kind] = {**(item if isinstance(item, dict) else {"address": found[kind].address}), "enabled": on}
    common.note_state(delivery_problem=None)
    work.read_mail()
    return f"{accounts.FOLDERS[kind]} is {'on: the next sweep cleans it' if on else 'off: it is left alone'}."


def save_recipient(asked: dict) -> str:
    address = _address(asked.get("address"), "The digest's address")
    if not common.valid_recipient(address):
        raise Refused("Enter one valid digest recipient.")
    with changing_config() as config:
        config["digest_recipient"] = address
    common.note_state(delivery_problem=None)
    return f"Saved. The digest goes to {address}."


def switch_usage(asked):
    on = asked.get("on") is True
    with changing_config() as config:
        if on and not usage.enabled(config):
            config["usage_enabled_at"] = time.time_ns()
        config["usage_reporting"] = on
    return "Usage reporting preference saved."


def delivery_mode(asked):
    with changing_config() as config:
        config["attention_only"] = asked.get("on") is True
    return "Digest delivery preference saved."


def switch_forever(asked: dict) -> str:
    with changing_config() as config:
        config["spam_domain_perm_delete"] = asked.get("on") is True
    return ""


def switch_auto(asked: dict) -> str:
    on = asked.get("on") is True
    with changing_config() as config:
        config[sweeper.ON] = on
    sweeper.start()
    return "Automatic sweeping is on." if on else "Automatic sweeping is off. The daily run carries on."


def delete_old_file(asked: dict) -> str:
    global _verified_file
    if asked.get("confirm") is not True or not _verified_file:
        raise Refused("Verify the original Gmail sign-in and confirm removal first.")
    with common.settings_lock():
        config = load_config()
        account = next((a for a in accounts.load_accounts(config)[0] if a.kind == "gmail"), None)
        if not account or "gmail" not in config.get("accounts", {}) or legacy_identity(account.address) != _verified_file:
            raise Refused("The Gmail account or original file changed. The file was kept.")
        saved = keychain.read(account.address)
        if not saved:
            raise Refused("Verify the Keychain password again. The file was kept.")
        with mailbox_io.opened(account, password=saved):
            pass
        if legacy_identity(account.address) != _verified_file:
            raise Refused("The original file changed. It was kept.")
        os.remove(common.CREDENTIALS_PATH)
        _verified_file = None
    return "Deleted credentials.json. Gmail’s app password is in the Keychain."


def restore_config(_asked: dict) -> str:
    with common.settings_lock():
        return _restore()


def _restore():
    """Put back the last config.json that could be read. The broken one is
    kept beside it."""
    try:
        load_config()
    except UserFacingError:
        pass
    else:
        raise Refused("Your settings can be read again, so nothing was changed. Reload the page.")
    if not os.path.exists(common.CONFIG_LAST_GOOD_PATH):
        raise Refused("There's no earlier version to put back. The Rules section of README.md shows how config.json is written.")
    if os.path.exists(common.CONFIG_PATH):
        stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S-%f")
        damaged = os.path.join(common.BASE_DIR, f"config.broken-{stamp}-{secrets.token_hex(4)}.json")
        with open(common.CONFIG_PATH, "rb") as source, open(damaged, "xb") as backup:
            os.fchmod(backup.fileno(), 0o600)
            shutil.copyfileobj(source, backup)
            backup.flush()
            os.fsync(backup.fileno())
    recovered = load_config(common.CONFIG_LAST_GOOD_PATH)
    common.assign_ids(recovered)
    recovered["usage_reporting"] = False
    recovered["spam_domain_perm_delete"] = False
    recovered["spam_domain_perm_delete_epoch"] = secrets.token_hex(12)
    recovered["sweep_automatically_epoch"] = secrets.token_hex(12)
    common._write_json(recovered, common.CONFIG_PATH)
    common.keep_last_good(recovered)
    work.read_mail()
    return "Settings restored. Permanent deletion is off. Usage reporting is off. You can change either in Settings."


def trash(asked: dict) -> str:
    """Move one message from Spam to Trash, if it's still the one on the page."""
    try:
        account, listed = work.find(asked.get("id"))
    except Refused:
        work.read_mail()
        raise
    mark, uid = listed["mark"], listed["uid"]
    try:
        with common.one_run_at_a_time(common.MOMENT), common.settings_lock():
            common.active_account(account, load_config())
            common.preserve_previous()
            with mailbox_io.opened(account, may_delete=True) as box:
                _move_listed(box, uid, mark, account)
            common.append_log({"timestamp": datetime.now(timezone.utc).isoformat(), "account": account.kind, "uid": str(uid),
                               "from": listed["from"], "subject": listed["subject"], "check": "hand", "matched_rule": TRASHED_BY_YOU,
                               "deletion_type": "trash", "version": common.PROJECT_VERSION})
    except Busy:
        raise Refused("A sweep or digest is running, so nothing was moved. Wait for it to finish, then try again.")
    except mailbox_io.Unconfirmed as error:
        common.logger.warning("%s", error)
        work.read_mail()
        raise
    except (UserFacingError, OSError):
        work.read_mail()
        raise
    activity.record("manual")
    work.gone(mark)
    return f"Moved \u201c{common.display_subject(listed['subject'], 60)}\u201d to Trash."


def _move_listed(box, uid, mark, account):
    raw = box.read(uid)
    try:
        if raw is None or box.mark(uid, raw) != mark:
            raise mailbox_io.Gone()
        box.change(uid, raw)
    except mailbox_io.Gone:
        raise Refused(f"That message isn't in {account.folder} any more, so nothing was moved. Refreshing the list.")


def run_now(asked: dict) -> str:
    if asked.get("what") not in ("sweep", "digest"):
        raise Refused("That can't be run. Reload the page.")
    work.run(asked["what"])
    return ""


def opened() -> None:
    """The page has just been opened: sweep, if there's an account to clean.
    Settings that can't be read are left for the page to explain."""
    with contextlib.suppress(Exception):  # the page says if it isn't going
        sweeper.start()
    try:
        found, _ = accounts.load_accounts(load_config())
        if any(a.enabled for a in found):
            return work.run("sweep", opening=True)
    except Exception:  # as in _read: the state request says what's wrong
        pass
    work.read_mail()


def read_again(_asked: dict) -> str:
    work.read_mail()
    return ""


ACTIONS = {"usage": switch_usage, "rule/save": save_rule, "rule/delete": delete_rule, "rule/switch": switch_rule, "rule/move": move_rule, "account/save": save_account,
           "account/switch": switch_account, "recipient": save_recipient, "delivery": delivery_mode, "forever": switch_forever, "auto": switch_auto, "old-file": delete_old_file,
           "restore": restore_config, "run": run_now, "trash": trash, "read": read_again}


# ---------------------------------------------------------------------------
# The web server
# ---------------------------------------------------------------------------

class Panel(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, keys: list, port: int = 0):
        super().__init__(("127.0.0.1", port), Handler)
        self.once, self.owner, self.sessions, self.used, self.opening = keys[0], keys[1], set(), time.monotonic(), threading.Lock()

    def handle_error(self, request, client_address):
        pass  # a browser that hung up; nothing about it is worth a log line

    def watch(self) -> None:
        # This clock stands still while the Mac sleeps, so a page left open overnight still works.
        while time.monotonic() - self.used < IDLE or work.running:
            time.sleep(1)
        self.shutdown()


def _same(one, other) -> bool:
    return bool(one) and bool(other) and hmac.compare_digest(str(one).encode(), str(other).encode())


class Handler(http.server.BaseHTTPRequestHandler):
    server_version, sys_version = "MySpamSieve", ""
    timeout = 60

    def log_message(self, *_):
        pass

    def _send(self, code: int, body, kind: str = "application/json; charset=utf-8") -> None:
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        for name, value in HEADERS.items():
            self.send_header(name, value)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def _here(self) -> bool:
        """Not a name somebody else made to point at this Mac."""
        return self.headers.get_all("Host") == [f"127.0.0.1:{self.server.server_port}"]

    def _allowed(self) -> bool:
        """Only this page may ask, not another website."""
        here = f"http://127.0.0.1:{self.server.server_port}"
        return self._here() and self.headers.get("Origin", here) == here and self.headers.get("Sec-Fetch-Site", "same-origin") in ("same-origin", "none")

    def do_GET(self):
        # The page itself may be opened from anywhere; it holds nothing private.
        if not (self._here() if self.path == "/" else self._allowed()):
            return self._send(403, {"problem": "Refused."})
        if self.path not in FILES:
            return self._send(404, {"problem": "There's nothing here."})
        name, kind = FILES[self.path]
        with open(os.path.join(WEB, name), "rb") as f:
            body = f.read()
        if name == "index.html":
            body = body.replace(b"{VERSION}", common.PROJECT_VERSION.encode())
        self._send(200, body, kind)

    def do_POST(self):
        if not self._allowed() or self.headers.get_content_type() != "application/json":
            return self._send(403, {"problem": "Refused."})
        try:
            size = int(self.headers.get("Content-Length", ""))
            if not 0 <= size <= BIGGEST:
                raise ValueError
            asked = json.loads(self.rfile.read(size))
            if not isinstance(asked, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return self._send(400, {"problem": "That request couldn't be understood. Reload the page and try again."})
        name = self.path[len("/api/"):] if self.path.startswith("/api/") else ""
        if name == "open":
            with self.server.opening:
                if not _same(asked.get("key"), self.server.once):
                    return self._send(401, {"problem": "That address has already been used."})
                self.server.once, session = None, secrets.token_urlsafe(32)
                self.server.sessions.add(session)
            # The key works once, so reloading the page doesn't sweep again.
            opened() if asked.get("sweep") is True else work.read_mail()
            return self._send(200, {"session": session})
        if name == "stop" and _same(asked.get("owner"), self.server.owner):
            self._send(200, {})
            return threading.Thread(target=self.server.shutdown).start()
        if not any([_same(self.headers.get("X-Session"), s) for s in self.server.sessions]):
            return self._send(401, {"problem": "This page isn't signed in."})
        self.server.used = time.monotonic()
        self._send(*self._answer(name, asked))

    @staticmethod
    def _answer(name: str, asked: dict) -> tuple:
        try:
            if name == "state":
                return 200, {"state": state()}
            if name == "rule/try":
                return 200, {"tried": try_rule(asked)}
            if name not in ACTIONS:
                return 404, {"problem": "This page is out of date. Reload it."}
            return 200, {"say": ACTIONS[name](asked), "state": state()}
        except UserFacingError as e:
            answer = {"problem": str(e)}
            try:
                answer["state"] = state()
            except UserFacingError:
                answer["unreadable"], answer["spare"] = True, os.path.exists(common.CONFIG_LAST_GOOD_PATH)
            return 409, answer
        except Exception as e:  # say where it happened, never what was being handled
            last = traceback.extract_tb(e.__traceback__)[-1]
            spot = f"{type(e).__name__}, {os.path.basename(last.filename)} line {last.lineno}"
            if isinstance(e, PermissionError):
                return 500, {"problem": describe_failure(e)}
            return 500, {"problem": f"Something unexpected went wrong ({spot}). Reload the page to see what was saved. If it carries on, "
                                    "report it with the words in brackets."}


# ---------------------------------------------------------------------------
# Starting and stopping
# ---------------------------------------------------------------------------

def _about() -> dict:
    try:
        with open(ABOUT_PATH, encoding="utf-8") as f:
            about = json.load(f)
        return about if isinstance(about, dict) else {}
    except (OSError, ValueError):
        return {}


def stop() -> None:
    """Stop the panel that's running, if one is."""
    about = _about()
    try:
        link = http.client.HTTPConnection("127.0.0.1", int(about["port"]), timeout=5)
        link.request("POST", "/api/stop", json.dumps({"owner": about["owner"]}), {"Content-Type": "application/json"})
        link.getresponse().read()
        link.close()
    except (KeyError, TypeError, ValueError, OSError, http.client.HTTPException):
        pass  # it had already stopped


def start() -> str:
    """Start it in the background. Returns the address to open, which works
    once. A panel already open is replaced, so there's only ever one."""
    stop()
    # A new installation. If there's an earlier version, the page offers that instead.
    if not os.path.exists(common.CONFIG_PATH) and not os.path.exists(common.CONFIG_LAST_GOOD_PATH):
        common._write_json(NEW_CONFIG, common.CONFIG_PATH)
    once, owner = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    going = subprocess.Popen([sys.executable, "-B", os.path.abspath(__file__), "serve"], cwd=common.BASE_DIR, stdin=subprocess.PIPE,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, text=True)
    going.stdin.write(json.dumps([once, owner]))  # not on the command line, where other programs could see them
    going.stdin.close()
    until = time.monotonic() + 20
    while time.monotonic() < until:
        about = _about()
        if about.get("owner") == owner:
            going.returncode = 0  # it carries on by itself
            return f"http://127.0.0.1:{about['port']}/#{once}"
        if going.poll() is not None:
            break
        time.sleep(0.1)
    raise UserFacingError("The control panel didn't start. Restart the Mac, then try again. If it still doesn't, download My Spam Sieve "
                          "again (INSTALL.md): your settings are kept.")


def serve() -> None:
    os.umask(0o077)
    keys = json.load(sys.stdin)
    server = Panel(keys)
    common._write_json({"port": server.server_port, "owner": keys[1]}, ABOUT_PATH)
    threading.Thread(target=server.watch, daemon=True).start()
    server.serve_forever()
    server.server_close()
    if _about().get("owner") == keys[1]:
        os.remove(ABOUT_PATH)


def main() -> None:
    try:
        address = start()
    except (UserFacingError, OSError) as e:
        sys.exit(describe_failure(e))  # the Shortcut shows this
    if subprocess.run(["/usr/bin/open", address]).returncode:
        sys.exit("The control panel started, but your browser didn't open. Choose a default browser in System Settings, Desktop & Dock, "
                 "then try again.")


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    if what == "serve":
        serve()
    elif what == "try":
        given = json.load(sys.stdin)
        tried = compile_rule(given["rule"])
        print(json.dumps([evaluate(tried, m) for m in given["mail"]]))
    else:
        main()
