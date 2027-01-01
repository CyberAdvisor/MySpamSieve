"""
My Spam Sieve's rules: checking them, and finding the first that matches.

One condition, as in 1.x:
    {"name": "Prize bait", "field": "subject", "pattern": "free.*prize"}

Several conditions, and exceptions:
    {"name": "Fake PayPal invoices",
     "all":    [{"field": "from", "match": "contains", "pattern": "paypal"},
                {"field": "body", "match": "contains", "pattern": "call to cancel"}],
     "except": [{"field": "from", "match": "contains", "pattern": "@paypal.com"}]}

Every condition in "all" must match. Use "any" instead for alternatives. Any one exception stops the rule.
"match" is "regex" (the default), "contains", "is" or "address". Nothing is
case-sensitive. A match always moves the message to Trash: 1.x's
"perm_delete" on a rule is ignored.

"list_in_digest": true lists the sender and subject of each message the rule
caught in the digest; false gives only a count.

Version: 3.1.0

Change log:
  - v3.1.0 (2027-01-01): Support alternative conditions with shared exceptions.
  - v3.0.0 (2026-12-31): Expose rule outcomes during the existing first-match check.
  - v3.0.0 (2026-12-31): Apply the same display-name checks to raw address conditions.
  - v3.0.0 (2026-12-30): Use validated header mailboxes for rules and exceptions.
  - v3.0.0 (2026-12-30): Match parsed addresses and clean subjects, and distinguish rule exceptions.
  - v2.0.0 (2026-12-17): New file. Rule checking moved here from common.py. Added several
    conditions, exceptions and plain matches. Rules only use Trash. A rule
    that takes too long on one message is dropped for that run.
"""
import re
import signal
import threading
from dataclasses import dataclass
from typing import Callable, Optional

from common import clean_subject, one_line, parse_mailboxes


class Ambiguous(ValueError):
    pass


@dataclass(frozen=True)
class Address:
    target: str

    def search(self, text, field):
        if not text:
            return False
        addresses = parse_mailboxes(field, text)
        if addresses is None:
            raise Ambiguous()
        return any(address.casefold() == self.target for address in addresses)


FIELDS = ("subject", "from", "to", "body")
KINDS = ("regex", "contains", "is", "address")
SLOW_SECONDS = 5  # how long one rule may take on one message


@dataclass(frozen=True)
class Rule:
    name: str
    conditions: tuple  # of (field, compiled pattern)
    exceptions: tuple
    rule_id: str = ""
    match_any: bool = False


class Mistake(Exception):
    """What's wrong with a rule, worded to follow 'was skipped: '."""


def _condition(item, what: str) -> tuple:
    if not isinstance(item, dict):
        raise Mistake(f"{what} isn't written as {{ ... }}")
    if item.get("field") not in FIELDS:
        raise Mistake(f'{what} needs a "field" that is subject, from, to or body')
    pattern, kind = item.get("pattern"), item.get("match", "regex")
    if not isinstance(pattern, str) or not pattern.strip():
        raise Mistake(f'{what} needs a "pattern" in quotes; an empty one would match every message')
    if kind not in KINDS:
        raise Mistake(f'{what} has a "match" that isn\'t regex, contains, is or address')
    # Plain words match however the message spaces them or breaks its lines.
    plain = r"\s+".join(re.escape(word) for word in pattern.split())
    if kind == "contains":
        pattern = plain
    elif kind == "is":
        pattern = rf"\A\s*{plain}\s*\Z"
    elif kind == "address" and item["field"] in ("from", "to"):
        return item["field"], Address(pattern.strip().casefold())
    elif kind == "address":
        # Not part of a longer address, nor one shown as somebody's name.
        after = r"(?![^<]*<)" if item["field"] == "from" else ""
        pattern = rf"(?<![\w.!#$%&'*+/=?^`{{|}}~-]){plain}(?![\w-]|\.\w){after}"
    try:
        return item["field"], re.compile(pattern, re.IGNORECASE)
    except (re.error, RecursionError, OverflowError) as e:
        raise Mistake(f"{what} isn't a valid pattern ({e})")


