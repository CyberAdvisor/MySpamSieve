"""
Automatic sweeping: a small program that stays open in the background and
runs sweep.py as soon as junk arrives. Started by daily.py and by the control
panel, whenever it's switched on and not already going. Only one ever runs.

For each account that's On it keeps one connection open to Spam or Junk, and
the mail server says when something arrives (IMAP's IDLE). These connections
can only look: sweep.py does the rest, as a program of its own.

A connection can die without either end noticing, as when the Mac sleeps. So
each is renewed every few minutes, and anything there that no sweep has
checked is swept then. If one drops, it's opened again, waiting longer each
time that fails. A refused IDLE switches that account to a 15-minute check.

config.json holds "sweep_automatically". Anything but true means off.
sweeper.json says how each connection is, for the control panel.

Version: 3.0.1

Change log:
  - v3.0.1 (2026-12-31): Record the start of this monitor session independently of account connections.
  - v3.0.0 (2026-12-30): Coalesce queued checks, report health and fall back to timed checks.
  - v2.2.0 (2026-12-29): New file.
"""
import json
import os
import subprocess
import sys
import threading
import time

import activity
import accounts
import common
import mailbox_io
import sweep
from common import Busy, UserFacingError, describe_failure, load_config, logger

ON = "sweep_automatically"
LOOK = 20              # seconds between looks at the settings
SETTLE = 5             # seconds after junk arrives, so that several together get one sweep
GAP = 30               # seconds from the start of one sweep to the next, at least
FALLBACK = 900
RENEW = 600            # seconds before a connection is renewed
RETRY, LONGEST = 60, 900  # seconds before a dropped connection is tried again: at first, and at most
REFUSED = 6 * 3600     # the same after a refused password, which trying again won't mend
REPORT_AFTER = 5       # failures in a row, about half an hour, before the digest is told
TOO_LONG = 3600        # seconds one sweep may take
LOCK_PATH = os.path.join(common.BASE_DIR, "sweeper.lock")
STATUS_PATH = os.path.join(common.BASE_DIR, "sweeper.json")
PROGRAM = os.path.abspath(__file__)


def setting(config: dict) -> tuple:
    """(whether it's on, what's wrong with the setting or None)"""
    on = config.get(ON, False)
    if isinstance(on, bool):
        return on, None
    return False, ("Automatic sweeping is off, because its setting couldn't be understood. Switch it on again in the control "
                   "panel's Settings.")


# ---- starting it

def running() -> bool:
    try:
        with common._locked(LOCK_PATH, 0, ""):
            return False
    except Busy:
        return True


def stopped(config: dict) -> bool:
    """Whether it should be going and isn't."""
    return setting(config)[0] and not running()


def start() -> None:
    """Start it in the background, if it's switched on and isn't going."""
    on, wrong = setting(load_config())
    if wrong:
        raise UserFacingError(wrong)
    if not on or running():
        return
    with common.settings_lock():
        common.preserve_previous()
    # Nothing is shared with whatever started it, so a Shortcut doesn't wait for it to finish.
    going = subprocess.Popen([sys.executable, "-B", PROGRAM], cwd=common.BASE_DIR, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    until = time.monotonic() + 10
    while time.monotonic() < until and going.poll() is None:
        if running():
            going.returncode = 0  # it carries on by itself
            return
        time.sleep(0.1)
    if not running():  # another may have started first
        raise UserFacingError("Automatic sweeping is switched on, but it couldn't be started. Restart the Mac, then open the control panel, "
                              "which tries again. Until then, the daily run and Sweep now still work.")


# ---- how each connection is

_status_lock = threading.Lock()


def details() -> dict:
    """Monitor start time and last connection details by provider."""
    try:
        with open(STATUS_PATH, encoding="utf-8") as f:
            saved = json.load(f)
        return saved if isinstance(saved, dict) else {}
    except (OSError, ValueError):
        return {}


def status():
    return {k: row.get("problem") for k, row in details().items() if isinstance(row, dict)}


def monitoring(config, found, *, saved=None, alive=None):
    if saved is None:
        saved = details()
    now = time.time()
    enabled = setting(config)[0]
    if alive is None:
        alive = enabled and running()
    rows = []
    for account in found:
        data = saved.get(account.kind)
        if not isinstance(data, dict) or data.get("address") != account.address:
            data = {}
        mode = data.get("mode", "Connecting")
        if not enabled or not account.enabled:
            mode = "Off"
        elif not alive:
            mode = "Stopped"
        last, due = data.get("last"), data.get("due")
        if not isinstance(last, (float, int)):
            last = None
        if not isinstance(due, (float, int)):
            due = None
        overdue = bool(mode not in ("Off", "Stopped") and due and now > due + 60)
        rows.append({"folder": account.folder, "mode": mode, "ready": mode != "Connecting",
                     "last": last, "due": due, "overdue": overdue,
                     "problem": data.get("problem") if mode not in ("Off", "Stopped") else None})
    return rows


def summary(config, found):
    lines = []
    for row in monitoring(config, found):
        stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(row["last"])) if row["last"] else "not yet"
        lines.append(f'{row["folder"]}: {row["mode"]}' + (" (overdue)" if row["overdue"] else "") +
                     f' · last successful check {stamp}' + (f' · {row["problem"]}' if row["problem"] else ""))
    return "\nMonitoring status\n" + "\n".join(lines) + "\n" if lines else ""


