"""
My Spam Sieve's rules: checking them, and finding the first that matches.

One condition, as in 1.x:
    {"name": "Prize bait", "field": "subject", "pattern": "free.*prize"}

Several conditions, and exceptions:
    {"name": "Fake PayPal invoices",
     "all":    [{"field": "from", "match": "contains", "pattern": "paypal"},
                {"field": "body", "match": "contains", "pattern": "call to cancel"}],
     "except": [{"field": "from", "match": "contains", "pattern": "@paypal.com"}]}

Every condition in "all" must match. Any one exception stops the rule.
"match" is "regex" (the default), "contains", "is" or "address". Nothing is
case-sensitive. A match always moves the message to Trash: 1.x's
"perm_delete" on a rule is ignored.

"list_in_digest": true lists the sender and subject of each message the rule
caught in the digest; false gives only a count.

Version: 2.0.0

Change log:
  - v2.0.0 (2026-12-17): New file. Rule checking moved here from common.py. Added several
    conditions, exceptions and plain matches. Rules only use Trash. A rule
    that takes too long on one message is dropped for that run.
"""
import re
import signal
import threading
from dataclasses import dataclass
from typing import Callable, Optional

from common import one_line

FIELDS = ("subject", "from", "to", "body")
KINDS = ("regex", "contains", "is", "address")
SLOW_SECONDS = 5  # how long one rule may take on one message


@dataclass(frozen=True)
class Rule:
    name: str
    conditions: tuple  # of (field, compiled pattern)
    exceptions: tuple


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
    if "all" in rule:
        if "field" in rule or "pattern" in rule:
            raise Mistake('it has both "all" and a "field" or "pattern" of its own; move that into "all"')
        if not isinstance(rule["all"], list) or not rule["all"]:
            raise Mistake('"all" must be a list with at least one condition')
        conditions = [_condition(c, f"condition {n}") for n, c in enumerate(rule["all"], 1)]
    else:
        conditions = [_condition(rule, "it")]
    exceptions = rule.get("except", [])
    if not isinstance(exceptions, list):
        raise Mistake('"except" must be a list')
    return Rule(str(rule.get("name", "")), tuple(conditions),
                tuple(_condition(c, f"exception {n}") for n, c in enumerate(exceptions, 1)))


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


def matches(rule: Rule, fields: dict) -> bool:
    def hit(condition):
        field, pattern = condition
        text = fields.get(field) or ""
        # Long headers arrive split over lines, and spammers add odd spaces and
        # hidden characters, so look at the header as it's shown as well.
        return pattern.search(text) or (field != "body" and pattern.search(one_line(text)))
    return all(hit(c) for c in rule.conditions) and not any(hit(c) for c in rule.exceptions)


def first_match(fields: dict, ready: list[Rule], too_slow: Optional[Callable[[Rule], None]] = None) -> Optional[Rule]:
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
                found = matches(rule, fields)
                signal.setitimer(signal.ITIMER_REAL, 0)
            except _Slow:
                ready.remove(rule)
                if too_slow:
                    too_slow(rule)
                continue
            if found:
                return rule
        return None
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)
