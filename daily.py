"""
The daily run, started by a macOS Shortcut: cleans Spam, then checks whether a
digest is due.

    python3 daily.py

The digest is a step of its own, so it's sent even if the sweep fails, and
says what went wrong. Then it starts automatic sweeping (sweeper.py) if that's
switched on and isn't going, as after the Mac restarts.

Version: 3.0.2

Change log:
  - v3.0.2 (2027-01-01): Log past scheduling gaps and pass current sweep status to the digest.
  - v3.0.0 (2026-12-30): Keep daily checks independent of optional quiet-day delivery.
  - v2.2.0 (2026-12-29): Starts automatic sweeping, and says if it had stopped.
  - v2.0.0 (2026-12-17): New file. Replaces 1.x's two Shortcuts with one.
"""
import sys
from datetime import datetime, timedelta, timezone
from typing import Optional

import digest
import sweep
import sweeper
from common import MOUNTAIN_TZ, Busy, attempt, clear_run_log, describe_failure, load_config, load_state, logger, note_state, one_run_at_a_time

WAIT = 600                     # seconds to let a run started by hand finish first
MISSED = timedelta(hours=36)   # longer than this since the last daily run means one was missed


def missed_since(now: datetime) -> Optional[str]:
    """When the last daily run was, if it's so long ago that one was missed."""
    try:
        last = datetime.fromisoformat(load_state()["daily"]["at"])
        return last.astimezone(MOUNTAIN_TZ).strftime("%Y-%m-%d %H:%M") if now - last > MISSED else None
    except (KeyError, TypeError, ValueError):
        return None  # there hasn't been one yet


def missed(now: datetime) -> Optional[str]:
    """Diagnostic notice for a gap between daily runs."""
    last = missed_since(now)
    return last and (f"No daily run since {last}, until this one. The Mac was probably "
            "off, asleep or logged out. If it wasn't, check the automation in the Shortcuts app.")


def start_automatic() -> bool:
    try:
        sweeper.start()
        return True
    except Exception as e:
        logger.error("Automatic sweeping didn't start: %s", describe_failure(e))
        return False


def note_if_stopped() -> None:
    last = (load_state().get("auto") or {}).get("at")  # none until it has swept once
    if last and sweeper.stopped(load_config()):
        logger.warning("Automatic sweeping had stopped. It last swept on %s, and this daily run starts it again. It's normal after the Mac "
                       "restarts or you log out. If it happens without that, report it.",
                       datetime.fromisoformat(last).astimezone(MOUNTAIN_TZ).strftime("%Y-%m-%d at %H:%M"))


def run() -> bool:
    with one_run_at_a_time(WAIT):
        clear_run_log()
        now = datetime.now(timezone.utc)
        late = missed(now)
        if late:
            logger.warning("%s", late)
        attempt("Checking automatic sweeping", note_if_stopped)
        swept = attempt("Sweep", sweep.sweep)
        delivered_or_quiet = attempt("Digest", lambda: digest.digest(scheduled=True, sweep_failed=not swept))
        if delivered_or_quiet:
            note_state(daily={"at": now.isoformat()})
    return start_automatic() and swept and delivered_or_quiet


if __name__ == "__main__":
    try:
        fine = run()
    except Busy as e:
        logger.error("The daily run didn't start: %s", e)
        fine = False
    sys.exit(0 if fine else 1)
