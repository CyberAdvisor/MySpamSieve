import json
import smtplib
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

    def test_counts_by_rule_and_lists_whats_left(self):
        self.assertTrue(daily.run())
        text = self.text()
        self.assertIn("Moved to Trash: 3\n" + "-" * 50 + "\n  Prize: 3 (Gmail 2, iCloud 1)\n", text)
        self.assertIn("Deleted permanently: 2\n" + "-" * 50 + "\n  Sender's domain doesn't exist: 2 (Gmail 1, iCloud 1)\n", text)
        self.assertIn("Still in Gmail Spam: 1\n" + "-" * 50 + "\n  Someone <a@shop.example> | Still here\n", text)
        self.assertIn("Still in iCloud Junk: 1\n", text)
        self.assertIn("Problems: 0", text)
        self.assertNotIn("prize 1", text)
        self.assertEqual(self.post.sent[0][0], "gmail")

    def test_a_rule_can_list_its_messages(self):
        sweep.run()
        old = {k: v for k, v in PRIZE.items() if k != "list_in_digest"}  # as 1.x saved it
        for item, summary, shown in (({**old, "list_in_digest": True}, True, True), (old, False, True), ({**old, "perm_delete": True}, False, True),
                                     ({**old, "perm_delete": True}, True, False), ({**old, "list_in_digest": "yes"}, False, False)):
            body = digest.build_digest_body(self.records(), [], [], None, digest.rules_listed({"rules": [item, 7], "rule_deleted_summary_only": summary}))
            self.assertIn("  Prize: 3 (Gmail 2, iCloud 1)\n", body)
            self.assertEqual("      Someone <a@shop.example> | prize 1\n" in body, shown, (item, summary))
            self.assertNotIn("Nowhere", body)

    def test_only_whats_new(self):
        sweep.run()
        self.assertTrue(digest.run())
        self.gmail.add(self.gmail.spam, message(subject="prize 3"))
        sweep.run()
        digest.run()
        self.assertIn("Moved to Trash: 1\n", self.text())
        digest.run()
        self.assertIn("Moved to Trash: 0\n", self.text())

    def test_failed_send_loses_nothing(self):
        sweep.run()
        common.logger.warning("A problem to report")
        for fail in (smtplib.SMTPServerDisconnected("gone"), smtplib.SMTPRecipientsRefused({}), smtplib.SMTPDataError(550, b"no")):
            self.post.fail = fail
            self.assertFalse(common.attempt("Digest", digest.run))
        self.assertEqual((len(self.records()), self.post.sent), (5, []))
        self.post.fail = None
        digest.run()
        self.assertIn("Moved to Trash: 3\n", self.text())
        self.assertIn("A problem to report", self.text())
        self.assertIn("The digest wasn't sent, because Gmail refused the address", self.text())

    def test_goes_from_icloud_if_gmail_refuses(self):
        self.post.refuse["gmail"] = smtplib.SMTPAuthenticationError(535, b"no")
        self.assertTrue(digest.run())
        self.assertEqual(self.post.sent[0][0], "icloud")
        self.assertIn("sent from iCloud instead", self.problems())

    def test_sent_even_if_the_sweep_fails(self):
        self.gmail.password = "x"
        self.assertFalse(daily.run())
        self.assertIn("Gmail refused the app password", self.text())
        self.assertIn("Still in Gmail Spam: not known", self.text())
        self.assertIn("Prize: 1 (iCloud 1)", self.text())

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
        self.assertIn("Deleted permanently: 2\n" + "-" * 50 + "\n  Sender's domain doesn't exist: 1 (Gmail 1)\n  Old rule: 1 (Gmail 1)\n", self.text())
        self.assertIn("line 3 could not be read", self.problems())

    def test_says_if_daily_runs_were_missed(self):
        for hours, said in ((None, False), (25, False), (72, True)):
            if hours:
                common.note_state(daily={"at": (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()})
            daily.run()
            self.assertEqual("No daily run since" in self.text(), said, hours)
        daily.run()
        self.assertNotIn("No daily run since", self.text())

    def test_nowhere_to_send_it(self):
        for recipient in (None, "you@example.com", 5):
            self.settings["digest_recipient"] = recipient
            json.dump(self.settings, open(common.CONFIG_PATH, "w"))
            self.assertFalse(common.attempt("Digest", digest.run))
        self.assertIn("nowhere to go", self.problems())