class Pending(threading.Event):
    """Coalesce arrivals without losing one while a sweep is busy."""
    def __init__(self):
        super().__init__()
        self.lock, self.requests = threading.Lock(), {}

    def queue(self, box, uids):
        with self.lock:
            self.requests[box.account.kind] = {"address": box.account.address, "folder": box.spam, "validity": box.validity, "uids": uids}
            self.set()

    def take(self):
        with self.lock:
            requests, self.requests = self.requests, {}
            self.clear()
            return requests


def _save_status(change) -> None:
    with _status_lock:
        now = details()
        change(now)
        try:
            common._write_json(now, STATUS_PATH)
        except OSError as e:
            logger.warning("Could not save how automatic sweeping is going: %s", e)


# ---- the program itself

class Watch(threading.Thread):
    """One account's connection. Sets `arrived` when there's something to sweep."""

    def __init__(self, account: accounts.Account, arrived: threading.Event):
        super().__init__(daemon=True)
        self.fallback = False
        self.account, self.arrived, self.halted, self.failures, self.told = account, arrived, threading.Event(), 0, False

    def run(self) -> None:
        while not self.halted.is_set():
            try:
                with mailbox_io.opened(self.account, waiting=True) as box:
                    self._watch(box)
            except mailbox_io.IdleRejected:
                if self.halted.is_set():
                    return
                if not self.fallback:
                    logger.warning("%s declined real-time monitoring. Checking every 15 minutes.", self.account.folder)
                self.fallback = True
                self._report("15-minute fallback", "Real-time monitoring unavailable.", FALLBACK, True)
                self._pause(FALLBACK)
            except Exception as e:
                self._failed(e)

    def _watch(self, box) -> None:
        while not self.halted.is_set():
            box.imap.response("EXISTS")
            uids = box.uids()
            if self._unchecked(box, uids):
                if isinstance(self.arrived, Pending):
                    self.arrived.queue(box, uids)
                else:
                    self.arrived.set()
            # Re-list after every exit, including arrivals during DONE.
            box.wait_for_mail(len(uids), RENEW, self.halted.is_set, self._ready)
            if not self.halted.is_set():
                self.failures, self.told = 0, False

    def _ready(self):
        self.fallback = False
        self._report("Real-time", None, RENEW, True)

    def _report(self, mode, problem, interval, success=False):
        def update(saved):
            if self.halted.is_set():
                return
            previous = saved.get(self.account.kind) or {}
            now = time.time()
            if not isinstance(previous, dict) or previous.get("address") != self.account.address:
                previous = {}
            if mode != "Real-time" and previous.get("mode") in (None, "Real-time"):
                activity.record("interruptions")
            saved[self.account.kind] = {"address": self.account.address, "mode": mode, "problem": problem,
                                        "last": now if success else previous.get("last"),
                                        "due": now + interval if success else previous.get("due", now + interval)}
        _save_status(update)

    @staticmethod
    def _unchecked(box, uids: list) -> bool:
        seen = sweep.load_seen(sweep.checked_with(load_config()))
        return bool(set(uids) - sweep.already_checked(seen, box))

    def _failed(self, error: Exception) -> None:
        self.failures += 1
        refused = isinstance(error, mailbox_io.SignInRefused)
        why = describe_failure(error)
        if self.halted.is_set():
            return
        self._report("Authentication failed" if refused else "Reconnecting", why, RETRY)
        if not self.told and (refused or self.failures >= REPORT_AFTER):  # a short break is normal, so it isn't reported
            self.told = True
            logger.warning("New mail in %s isn't being noticed at the moment, so only other sweeps clean it. %s", self.account.folder, why)
        if refused:
            self._pause(REFUSED, self._password())
        else:
            self._pause(min(RETRY * 2 ** min(self.failures - 1, 10), LONGEST))

    def _password(self):
        try:
            return accounts.password(self.account)
        except Exception:
            return None

    def _pause(self, seconds: float, refused=None) -> None:
        """By the clock, which goes on while the Mac sleeps. Ends early once there's a new password."""
        until, ends = time.time() + seconds, time.monotonic() + seconds
        while True:
            remaining = min(until - time.time(), ends - time.monotonic())
            if remaining <= 0 or self.halted.wait(min(LOOK, remaining)):
                return
            if refused is not None and self._password() not in (None, refused):
                return


