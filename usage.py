"""Weekly installation estimate. No credentials, mail data or client identifier.

Change log:
  - v3.0.0 (2026-12-30): Schedule one optional GoatCounter check-in per week.
"""
import http.client
import os
import re
import subprocess
import sys
import time

import common

# Public site only. Never read a destination from mail, settings or command-line inputs.
HOST = "myspamsieve.goatcounter.com"
DAY = 86400
WEEK = 7 * DAY


def enabled(config):
    return config.get("usage_reporting", True) is True


def valid_version():
    return bool(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", common.PROJECT_VERSION))


def _schedule(config, previous, now):
    """Allow a day to opt out and never shorten an existing weekly cooldown."""
    since = config.get("usage_enabled_at", 0)
    if type(since) is not int or since < 0:
        return None, False
    if not isinstance(previous, dict):
        previous = {}
    due = previous.get("next")
    if type(due) is not int or due <= 0 or due > now + WEEK:
        due = now + DAY
    if previous.get("version") != common.PROJECT_VERSION or previous.get("since") != since:
        due = max(due, now + DAY)
    send = now >= due
    return {"version": common.PROJECT_VERSION, "since": since,
            "next": now + WEEK if send else due}, send


def after_sweep():
    """Only called after successful work. The caller owns the existing run lock."""
    try:
        if not valid_version():
            return
        config = common.load_config()
        if not enabled(config):
            return
        now = int(time.time())
        previous = common.load_state().get("usage")
        record, send = _schedule(config, previous, now)
        if not record or record == previous:
            return
        # Reserve before dispatch. If persistence fails, send nothing.
        with common.edit_state() as state:
            if state.get("usage") != previous:
                return
            state["usage"] = record
        if send:
            subprocess.Popen([sys.executable, "-B", os.path.abspath(__file__), str(now)],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
    except Exception:
        # An optional count must never fail a sweep or generate a digest warning.
        return


def _send(reserved):
    """Recheck the preference in the short-lived helper before network access."""
    config = common.load_config()
    record = common.load_state().get("usage")
    version = common.PROJECT_VERSION
    if (not valid_version() or not enabled(config) or not 0 <= int(time.time()) - reserved < 60
            or record != {"version": version, "since": config.get("usage_enabled_at", 0),
                          "next": reserved + WEEK}):
        return
    # A fixed HTTPS request, without cookies, referrer, redirects or response processing.
    connection = http.client.HTTPSConnection(HOST, timeout=5)
    try:
        connection.connect()
        # A preference change during DNS or TLS negotiation cancels the count.
        latest = common.load_config()
        if not enabled(latest) or latest.get("usage_enabled_at", 0) != record["since"]:
            return
        connection.request("GET", "/count?p=/active/myspamsieve/" + version,
                           headers={"User-Agent": "MySpamSieve/" + version + " (Mac)"})
        connection.getresponse().close()
    finally:
        connection.close()


if __name__ == "__main__":
    try:
        _send(int(sys.argv[1]))
    except Exception:
        pass  # No retry until the next week, even on a network failure.
