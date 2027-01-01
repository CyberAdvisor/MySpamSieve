"""Automatic sweeping, on pretend mail."""
# Change log: v3.0.2 (2027-01-01) Keep repeated historical warnings out of digest emails.
# Change log: v3.0.1 (2026-12-31) Check session uptime, reconnects and monitor restarts.
# Change log: v3.0.0 (2026-12-31) Check ambiguous sender protection during automatic sweeps.
import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from unittest import mock

from tests import pretend
from tests.pretend import PASSWORDS, PLACE, SOURCE, message, rule
import common
import daily
import digest
import domain_check
import mailbox_io
import panel
import sweep
import sweeper
from accounts import Account

PRIZE = rule("Prize", "subject", "prize", list_in_digest=False)
GONE = "X <a@gone-away.example>"
GMAIL = Account("gmail", "me@gmail.example")


def soon(case, ready, seconds=20):
    end = time.time() + seconds
    while not ready():
        case.assertLess(time.time(), end, "Waited too long. " + case.problems())
        time.sleep(0.02)


class Waiting(pretend.Case):
    """The connection that waits."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(mailbox_io, "WAIT_STEP", 0.05)
        patch.start()
        self.addCleanup(patch.stop)
        self.gmail = self.server("gmail", [message(subject="One"), message(subject="Two")])

    def during(self, change):
        def later():
            soon(self, lambda: self.gmail.waiting)
            change()
        threading.Thread(target=later, daemon=True).start()

    def test_says_when_mail_arrives(self):
        box = self.gmail.folders[self.gmail.spam]
        with mailbox_io.opened(GMAIL, waiting=True) as one:
            self.assertFalse(one.wait_for_mail(2, 0.3, lambda: False))
            self.during(box.pop)
            self.assertFalse(one.wait_for_mail(2, 0.5, lambda: False))  # one leaving isn't news
            self.assertEqual(len(one.uids()), 1)  # it can carry on with the same connection
            self.during(lambda: self.gmail.add(self.gmail.spam, message(subject="Three")))
            began = time.time()
            self.assertTrue(one.wait_for_mail(1, 20, lambda: False))
            self.assertLess(time.time() - began, 5)
            began = time.time()
            self.assertFalse(one.wait_for_mail(2, 20, lambda: True))
            self.assertLess(time.time() - began, 5)

    def test_a_dropped_connection_is_noticed(self):
        with self.assertRaisesRegex(common.UserFacingError, "connection dropped"):
            with mailbox_io.opened(GMAIL, waiting=True) as one:
                self.during(lambda: setattr(self.gmail, "hang_up", 1))
                one.wait_for_mail(2, 20, lambda: False)

    def test_refused_or_not_offered(self):
        self.gmail.fault = ("^IDLE", "no")
        with self.assertRaisesRegex(common.UserFacingError, "wouldn't wait"):
            with mailbox_io.opened(GMAIL, waiting=True) as one:
                one.wait_for_mail(2, 20, lambda: False)
        self.gmail.able = b" UIDPLUS"
        with self.assertRaisesRegex(common.UserFacingError, "isn't offering to say"):
            with mailbox_io.opened(GMAIL, waiting=True) as one:
                one.wait_for_mail(2, 20, lambda: False)

    def test_it_can_do_nothing_else(self):
        uid = str(self.gmail.folders[self.gmail.spam][0].uid)
        with mailbox_io.opened(GMAIL, waiting=True) as one:
            for command in (("FETCH", uid, mailbox_io.WHOLE), ("STORE", uid, "+FLAGS", mailbox_io.DELETED), ("STORE", uid, "+X-GM-LABELS", "(\\Trash)"), ("EXPUNGE", uid)):
                with self.assertRaises(mailbox_io.NotAllowed):
                    one.imap.uid(*command)
            with self.assertRaises(mailbox_io.NotAllowed):
                one.imap.select('"INBOX"')
        for may_delete in (True, False):
            with mailbox_io.opened(GMAIL, may_delete=may_delete) as other:
                with self.assertRaises(mailbox_io.NotAllowed):
                    other.imap._command("IDLE")


class Setting(pretend.Case):
    def test_uptime_requires_a_running_monitor_and_valid_start(self):
        for on, running, started, expected in [
                (False, True, 100, None), (True, False, 100, None),
                (True, True, None, None), (True, True, True, None),
                (True, True, "invalid", None), (True, True, 300, None),
                (True, True, 100.5, 100.5)]:
            with mock.patch.object(sweeper, "running", return_value=running), \
                    mock.patch.object(sweeper, "details", return_value={"started": started}), \
                    mock.patch.object(time, "time", return_value=200):
                info = panel._auto({"sweep_automatically": on}, {}, [])
                self.assertEqual(info["started"], expected)
                self.assertEqual(info["stopped"], on and not running)

    def test_only_true_is_on(self):
        self.assertEqual([sweeper.setting(c) for c in ({}, {"sweep_automatically": False}, {"sweep_automatically": True})], [(False, None), (False, None), (True, None)])
        for bad in ("true", 1, None, 30):
            on, wrong = sweeper.setting({"sweep_automatically": bad})
            self.assertIs(on, False)
            self.assertIn("Switch it on again", wrong)


class NewOnly(pretend.Case):
    def setUp(self):
        super().setUp()
        self.spam = [message(subject="Left alone"), message("a@b@c..d", "Odd"), message(subject="prize 1")]
        self.gmail, self.icloud = self.server("gmail", self.spam), self.server("icloud", self.spam)
        self.config([PRIZE])

    def fetched(self, new_only=True):
        domain_check._domain_status_cache.clear()  # each real sweep is a program of its own
        before = {k: len(s.log) for k, s in self.servers.items()}
        self.fine = sweep.run(new_only)
        return [sum(c.startswith("UID FETCH") for c in s.log[before[k]:]) for k, s in self.servers.items()]

    def test_checks_each_message_once(self):
        self.fetched()
        self.assertEqual(self.gmail.subjects(self.gmail.spam), ["Left alone", "Odd"])
        logged = self.problems()
        self.assertEqual(self.fetched(), [0, 0])
        self.assertEqual(self.problems(), logged)
        self.gmail.add(self.gmail.spam, message(subject="prize 2"))
        self.gmail.add(self.gmail.spam, message(GONE, "Nowhere"))
        self.assertEqual(self.fetched(), [4, 0])
        self.assertEqual(self.gmail.subjects(self.gmail.spam), ["Left alone", "Odd"])
        self.assertEqual(self.fetched(False), [2, 2])  # any other sweep checks everything
        self.assertEqual(self.fetched(), [0, 0])
        with open(common.SEEN_PATH) as f:
            self.assertNotIn("Left", f.read())

    def test_checks_again_when_something_changes(self):
        self.fetched()
        self.fetched()
        self.assertEqual(self.fetched(), [0, 0])  # noting what a rule caught isn't a change
        # Recheck both. Only the message with an unambiguous sender may move.
        self.config([PRIZE, rule("Odd", "subject", "odd"), rule("Left", "subject", "left")])
        self.assertEqual(self.fetched()[0], 3)
        self.assertEqual(self.gmail.subjects(self.gmail.spam), ["Odd"])
        self.gmail.validity = 8  # the numbers may now mean other messages
        self.assertEqual(self.fetched(), [1, 0])
        for text in ("{oops", "[]", '{"checked_with": 1}'):
            open(common.SEEN_PATH, "w").write(text)
            self.assertEqual(self.fetched(), [1, 1])

    def test_what_couldnt_be_moved_is_tried_again(self):
        self.gmail.fault = ("X-GM-LABELS", "no")
        self.fetched()
        self.assertFalse(self.fine)
        self.assertIn("prize 1", self.gmail.subjects(self.gmail.spam))
        self.assertEqual(self.fetched(), [2, 0])
        self.assertNotIn("prize 1", self.gmail.subjects(self.gmail.spam))

    def test_a_dropped_connection_loses_nothing(self):
        self.gmail.fault = (f"UID FETCH {self.gmail.folders[self.gmail.spam][1].uid} ", "before")
        self.fetched()
        self.assertFalse(self.fine)
        self.assertEqual(self.fetched(), [3, 0])  # not the one checked before it dropped
        self.assertEqual(self.gmail.subjects(self.gmail.spam), ["Left alone", "Odd"])


class Repeats(pretend.Case):
    def test_shown_once_with_a_count(self):
        line = "2026-12-29 {}:05,123 ERROR version=2.1.0 {}"
        lines = [line.format("08:00", "Offline"), line.format("08:01", "Other"), "Traceback", line.format("08:30", "Offline"), line.format("09:00", "Offline")]
        self.assertEqual(common.without_repeats(lines), [lines[1], "Traceback", lines[4] + " (3 times since 2026-12-29 08:00)"])

    def test_history_stays_in_diagnostics_only(self):
        self.server("gmail")
        self.config([PRIZE])
        for _ in range(5):
            common.logger.error("Offline")
        daily.run()
        text = self.post.sent[0][1].get_content()
        self.assertNotIn("Attention required", text)
        self.assertNotIn("Offline", text)
        self.assertEqual(self.problems().count("Offline"), 5)


class Real(pretend.Case):
    """The program itself, in the background, on the pretend servers, with short waits."""

    def setUp(self):
        super().setUp()
        self.gmail, self.icloud = (self.server(k, [message(subject="prize 1"), message(subject="Left alone")]) for k in ("gmail", "icloud"))
        self.keychain(PASSWORDS)
        env = mock.patch.dict(os.environ, SIEVE_PLACE=PLACE, PYTHONPATH=os.path.join(SOURCE, "tests", "stand_ins"),
                              SIEVE_PORTS=json.dumps({k: s.server_address[1] for k, s in self.servers.items()}))
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.off)

    def keychain(self, saved):
        with open(os.path.join(PLACE, "pretend-keychain.json"), "w") as f:
            json.dump(saved, f)

    def on(self):
        self.config([PRIZE], sweep_automatically=True)
        sweeper.start()
        self.settled()

    def off(self):
        with common.changing_config() as config:  # as the panel does, or a sweep saving its counts could undo it
            config["sweep_automatically"] = False
        soon(self, lambda: not sweeper.running())

    def settled(self, *servers):
        """Swept, and waiting again."""
        soon(self, lambda: all(s.waiting and s.subjects(s.spam) == ["Left alone"] for s in servers or self.servers.values()))
        with common.one_run_at_a_time(10):  # the sweep has saved everything
            pass

    def test_uptime_follows_the_monitor_process(self):
        self.on()
        def home():
            return panel._auto(common.load_config(), {}, [GMAIL])
        first = home()["started"]
        self.assertIsNotNone(first)
        sweeper.start()  # reopening the panel while the monitor is running
        self.assertEqual(home()["started"], first)
        self.off()
        self.assertIsNone(home()["started"])
        self.on()
        self.assertGreater(home()["started"], first)

    def test_sweeps_when_junk_arrives(self):
        self.on()  # what was there before it started is swept too
        for server in self.servers.values():
            server.add(server.spam, message(subject="prize 2"))
            self.settled()
            server.add("INBOX", message(subject="prize in the Inbox"))
        time.sleep(1)
        self.assertEqual([len(s.folders["INBOX"]) for s in self.servers.values()], [2, 2])
        self.assertEqual(self.gmail.subjects(self.gmail.trash), ["prize 1", "prize 2"])
        self.assertIn("auto", common.load_state())
        self.assertIn("message(s) deleted", open(common.RUN_LOG_PATH).read())
        logins = self.gmail.log.count("LOGIN")
        time.sleep(1.5)
        self.assertEqual(self.gmail.log.count("LOGIN"), logins)  # it's quiet when nothing arrives
        self.assertEqual(self.problems(), "")

    def test_only_one_and_off_stops_it(self):
        self.config([PRIZE])
        self.assertTrue(daily.run())
        self.assertFalse(sweeper.running())  # updating alone doesn't switch it on
        self.on()
        sweeper.start()
        time.sleep(0.5)
        self.assertEqual([s.waiting for s in self.servers.values()], [1, 1])
        self.off()
        soon(self, lambda: not self.gmail.waiting)
        self.gmail.add(self.gmail.spam, message(subject="prize 2"))
        time.sleep(1)
        self.assertIn("prize 2", self.gmail.subjects(self.gmail.spam))
        self.assertTrue(daily.run())
        self.assertFalse(sweeper.running())

    def test_rejected_idle_falls_back_then_resumes(self):
        self.gmail.fault = ("^IDLE", "no")
        self.gmail.always = True
        self.config([PRIZE], sweep_automatically=True)
        sweeper.start()
        soon(self, lambda: sweeper.details().get("gmail", {}).get("mode") == "15-minute fallback")
        self.settled(self.icloud)
        started = sweeper.details()["started"]
        self.gmail.add(self.gmail.spam, message(subject="prize 2"))
        soon(self, lambda: self.gmail.subjects(self.gmail.spam) == ["Left alone"])
        self.assertTrue(self.icloud.waiting)
        self.assertTrue(digest.run(wait=5))
        self.assertIn("15-minute fallback", self.post.sent[-1][1].get_content())
        self.gmail.fault = None
        self.settled()
        soon(self, lambda: sweeper.details()["gmail"]["mode"] == "Real-time")

        self.assertEqual(sweeper.details()["started"], started)

    def test_after_the_connection_drops(self):
        self.on()
        for server in self.servers.values():
            server.hang_up += 1
        soon(self, lambda: not self.gmail.waiting or self.gmail.log.count("IDLE") > 1)
        self.gmail.add(self.gmail.spam, message(subject="prize 2"))  # nobody may be listening
        self.settled()
        soon(self, lambda: sweeper.status() == {"gmail": None, "icloud": None})
        self.assertEqual(self.problems(), "")  # a short break isn't a problem

    def test_a_refused_password(self):
        self.keychain({**PASSWORDS, "me@gmail.example": "wrong"})
        self.config([PRIZE], sweep_automatically=True)
        sweeper.start()
        self.settled(self.icloud)
        soon(self, lambda: "refused the app password" in (sweeper.status().get("gmail") or ""))
        soon(self, lambda: "isn't being noticed" in self.problems())
        time.sleep(1)
        self.assertLessEqual(self.gmail.log.count("LOGIN"), 4)  # it doesn't keep trying it
        self.keychain(PASSWORDS)
        self.settled()

    def test_settings_changed_while_its_going(self):
        self.on()
        config = self.config([PRIZE], sweep_automatically=True)
        config["accounts"]["icloud"]["enabled"] = False
        json.dump(config, open(common.CONFIG_PATH, "w"))
        soon(self, lambda: not self.icloud.waiting)
        self.icloud.add("Junk", message(subject="prize 2"))
        time.sleep(1)
        self.assertIn("prize 2", self.icloud.subjects("Junk"))
        open(common.CONFIG_PATH, "w").write("{oops")
        self.gmail.add(self.gmail.spam, message(subject="prize 3"))
        soon(self, lambda: "Automatic sweeping is waiting" in self.problems())
        self.assertIn("prize 3", self.gmail.subjects(self.gmail.spam))
        self.config([PRIZE], sweep_automatically=True)
        self.settled()
        self.assertTrue(sweeper.running())

    def test_an_update_restarts_it(self):
        self.on()
        try:
            open(common.VERSION_PATH, "w").write("9.9.9\n")
            soon(self, lambda: "v9.9.9" in open(common.RUN_LOG_PATH).read())  # a new version checks everything again
            soon(self, sweeper.running)
            self.settled()
        finally:
            self.off()
            open(common.VERSION_PATH, "w").write(common.PROJECT_VERSION + "\n")

    def test_a_restarted_mac(self):
        self.config([PRIZE], sweep_automatically=True)
        common.note_state(auto={"at": (datetime.now(timezone.utc) - timedelta(hours=9)).isoformat()})
        self.assertTrue(daily.run())
        self.assertTrue(sweeper.running())
        self.assertIn("Automatic sweeping had stopped", self.problems())
        daily.run()
        self.assertNotIn("had stopped", self.post.sent[-1][1].get_content())


class Missed(pretend.Case):
    def test_what_the_signal_missed_is_found_when_it_renews(self):
        gmail = self.server("gmail", [message(subject="Left alone")])
        self.config([PRIZE])
        gmail.mute = True  # as when a connection has died without anyone noticing
        sweep.run(True)
        with mock.patch.multiple(sweeper, RENEW=0.4), mock.patch.object(mailbox_io, "WAIT_STEP", 0.05):
            watch = sweeper.Watch(GMAIL, threading.Event())
            watch.start()
            self.addCleanup(lambda: (watch.halted.set(), watch.join(5)))
            time.sleep(1)
            self.assertFalse(watch.arrived.is_set())  # nothing it hasn't checked
            gmail.add(gmail.spam, message(subject="prize"))
            self.assertTrue(watch.arrived.wait(5))
            watch.halted.set()
            watch.join(5)

    def test_it_waits_longer_each_time(self):
        watch, waits = sweeper.Watch(GMAIL, threading.Event()), []
        with mock.patch.object(watch, "_pause", lambda seconds, refused=None: waits.append(seconds)):
            for _ in range(7):
                watch._failed(common.UserFacingError("Offline."))
                if len(waits) == 4:
                    self.assertEqual(self.problems(), "")
            self.assertEqual(waits, [60, 120, 240, 480, 900, 900, 900])
        self.assertEqual(self.problems().count("isn't being noticed"), 1)
        self.assertIn("Offline.", self.problems())
