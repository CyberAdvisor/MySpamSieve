"""
The daily run, started by a macOS Shortcut: cleans Spam, then emails the
digest.

    python3 daily.py

The digest is a step of its own, so it's sent even if the sweep fails, and
says what went wrong.

Version: 2.0.0

Change log:
  - v2.0.0: New file. Replaces 1.x's two Shortcuts with one.
"""
import sys
from datetime import datetime, timedelta, timezone
from typing import Optional

import digest
import sweep
from common import MOUNTAIN_TZ, Busy, attempt, clear_run_log, load_state, logger, note_state, one_run_at_a_time

WAIT = 600                     # seconds to let a run started by hand finish first
MISSED = timedelta(hours=36)   # longer than this since the last daily run means one was missed


def missed(now: datetime) -> Optional[str]:
    """What to say if daily runs were missed, or None."""
    try:
        last = datetime.fromisoformat(load_state()["daily"]["at"])
        if now - last <= MISSED:
            return None
    except (KeyError, TypeError, ValueError):
        return None  # the first daily run
    return (f"No daily run since {last.astimezone(MOUNTAIN_TZ).strftime('%Y-%m-%d %H:%M')}, until this one. The Mac was probably "
            "off, asleep or logged out. If it wasn't, check the automation in the Shortcuts app.")


def run() -> bool:
    with one_run_at_a_time(WAIT):
        clear_run_log()
        now = datetime.now(timezone.utc)
        late = missed(now)
        swept = attempt("Sweep", sweep.sweep)
        sent = attempt("Digest", lambda: digest.digest(late))
        if sent:  # otherwise the next digest still needs to say a run was missed
            note_state(daily={"at": now.isoformat()})
        return swept and sent


if __name__ == "__main__":
    try:
        fine = run()
    except Busy as e:
        logger.error("The daily run didn't start: %s", e)
        fine = False
    sys.exit(0 if fine else 1)
