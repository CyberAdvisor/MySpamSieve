"""My Spam Sieve 3.0.0. Local workload totals without message content.

A message joins the month's population on first examination. Later rule
changes can produce additional confirmed actions but cannot increase the
initial handling percentage. Only current folder IDs are needed to deduplicate.

Change log:
  - v3.0.0 (2026-12-30): Add rolling rule counts and monthly workload history.
"""
import hashlib
import json
import os
from collections import Counter
from datetime import date, timedelta

import common


def scope(box):
    key = "\0".join((box.account.kind, box.account.address, box.spam, box.validity))
    return hashlib.sha256(key.encode()).hexdigest()


def previously_checked(box):
    try:
        with open(os.path.join(common.PREVIOUS, "seen.json"), encoding="utf-8") as source:
            row = json.load(source)["accounts"][box.account.kind]
        if row["address"] == box.account.address and row["validity"] == box.validity:
            return {uid for uid in row["uids"] if type(uid) is int}
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return set()


def month_window(today):
    oldest = today.replace(day=1, year=today.year - 1)
    return oldest.isoformat()[:7], today.isoformat()[:7]


def record(kind=None, box=None, batch=None, day=None):
    try:
        _record(kind, box, batch, day)
    except (common.Busy, OSError, TypeError, AttributeError, ValueError) as error:
        common.logger.warning("Could not record statistics (%s). History may be incomplete.", type(error).__name__)


def _record(kind, box, batch, day):
    """Merge a sweep batch or one manual/monitor event under the shared state lock."""
    today = day or date.fromisoformat(common.local_date())
    oldest, month = month_window(today)
    key = today.isoformat()
    with common.edit_state() as state:
        data = state.setdefault("activity", {"format": 1})
        months = data.setdefault("months", {})
        for label in list(months):
            if label < oldest:
                del months[label]
        totals = Counter(months.get(month, {}))
        if kind:
            totals[kind] += 1
        if batch is not None:
            days = data.setdefault("days", {})
            for label in list(days):
                if label < (today - timedelta(days=29)).isoformat():
                    del days[label]
            counts = Counter(days.get(key, {}))
            folders = data.setdefault("folders", {})
            identity = scope(box)
            previous = set(folders.get(identity, []))
            # Previously checked 2.2 mail is a rescan, even when it arrived this month.
            if identity not in folders:
                previous.update(previously_checked(box))
            for uid, outcome in batch["results"].items():
                if uid not in previous:
                    totals["examined"] += 1
                    totals["handled" if outcome else "review"] += 1
                if outcome:
                    totals["domain" if outcome == "domain" else "rules"] += 1
                    if outcome != "domain":
                        counts[outcome] += 1
            remaining = (previous | set(batch["results"])).intersection(batch["uids"])
            folders[identity] = sorted(uid for uid in remaining if not batch["results"].get(uid))
            days[key] = dict(counts)
            if batch.get("complete"):
                data.setdefault("coverage", {})[key] = True
            if not batch.get("complete"):
                totals["partial"] = 1
        data["coverage"] = {d: v for d, v in data.get("coverage", {}).items()
                            if d >= (today - timedelta(days=30)).isoformat()}
        months[month] = dict(totals)


def overview(state, day=None):
    try:
        return _overview(state, day)
    except (TypeError, AttributeError, ValueError):
        return _overview({}, day)


def _overview(state, day=None):
    """Return only aggregate values to the browser."""
    today = day or date.fromisoformat(common.local_date())
    month = today.isoformat()[:7]
    data = state.get("activity", {})
    totals = Counter(data.get("months", {}).get(month, {}))
    recent = Counter()
    coverage = data.get("coverage", {})
    tracked = month_days = 0
    for n in range(31):
        label = (today - timedelta(days=n)).isoformat()
        if n < 30:
            recent.update(data.get("days", {}).get(label, {}))
            tracked += int(bool(coverage.get(label)))
        if label.startswith(month) and coverage.get(label):
            month_days += 1
    stats = {k: totals[k] for k in ("examined", "domain", "rules", "handled", "review", "manual", "interruptions")}
    stats.update(month=month, days=month_days, partial=bool(totals["partial"] or month_days < today.day),
                 percent=round(100 * totals["handled"] / totals["examined"], 1) if totals["examined"] else None,
                 average=round(totals["review"] / month_days, 1) if month_days else None)
    return stats, recent, tracked