def compile_rule(rule: dict) -> Rule:
    """Check one rule. Raises Mistake if anything in it is wrong."""
    if "any" in rule and "all" in rule:
        raise Mistake('choose either "all" or "any" for the conditions')
    group = "any" if "any" in rule else "all"
    if group in rule:
        if "field" in rule or "pattern" in rule:
            raise Mistake(f'it has both "{group}" and a "field" or "pattern" of its own')
        if not isinstance(rule[group], list) or not rule[group]:
            raise Mistake(f'"{group}" must be a list with at least one condition')
        conditions = [_condition(c, f"condition {n}") for n, c in enumerate(rule[group], 1)]
    else:
        conditions = [_condition(rule, "it")]
    exceptions = rule.get("except", [])
    if not isinstance(exceptions, list):
        raise Mistake('"except" must be a list')
    return Rule(str(rule.get("name", "")), tuple(conditions),
                tuple(_condition(c, f"exception {n}") for n, c in enumerate(exceptions, 1)), rule.get("id", ""), match_any=group == "any")


def compile_rules(items: list) -> tuple[list[Rule], list[str]]:
    """Return (the rules to use, in order, and what's wrong with the others).

    A mistake anywhere in a rule skips the whole rule: without one of its
    exceptions, say, it could catch mail it was meant to leave alone.
    """
    ready, wrong, names = [], [], set()
    for number, item in enumerate(items, 1):
        if not isinstance(item, dict):
            wrong.append(f"Rule number {number} was skipped: it isn't written as {{ ... }}.")
            continue
        name = str(item.get("name") or f"<unnamed rule #{number}>")
        enabled = item.get("enabled", True)
        if not isinstance(enabled, bool):
            wrong.append(f'The rule "{name}" isn\'t running: "enabled" must be true or false, without quotes.')
            continue
        if not enabled:
            continue
        try:
            rule = compile_rule({**item, "name": name})
        except Mistake as e:
            wrong.append(f'The rule "{name}" was skipped: {e}.')
            continue
        if name in names:
            wrong.append(f'Two rules are called "{name}". Both run, but give them different names to tell them apart.')
        names.add(name)
        ready.append(rule)
    return ready, wrong


def listed_in_digest(item: dict, config: dict) -> bool:
    """Whether the digest lists each message a rule caught, or only counts
    them. A rule from 1.x, which has no such setting, keeps what 1.x did:
    mail was listed, except permanently deleted mail if
    rule_deleted_summary_only was on."""
    if "list_in_digest" in item:
        return item["list_in_digest"] is True
    return not (item.get("perm_delete") is True and config.get("rule_deleted_summary_only") is True)


class _Slow(Exception):
    pass


def evaluate(rule: Rule, fields: dict) -> str:
    if fields.get("unreadable"):
        return "unknown"

    def hit(condition):
        field, pattern = condition
        text = fields.get(field) or ""
        # Long headers arrive split over lines, and spammers add odd spaces and
        # hidden characters, so look at the header as it's shown as well.
        if isinstance(pattern, Address):
            if "addresses" in fields:
                return any(a.casefold() == pattern.target for a in fields["addresses"][field])
            return pattern.search(text, field)
        if field == "subject":
            return pattern.search(text) or pattern.search(clean_subject(text)) or pattern.search(one_line(text))
        return pattern.search(text) or (field != "body" and pattern.search(one_line(text)))
    try:
        combine = any if rule.match_any else all
        if not combine(hit(c) for c in rule.conditions):
            return "miss"
        return "excluded" if any(hit(c) for c in rule.exceptions) else "matched"
    except Ambiguous:
        return "unknown"


def matches(rule: Rule, fields: dict) -> bool:
    return evaluate(rule, fields) == "matched"


def first_match(fields: dict, ready: list[Rule], too_slow: Optional[Callable[[Rule], None]] = None,
                outcomes: Optional[set] = None) -> Optional[Rule]:
    """Return the first rule that matches, or None.

    A badly made pattern can take hours on an unlucky message. Such a rule is
    stopped, taken out of `ready` and passed to too_slow(). This needs the
    main thread, as Python only delivers alarms there.
    """
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("first_match() must run in the main thread")

    def stop(*_):
        raise _Slow()

    before = signal.signal(signal.SIGALRM, stop)
    try:
        for rule in list(ready):
            try:
                signal.setitimer(signal.ITIMER_REAL, SLOW_SECONDS)
                outcome = evaluate(rule, fields)
                signal.setitimer(signal.ITIMER_REAL, 0)
            except _Slow:
                ready.remove(rule)
                if too_slow:
                    too_slow(rule)
                continue
            if outcomes is not None:
                outcomes.add(outcome)
            if outcome == "matched":
                return rule
        return None
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)
