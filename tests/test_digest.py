# v3.1.1 (2027-01-02) Verify digest layout and monitor uptime.
# Change log: v3.0.2 (2027-01-01) Check current warnings and retained diagnostic history.
import json
import smtplib
from unittest import mock
from datetime import datetime, timedelta, timezone

from tests import pretend
from tests.pretend import message, rule
import common
import daily
import digest
import sweep

PRIZE = rule("Prize", "subject", "prize", list_in_digest=False)
GONE = "X <a@gone-away.example>"


class Digest(pretend.Case):
    def setUp(self):
        super().setUp()
        spam = [message(subject="prize 1"), message(subject="prize 2"), message(GONE, "Nowhere"), message(subject="Still\there ‮")]
        self.gmail, self.icloud = self.server("gmail", spam), self.server("icloud", spam[1:])
        self.settings = self.config([PRIZE], spam_domain_perm_delete=True)

    def text(self, which=-1):
        return self.post.sent[which][1].get_content()

    def test_monitor_header_and_totals(self):
        settings = self.config([PRIZE], spam_domain_perm_delete=True, sweep_automatically=True)
        for server in (self.gmail, self.icloud):
            server.folders[server.spam].pop()
        self.assertTrue(sweep.run())
        now = datetime(2027, 1, 2, 4, 5, tzinfo=common.MOUNTAIN_TZ)
        saved = {"started": datetime(2027, 1, 1, 8, tzinfo=common.MOUNTAIN_TZ).timestamp()}
        for kind, delay in (("gmail", 8), ("icloud", 4)):
            saved[kind] = {"mode": "Real-time", "address": settings["accounts"][kind]["address"],
                           "last": now.timestamp() - delay * 60}
        with mock.patch.object(digest.sweeper, "details", return_value=saved), \
                mock.patch.object(digest.sweeper, "running", return_value=True), \
                mock.patch.object(digest, "datetime", wraps=datetime) as clock, \
                mock.patch.object(digest, "local_timestamp", return_value="2027-01-02 04:05 MST"):
            clock.now.return_value = now
            self.assertTrue(digest.run())
        self.assertEqual(self.text(), (
            f"My Spam Sieve v{digest.PROJECT_VERSION} -- Digest (2027-01-02 04:05 MST)\n\n"
            "Gmail Spam: Real-time · last successful check 2027-01-02 03:57\n"
            "iCloud Junk: Real-time · last successful check 2027-01-02 04:01\n"
            "Uptime: Up since 2027-01-01 8am (20 hours)\n"
            "No issues requiring attention.\n\n"
            "DNS Deleted: 2\n" + "-" * 50 + "\n"
            "2 spam emails from nonexistent sender domains (Spam Domain check)\n\n"
            "Rule Trashed, count only: 3\n" + "-" * 50 + "\nPrize: 3\n"))

    def test_monitor_uptime(self):
        start = datetime(2027, 1, 1, 12, 5, tzinfo=common.MOUNTAIN_TZ).timestamp()
        self.assertEqual(digest.monitor_uptime(False, False, start, start), "Off")
        self.assertEqual(digest.monitor_uptime(True, False, start, start), "Stopped")
        for bad in (None, True, "bad", 0, start + 1):
            self.assertEqual(digest.monitor_uptime(True, True, bad, start), "Unavailable")
        for seconds, label in [(0, "less than a minute"), (60, "1 minute"), (3600, "1 hour")]:
            self.assertEqual(digest.monitor_uptime(True, True, start, start + seconds),
                             f"Up since 2027-01-01 12:05pm ({label})")

    def test_counts_by_rule_and_lists_whats_left(self):
        self.assertTrue(daily.run())
        text = self.text()
        self.assertIn("Rule Trashed, count only: 3\n" + "-" * 50 + "\nPrize: 3\n", text)
        self.assertIn("DNS Deleted: 2\n" + "-" * 50 + "\n2 spam emails from nonexistent sender domains (Spam Domain check)\n", text)
        self.assertNotIn("DNS Trashed", text)
        self.assertNotIn("Nowhere", text)
        self.assertIn("New messages requiring review: 2\n" + "-" * 50 + "\nFrom: Someone <a@shop.example> | Subject: Still here\n"
                      "From: Someone <a@shop.example> | Subject: Still here | iCloud\n", text)
        self.assertNotIn("Attention required", text)
        self.assertNotIn("prize 1", text)
        self.assertEqual(self.post.sent[0][0], "gmail")

    def test_only_current_message_warnings_survive(self):
        self.gmail.add(self.gmail.spam, message("a@shop.example, b@shop.example", "Unclear"))
        self.assertTrue(daily.run())
        self.assertIn("Check unclear sender", self.text())
        self.assertTrue(digest.run())
        self.assertIn("Check unclear sender", self.text())
        self.gmail.folders[self.gmail.spam].clear()
        self.assertTrue(digest.run())
        self.assertNotIn("Attention required", self.text())
        self.assertIn("No issues requiring attention.", self.text())
        self.assertIn("no unambiguous sender", self.problems())

    def test_a_rule_can_list_its_messages(self):
        sweep.run()
        old = {k: v for k, v in self.saved_config()["rules"][0].items() if k != "list_in_digest"}  # as 1.x saved it
        for item, summary, shown in (({**old, "list_in_digest": True}, True, True), (old, False, True), ({**old, "perm_delete": True}, False, True),
                                     ({**old, "perm_delete": True}, True, False), ({**old, "list_in_digest": "yes"}, False, False)):
            body = digest.build_digest_body(self.records(), [], [], digest.rules_listed({"rules": [item, 7], "rule_deleted_summary_only": summary}))
            self.assertEqual("Rule Trashed: 3\n" + "-" * 50 + "\nrule=Prize | From: Someone <a@shop.example> | Subject: prize 1\n" in body, shown, (item, summary))
            self.assertEqual("count only: 3\n" + "-" * 50 + "\nPrize: 3\n" in body, not shown)
            self.assertIn("DNS Trashed: 0" if not self.records() else "DNS Deleted: 2", body)
            self.assertNotIn("Nowhere", body)

    def test_only_whats_new(self):
        sweep.run()
        self.assertTrue(digest.run())
        self.gmail.add(self.gmail.spam, message(subject="prize 3"))
        sweep.run()
        digest.run()
        self.assertIn("count only: 1\n", self.text())
        digest.run()
        self.assertNotIn("count only:", self.text())
        self.assertIn("Previously reported: 2", self.text())
        self.assertNotIn("DNS Deleted:", self.text())

    def test_failed_send_loses_nothing(self):
        sweep.run()
        common.logger.warning("A problem to report")
        for fail in (smtplib.SMTPServerDisconnected("gone"), smtplib.SMTPRecipientsRefused({}), smtplib.SMTPDataError(550, b"no")):
            self.post.fail = fail
            self.assertFalse(common.attempt("Digest", digest.run))
        self.assertEqual((len(self.records()), self.post.sent), (5, []))
        self.post.fail = None
        digest.run()
        self.assertIn("count only: 3\n", self.text())
        self.assertNotIn("A problem to report", self.text())
        self.assertIn("A problem to report", self.problems())
        self.assertIn("The digest wasn't sent, because Gmail refused the address", self.problems())

    def test_goes_from_icloud_if_gmail_refuses(self):
        self.post.refuse["gmail"] = smtplib.SMTPAuthenticationError(535, b"no")
        self.assertTrue(digest.run())
        self.assertEqual(self.post.sent[0][0], "icloud")
        self.assertIn("sent from iCloud instead", self.problems())

    def test_sent_even_if_the_sweep_fails(self):
        self.gmail.password = "x"
        self.assertFalse(daily.run())
        self.assertIn("Gmail refused the app password", self.text())
        self.assertIn("(Gmail Spam not known)", self.text())
        self.assertIn("count only: 1\n" + "-" * 50 + "\nPrize: 1\n", self.text())

    def test_records_added_meanwhile_are_kept(self):
        sweep.run()
        real = self.post.connect

        def connect(kind):
            common.append_log({"matched_rule": "Late", "deletion_type": "trash"})
            common.logger.warning("Late problem")
            return real(kind)
        digest.connect = connect
        digest.run()
        self.assertEqual([r["matched_rule"] for r in self.records()], ["Late"])
        self.assertIn("Late problem", self.problems())

    def test_records_from_1x(self):
        common.append_log({"from": "a", "subject": "b", "matched_rule": "Old rule", "deletion_type": "permanent", "version": "1.1.6"})
        common.append_log({"from": "a", "subject": "b", "matched_rule": "Spam Domain", "deletion_type": "permanent", "version": "1.1.6"})
        open(common.LOG_JSONL_PATH, "a").write('{"half\n')
        digest.run()
        self.assertIn("Rule Deleted: 1\n" + "-" * 50 + "\nOld rule: 1", self.text())
        self.assertIn("DNS Deleted: 1\n" + "-" * 50 + "\n1 spam email from", self.text())
        self.assertIn("line 3 could not be read", self.problems())

    def test_says_if_daily_runs_were_missed(self):
        for hours, said in ((None, False), (25, False), (72, True)):
            if hours:
                common.note_state(daily={"at": (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()})
            daily.run()
            self.assertNotIn("No daily run since", self.text())
            self.assertEqual("No daily run since" in self.problems(), said, hours)
        daily.run()
        self.assertNotIn("No daily run since", self.text())

    def test_nowhere_to_send_it(self):
        for recipient in (None, "you@example.com", 5):
            self.settings["digest_recipient"] = recipient
            json.dump(self.settings, open(common.CONFIG_PATH, "w"))
            self.assertFalse(common.attempt("Digest", digest.run))
        self.assertIn("nowhere to go", self.problems())