def _sweep(requests, epoch) -> None:
    """A program of its own, so nothing builds up in this one. What it can't
    do, it reports itself."""
    try:
        with open(common.RUN_LOG_PATH, "a", encoding="utf-8") as log:
            subprocess.run([sys.executable, "-B", os.path.join(common.BASE_DIR, "sweep.py"), "--new"], cwd=common.BASE_DIR,
                           input=json.dumps({"pending": requests, "epoch": epoch}).encode(),
                           stdout=log, stderr=log, timeout=TOO_LONG)
    except subprocess.TimeoutExpired:
        logger.error("An automatic sweep was stopped because it took over an hour. The next one tries again.")
    except OSError as e:
        logger.error("An automatic sweep couldn't be started (%s). The next one tries again. If this carries on, restart the Mac.", e.strerror)


def _updated() -> bool:
    try:
        return common.load_project_version() != common.PROJECT_VERSION
    except (OSError, RuntimeError):
        return False  # being replaced just now


def _match(watches: dict, config: dict, arrived: threading.Event) -> None:
    """One watch for each account that's On, as it's set now."""
    wanted = {a for a in accounts.load_accounts(config)[0] if a.enabled}
    for account in set(watches) - wanted:
        watches.pop(account).halted.set()
        _save_status(lambda now: now.pop(account.kind, None))
    for account in wanted:
        if account not in watches or not watches[account].is_alive():
            watches[account] = Watch(account, arrived)
            watches[account].start()


def work() -> bool:
    """Sweep as junk arrives, until switched off. Returns True if it should
    start again, as there's a new version."""
    arrived, watches, said, began = Pending(), {}, None, 0.0
    active_epoch = None
    # Only the process holding the monitor lock starts a session. Reconnecting
    # a mailbox or reopening Home must not reset it.
    def begin(saved):
        saved.clear()
        saved["started"] = time.time()

    _save_status(begin)
    try:
        while os.path.exists(PROGRAM):  # until the program is deleted
            if _updated():
                return True
            try:
                config = load_config()
                if not setting(config)[0]:
                    return False
                if watches and active_epoch != config.get(ON + "_epoch"):
                    for watch in watches.values():
                        watch.halted.set()
                    watches.clear()
                    arrived = Pending()
                active_epoch = config.get(ON + "_epoch")
                _match(watches, config, arrived)
                said = None
            except (UserFacingError, OSError) as e:  # settings that can't be read: nothing is swept until they can
                if str(e) != said:
                    said = str(e)
                    logger.error("Automatic sweeping is waiting: %s", describe_failure(e))
                time.sleep(LOOK)
                continue
            if arrived.wait(LOOK):
                time.sleep(max(SETTLE, began + GAP - time.monotonic()))
                requests = arrived.take()
                epoch = config.get(ON + "_epoch")
                try:
                    current = load_config()
                except (OSError, UserFacingError):
                    for watch in watches.values():
                        watch.halted.set()
                    watches.clear()
                    continue
                if setting(current)[0] and current.get(ON + "_epoch") == epoch:
                    began = time.monotonic()
                    _sweep(requests, epoch)
        return False
    finally:
        for watch in watches.values():
            watch.halted.set()


def main() -> None:
    os.umask(0o077)
    try:
        with common._locked(LOCK_PATH, 5, ""):
            again = work()
    except Busy:
        return
    if again:
        os.execv(sys.executable, [sys.executable, "-B", PROGRAM])


if __name__ == "__main__":
    import sweeper  # the one copy, so that the tests can set its times
    sweeper.main()
