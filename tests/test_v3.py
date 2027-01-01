"""3.0 acceptance checks using only the isolated mail and settings fixtures."""
import json
import os
from unittest import mock

from tests import pretend
from tests.pretend import message, rule
import accounts
import common
import digest
import domain_check
import mailbox_io
import panel
import rules
import sweep
import sweeper


# Change log: v3.0.2 (2027-01-01) Check quiet delivery, move recovery and Home diagnostics.
# Change log: v3.0.0 (2026-12-31) Cover domain-first checks, iCloud recovery, display cleanup and Home explanations.
# Change log: v3.0.0 (2026-12-30) Support diagnostics and sweep history.
class Support(pretend.Case):
    def test_private_data_stays_out_of_diagnostics(self):
        secret = "person@example.invalid private subject, password, rule and body"
        self.config([rule(secret, "subject", secret)], kinds=["gmail", "icloud"])
        common.note_state(delivery_problem=secret, successful_sweep={"at": secret})
        with mock.patch.object(common, "read_error_log", return_value=[
                "couldn't move a message to Trash " + secret, secret]), \
                mock.patch.object(panel.platform, "mac_ver", return_value=("15.6",)):
            state = panel.state()
        summary = state["support"]
        self.assertIn("macOS: 15.6", summary)
        self.assertIn("Last successful sweep: Not recorded", summary)
        self.assertIn("Trash move failed", summary)
        self.assertIn("Digest delivery problem", summary)
        self.assertIn("details omitted", summary)
        self.assertNotIn("@", summary)
        for word in secret.split():
            self.assertNotIn(word, summary)
        for problem in state["problems"]:
            self.assertNotIn(secret, problem["summary"])

    def test_failed_sweep_preserves_last_success(self):
        gmail = self.server("gmail", [])
        self.server("icloud", [])
        self.config()
        self.assertTrue(sweep.run())
        before = common.load_state()["successful_sweep"]
        self.assertEqual(before["at"], common.load_state()["sweep"]["at"])
        gmail.password = "refuse"
        self.assertFalse(sweep.run())
        self.assertEqual(common.load_state()["successful_sweep"], before)
        self.assertIn("Gmail sweep failed", panel.state()["support"])


class Safety(pretend.Case):
    def test_dotless_and_revocation(self):
        gmail = self.server("gmail", [message("a@nodots"), message("a@gone-example.test")])
        self.config(spam_domain_perm_delete=True)
        real = sweep.domain_status

        def check(sender):
            if "gone" in sender:
                panel.switch_forever({"on": False})
                panel.switch_forever({"on": True})
            return real(sender)

        with mock.patch.object(sweep, "domain_status", side_effect=check):
            self.assertTrue(sweep.run())
        self.assertEqual(len(gmail.folders[gmail.trash]), 2)
        self.assertFalse(any("EXPUNGE" in cmd for cmd in gmail.log))

    def test_recover(self):
        self.config(spam_domain_perm_delete=True)
        panel.save_recipient({"address": "new@example.test"})
        with open(common.CONFIG_PATH, "w") as f:
            f.write("{")
        with mock.patch.object(panel.work, "read_mail"):
            panel.restore_config({})
        self.assertIs(self.saved_config()["spam_domain_perm_delete"], False)
        self.assertEqual(self.saved_config()["digest_recipient"], "new@example.test")

    def test_address(self):
        fields = {"from": "other@example.test (me@shop.example)",
                  "to": '"me@shop.example" <other@example.test>, Bob <bob@example.test>'}
        for key in fields:
            self.assertFalse(rules.matches(rules.compile_rule(rule("Test", key, "me@shop.example", "address")), fields))
        self.assertTrue(rules.matches(rules.compile_rule(rule("Test", "to", "BOB@example.test", "address")), fields))
        item = rule("Test", "subject", "deal")
        item["except"] = [rule("Skip", "from", "other@example.test", "address")]
        self.assertFalse(rules.matches(rules.compile_rule(item), dict(fields, subject="deal")))

    def test_stale_account(self):
        gmail = self.server("gmail", [message()])
        account = accounts.load_accounts(self.config())[0][0]
        listed = digest.list_remaining(account)["mail"][0]
        self.config(accounts={"gmail": {"address": account.address, "enabled": False}})
        with mock.patch.object(panel.work, "find", return_value=(account, listed)), mock.patch.object(panel.work, "read_mail") as refresh:
            with self.assertRaises(common.UserFacingError):
                panel.trash({"id": listed["mark"]})
            refresh.assert_called_once()
        self.assertFalse(gmail.folders[gmail.trash])

    def test_mismatched_legacy(self):
        self.config(kinds=["gmail"])
        common._write_json({"email": "other@example.test", "app_password": "fake"}, common.CREDENTIALS_PATH)
        self.assertIsNone(panel.legacy_identity("me@gmail.example"))
        with self.assertRaises(panel.Refused):
            panel.delete_old_file({"confirm": True})
        self.assertTrue(os.path.exists(common.CREDENTIALS_PATH))


class Reliability(pretend.Case):
    def test_idle_transition(self):
        gmail = self.server("gmail", [message()])
        account = accounts.load_accounts(self.config())[0][0]
        idle = pretend._Handler.idle

        def early(handler):
            gmail.add(gmail.spam, message())
            handler.send(b"* 2 EXISTS")
            return idle(handler)

        with mock.patch.object(pretend._Handler, "idle", early), mailbox_io.opened(account, waiting=True) as box:
            self.assertTrue(box.wait_for_mail(len(box.uids()), 1, lambda: False))

    def test_fallback_recovers(self):
        gmail = self.server("gmail", [message()])
        gmail.able = b" UIDPLUS"
        account = accounts.load_accounts(self.config(sweep_automatically=True))[0][0]
        queue = sweeper.Pending()
        watch = sweeper.Watch(account, queue)
        with mock.patch.object(sweeper, "FALLBACK", .25), mock.patch.object(mailbox_io, "WAIT_STEP", .05):
            watch.start()
            try:
                self.assertTrue(queue.wait(2))
                for _ in range(80):
                    if sweeper.details().get("gmail", {}).get("mode") == "15-minute fallback":
                        break
                    watch.halted.wait(.02)
                self.assertEqual(sweeper.details()["gmail"]["mode"], "15-minute fallback")
                queue.take()
                gmail.able += b" IDLE"
                self.assertTrue(queue.wait(2))
                for _ in range(80):
                    if sweeper.details()["gmail"]["mode"] == "Real-time":
                        break
                    watch.halted.wait(.02)
                self.assertEqual(sweeper.details()["gmail"]["mode"], "Real-time")
            finally:
                watch.halted.set()
                watch.join(2)
        self.assertFalse(watch.is_alive())

    def test_cancel_and_no_duplicate(self):
        gmail = self.server("gmail", [message()])
        self.config(sweep_automatically=True)
        pending = {"epoch": None, "pending": {"gmail": {"address": "me@gmail.example", "folder": gmail.spam, "validity": "7",
                                                      "uids": [gmail.folders[gmail.spam][0].uid]}}}
        sweep.run()
        before = len(gmail.log)
        sweep.run(True, queued=pending)
        self.assertEqual(before, len(gmail.log))
        for flag in (False, True):
            with common.changing_config() as config:
                config["sweep_automatically"] = flag
            pending["pending"]["gmail"]["uids"].append(999)
            sweep.run(True, queued=pending)
        self.assertEqual(before, len(gmail.log))

    def test_retry_dns(self):
        gmail = self.server("gmail", [message("a@gone-now.example")])
        self.config()
        with mock.patch.object(domain_check, "query_rcode", return_value=None):
            sweep.run(True)
        self.assertEqual(len(gmail.folders[gmail.spam]), 1)
        sweep.run(True)
        self.assertFalse(gmail.folders[gmail.spam])

    def test_gone_or_unconfirmed(self):
        gmail = self.server("gmail", [message()])
        self.config([rule("A", "subject", "hello")])
        with mock.patch.object(mailbox_io.Mailbox, "to_trash", return_value=None):
            self.assertFalse(sweep.run())
        self.assertIn("Unconfirmed action", self.problems())
        self.assertFalse(self.records())

        def vanish(sender):
            gmail.folders[gmail.spam].clear()
            return "registered"

        with mock.patch.object(sweep, "domain_status", side_effect=vanish):
            self.assertTrue(sweep.run())
        self.assertFalse(self.records())

    def test_disabled_sender(self):
        self.server("gmail")
        self.server("icloud")
        self.config()
        common.append_log({"check": "domain"})
        for kind in ["gmail", "icloud"]:
            with common.changing_config() as config:
                config["accounts"][kind]["enabled"] = False
        with self.assertRaises(common.UserFacingError):
            digest.run()
        self.assertTrue(panel.state()["delivery"])
        self.assertTrue(self.records())
        with common.changing_config() as config:
            config["accounts"]["icloud"]["enabled"] = True
        digest.run()
        self.assertEqual(self.post.sent[0][0], "icloud")


class History(pretend.Case):
    def test_private_and_stable_ids(self):
        self.server("gmail", [message("a@local"), message()])
        old = self.config([rule("One", "subject", "hello", list_in_digest=True)])
        sweep.run()
        private, ordinary = self.records()
        self.assertTrue({"subject", "from", "body"}.isdisjoint(private))
        key = ordinary["rule_id"]
        with common.changing_config() as config:
            config["rules"][0]["name"] = "Two"
        self.assertIn(key, digest.rules_listed(common.refresh_spare()))
        with common.changing_config() as config:
            config["rules"] = [dict(r) for r in old["rules"]]
        self.assertNotIn(key, digest.rules_listed(common.refresh_spare()))
        with open(os.path.join(common.PREVIOUS, "config.json")) as f:
            self.assertEqual(json.load(f), old)

    def test_bad_recipient(self):
        self.server("gmail")
        common.append_log({"check": "domain"})
        for value in ("one@example.test,two@example.test", "a@x..test", "a@example.org\nBcc: other@example.test"):
            self.config(digest_recipient=value)
            with self.assertRaises(common.UserFacingError):
                digest.run()
            self.assertTrue(panel.state()["delivery"])
        self.assertFalse(self.post.sent)
        self.assertEqual(len(self.records()), 1)

    def test_recover_twice(self):
        self.config()
        common.refresh_spare()
        for bad in ("{", "["):
            with open(common.CONFIG_PATH, "w") as f:
                f.write(bad)
            with mock.patch.object(panel.work, "read_mail"):
                panel.restore_config({})
        self.assertEqual(len([f for f in os.listdir(common.BASE_DIR) if f.startswith("config.broken-")]), 2)

    def test_overdue(self):
        self.server("gmail")
        config = self.config(sweep_automatically=True)
        found = accounts.load_accounts(config)[0]
        stale = {"gmail": {"last": 100, "due": 700, "address": found[0].address, "mode": "Real-time"}}
        with mock.patch.object(sweeper, "details", return_value=stale), mock.patch.object(sweeper, "running", return_value=True):
            self.assertTrue(sweeper.monitoring(config, found)[0]["overdue"])


class Delivery(pretend.Case):
    def test_subjects(self):
        text = "Vi🔥a\u200bgra 👩🏽‍💻 🇨🇦 1️⃣ café 日本"
        self.assertEqual(common.display_subject(text), "Viagra café 日本")
        self.assertEqual(common.display_subject("🎁\x00"), "(no subject)")
        for pattern in ("Viagra", "🔥"):
            item = rule("A", "subject", pattern)
            self.assertTrue(rules.matches(rules.compile_rule(item), {"subject": text}))
            item["except"] = [rule("B", "subject", "Viagra")]
            self.assertFalse(rules.matches(rules.compile_rule(item), {"subject": text}))

    def test_failed_delivery_and_omitted(self):
        self.server("gmail", [message(subject=s) for s in ("first", "second", "third")])
        self.config()
        self.post.fail = OSError("unavailable")
        with mock.patch.object(digest, "MAX_LISTED", 2):
            with self.assertRaises(common.UserFacingError):
                digest.run()
            self.assertFalse(common.load_state().get("reported"))
            self.post.fail = None
            digest.run()
            self.assertIn("New messages requiring review: 2", self.post.sent[-1][1].get_content())
            digest.run()
            body = self.post.sent[-1][1].get_content()
            self.assertIn("Subject: first", body)
            self.assertIn("Previously reported: 2", body)
            self.assertNotIn("Subject: second", body)

    def test_quiet_week_and_manual(self):
        import daily
        self.server("gmail")
        self.config(attention_only=True)
        self.assertTrue(daily.run())
        common.append_log({"check": "domain", "deletion_type": "trash"})
        common.logger.warning("Earlier failure")
        self.assertTrue(daily.run())
        self.assertEqual(len(self.post.sent), 1)
        self.assertEqual(len(self.records()), 1)
        common.note_state(digest={"at": "2020-01-01T00:00:00+00:00"})
        self.assertTrue(daily.run())
        self.assertEqual(len(self.post.sent), 2)
        self.assertFalse(self.records())
        self.assertTrue(digest.run())
        self.assertEqual(len(self.post.sent), 3)

    def test_subject_recheck_once(self):
        from email.header import Header
        self.server("gmail", [message(subject=Header("sa🔥le", "utf-8").encode()), message()])
        config = self.config([rule("Deal", "subject", "sale")])
        with mock.patch.object(sweep, "PROJECT_VERSION", "2.2.0"):
            sweep._save_seen(sweep.checked_with(config), {"gmail": {"address": "me@gmail.example", "validity": "7", "uids": [106, 109]}})
        self.assertTrue(sweep.run(True))
        self.assertEqual(len(self.records()), 1)
        self.assertEqual(panel.state()["month"]["examined"], 0)
        with mock.patch.object(mailbox_io.Mailbox, "read", side_effect=AssertionError("recheck")):
            self.assertTrue(sweep.run(True))


class Statistics(pretend.Case):
    @mock.patch.object(common, "local_date", new=lambda: "2027-01-01")
    def test_unique_and_rolling(self):
        import activity
        from datetime import date, timedelta
        gmail = self.server("gmail", [message(subject="offer"), message(), message("a@local")])
        self.config([rule("Deal", "subject", "offer")])
        self.assertTrue(sweep.run())
        self.assertTrue(sweep.run())
        self.assertTrue(digest.run())
        view = panel.state()
        self.assertEqual(view["rules"][0]["recent"], 1)
        self.assertEqual(view["trackedDays"], 1)
        # One tracked day covers the month so far only on the first.
        self.assertFalse(view["month"]["partial"])
        with mock.patch.object(common, "local_date", return_value="2027-01-02"):
            self.assertTrue(panel.state()["month"]["partial"])
        self.assertEqual([view["month"][k] for k in ("examined", "handled", "review", "rules", "domain")], [3, 2, 1, 1, 1])
        with common.changing_config() as config:
            config["rules"][0]["name"] = "Renamed"
            config["rules"][0]["pattern"] = "hello"
        self.assertTrue(sweep.run())
        self.assertFalse(gmail.folders[gmail.spam])
        self.assertEqual(panel.state()["month"]["examined"], 3)
        key = self.saved_config()["rules"][0]["id"]
        today = date.fromisoformat(common.local_date())
        self.assertEqual(activity.overview(common.load_state(), today + timedelta(days=29))[1][key], 2)
        self.assertEqual(activity.overview(common.load_state(), today + timedelta(days=30))[1][key], 0)

    def test_month_window(self):
        import activity
        from datetime import date
        for year in (2023, 2024, 2025):
            activity.record("manual", day=date(year, 2, 1))
        months = common.load_state()["activity"]["months"]
        self.assertEqual(sorted(months), ["2024-02", "2025-02"])

    def test_preview(self):
        entry = rule("Deal", "subject", "sale")
        entry["except"] = [rule("Skip", "from", "friend"), rule("Other", "subject", "sale")]
        item = rules.compile_rule(entry)
        self.assertEqual(rules.evaluate(item, {"subject": "sale", "from": "friend"}), "excluded")
        self.assertEqual(rules.evaluate(item, {"subject": "sale", "unreadable": True}), "unknown")


class Upgrade(pretend.Case):
    def test_interrupted_copy_then_clean_retry_and_restore(self):
        from pathlib import Path
        import shutil
        import tempfile
        old = self.config([{"name": "Older", "field": "subject", "pattern": "offer", "total_hits": 42}])
        common.note_state(digest={"at": "2026-01-01T00:00:00+00:00"})
        common.append_log({"matched_rule": "Older", "subject": "private"})
        with mock.patch.object(shutil, "copyfile", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                common.refresh_spare()
        self.assertEqual(self.saved_config(), old)
        self.assertFalse(os.path.exists(common.PREVIOUS))
        migrated = common.refresh_spare()
        self.assertEqual(migrated, common.refresh_spare())
        self.assertEqual(migrated["rules"][0]["total_hits"], 42)
        self.assertIn("id", migrated["rules"][0])
        self.assertNotIn("private", digest.build_digest_body(self.records(), [], [], listed=digest.rules_listed(migrated)))
        with tempfile.TemporaryDirectory() as root:
            restored = Path(root) / "restore"
            shutil.copytree(common.PREVIOUS, restored)
            self.assertEqual(common.load_config(restored / "config.json"), old)
            self.assertEqual(json.loads((restored / "state.json").read_text())["digest"]["at"], "2026-01-01T00:00:00+00:00")
            self.assertEqual(json.loads((restored / "log.jsonl").read_text()), self.records()[0])
            self.assertFalse((restored / "credentials.json").exists())

    def test_failed_spare_preserves_previous(self):
        self.config()
        previous = common.refresh_spare()
        write = common._write_json

        def fail(value, path):
            if path == common.CONFIG_LAST_GOOD_PATH:
                raise OSError("disk full")
            write(value, path)

        with mock.patch.object(common, "_write_json", side_effect=fail):
            panel.save_recipient({"address": "new@example.test"})
        self.assertEqual(common.load_config(common.CONFIG_LAST_GOOD_PATH), previous)
        self.assertIn("spare copy", self.problems())

    def test_home_and_digest_privacy_after_rename_and_reuse(self):
        self.server("gmail", [message(subject="offer")])
        self.config([rule("Deal", "subject", "offer", list_in_digest=False)])
        sweep.run()
        with common.changing_config() as config:
            config["rules"] = [rule("Deal", "subject", "offer", list_in_digest=True)]
        self.assertEqual(panel.state()["deleted"][0]["mail"], [])
        digest.run()
        self.assertNotIn("Subject: offer", self.post.sent[-1][1].get_content())

    def test_inconclusive_mail_change_is_not_counted(self):
        gmail = self.server("gmail", [message(subject="offer")])
        self.config([rule("Deal", "subject", "offer")])
        gmail.fault = ("STORE .*Spam", "after")
        self.assertFalse(sweep.run())
        self.assertFalse(self.records())
        self.assertEqual(panel.state()["rules"][0]["total"], 0)
        digest.run()
        self.assertIn("Unconfirmed actions: 1", self.post.sent[-1][1].get_content())
        self.assertTrue(sweep.run())
        digest.run()
        self.assertNotIn("Unconfirmed actions", self.post.sent[-1][1].get_content())

    def test_try_it_limits_each_folder(self):
        self.server("gmail", [message()] * 201)
        self.server("icloud", [message()] * 2)
        config = self.config()
        left = [digest.list_remaining(a) for a in accounts.load_accounts(config)[0]]
        asked = {"rule": {"name": "Test", "all": [rule("Test", "subject", "hello")], "except": []}}
        with mock.patch.dict(os.environ, SIEVE_PLACE=pretend.PLACE, PYTHONPATH=os.path.join(pretend.SOURCE, "tests", "stand_ins")):
            with mock.patch.object(panel.work, "left", left), mock.patch.object(panel.work, "read_at", 1):
                result = panel.try_rule(asked)
        self.assertEqual([(r["tested"], r["omitted"]) for r in result["coverage"]], [(200, 1), (2, 0)])
        self.assertEqual(len(result["caught"]), 202)

    def test_unreadable_history_is_preserved(self):
        from pathlib import Path
        Path(common.STATE_PATH).write_text('{"reported":')
        common.note_state(test=True)
        copies = list(Path(common.BASE_DIR).glob("damaged-state-*/state.json"))
        self.assertEqual([file.read_text() for file in copies], ['{"reported":'])
        self.assertTrue(common.load_state()["test"])

    def test_enable_does_not_upgrade_current_sweep(self):
        gmail = self.server("gmail", [message("a@gone-today.test")])
        self.config(spam_domain_perm_delete=False)

        def switch(sender):
            panel.switch_forever({"on": True})
            return "unregistered"

        with mock.patch.object(sweep, "domain_status", side_effect=switch):
            self.assertTrue(sweep.run())
        self.assertEqual(len(gmail.folders[gmail.trash]), 1)
        gmail.add(gmail.spam, message("a@gone-next.test"))
        self.assertTrue(sweep.run())
        self.assertEqual([r["deletion_type"] for r in self.records()], ["trash", "permanent"])

    def test_unknown_address_exception_skips_rule(self):
        item = rule("Offer", "subject", "deal")
        item["except"] = [rule("Skip", "from", "other@example.test", "address")]
        self.assertEqual(rules.evaluate(rules.compile_rule(item), {"subject": "deal", "from": "Other <broken"}), "unknown")


class MailSafety(pretend.Case):
    def test_ambiguous_senders_are_never_actionable(self):
        raw = [
            message("a@gone-test.example", extra="From: b@shop.example\r\n"),
            message("a@gone-test.example, b@shop.example"),
            message("a@gone-test.example, b@shop.example", extra="Sender: agent@shop.example\r\n"),
            message("a@nodots", extra="From: friend@example.test\r\n"),
            message("Someone <broken"),
            message("one@example.test <a@gone-test.example>"),
            message("one@example.test, Two <a@gone-test.example>"),
            message("First <one@example.test> <a@gone-test.example>"),
            message(sender=""),
        ]
        servers = [self.server(kind, raw) for kind in ("gmail", "icloud")]
        item = rule("Greeting", "subject", "hello")
        item["except"] = [rule("Skip", "to", "friend@example.test", "address")]
        config = self.config([item], spam_domain_perm_delete=True)
        with mock.patch.object(sweep, "domain_status", side_effect=AssertionError):
            self.assertTrue(sweep.run())
        for account in accounts.load_accounts(config)[0]:
            listed = digest.list_remaining(account)["mail"][0]
            self.assertEqual(rules.evaluate(rules.compile_rule(item), listed), "unknown")
            with mock.patch.object(panel.work, "find", return_value=(account, listed)), mock.patch.object(panel.work, "read_mail"):
                with self.assertRaisesRegex(common.UserFacingError, "ambiguous"):
                    panel.trash({"id": listed["mark"]})
        for s in servers:
            self.assertEqual([m.raw for m in s.folders[s.spam]], raw)
            self.assertFalse(any(c.startswith(("UID STORE", "UID COPY", "UID EXPUNGE")) for c in s.log))
        self.assertFalse(self.records())

    def test_valid_recipients_and_encoded_name(self):
        item = rule("Greeting", "subject", "hello")
        item["except"] = [rule("Skip", "to", "friend@example.test", "address")]
        protected = message(to="a@shop.example,\r\n Friend <friend@example.test>")
        blind = message().replace(b"To: me@icloud.example\r\n", b"")
        encoded = message(sender="=?UTF-8?Q?Alias=2C_Ph.D.?= <real@shop.example>")
        s = self.server("gmail", [protected, blind, encoded])
        fields = common.extract_fields(common.parse_message(encoded))
        self.assertTrue(rules.matches(rules.compile_rule(rule("Real", "from", "real@shop.example", "address")), fields))
        self.config([item])
        self.assertTrue(sweep.run())
        self.assertEqual([m.raw for m in s.folders[s.spam]], [protected])

    def setup_move(self):
        self.raw = message(subject="private offer")
        self.s = self.server("icloud", [self.raw])
        self.config([rule("Deal", "subject", "offer")])
        return self.s

    def finished(self, copies=1):
        s = self.s
        self.assertTrue(sweep.run(new_only=True), self.problems())
        self.assertTrue(sweep.run())
        self.assertFalse(s.folders[s.spam])
        self.assertEqual(len(s.folders[s.trash]), 1)
        self.assertEqual(sum(c.startswith("UID COPY") for c in s.log), copies)
        self.assertEqual(len(self.records()), 1)
        self.assertEqual(self.saved_config()["rules"][0]["total_hits"], 1)
        self.assertEqual(panel.state()["rules"][0]["recent"], 1)
        self.assertFalse(common.load_state().get("icloud_moves"))

    def test_identical_old_copy_is_not_confirmation(self):
        s = self.setup_move()
        s.says_copyuid = False
        s.add(s.trash, self.raw + b"\r\n")
        s.lose_copies = True
        self.assertFalse(sweep.run())
        self.assertFalse(self.records())
        self.assertEqual(len(s.folders[s.spam]), 1)
        self.assertFalse(any(c.startswith("UID EXPUNGE") for c in s.log))
        self.assertTrue(any("Unconfirmed action" in p["text"] for p in panel.state()["problems"]))
        digest.run()
        self.assertIn("Unconfirmed actions: 1", self.post.sent[-1][1].get_content())
        s.lose_copies = False
        self.assertTrue(sweep.run())
        self.assertEqual(len(s.folders[s.trash]), 2)
        self.assertEqual(len(self.records()), 1)

    def test_interrupted_copy(self):
        s = self.setup_move()
        s.add(s.trash, self.raw)
        s.fault = ("^UID COPY", "after")
        self.assertFalse(sweep.run())
        self.assertFalse(self.records())
        self.assertNotIn("private offer", json.dumps(common.load_state()["icloud_moves"]))
        self.assertTrue(sweep.run(new_only=True))
        self.assertEqual(len(s.folders[s.trash]), 2)
        self.assertEqual(len(self.records()), 1)
        self.assertEqual(sum(c.startswith("UID COPY") for c in s.log), 1)

    def test_no_copy_before_disconnect(self):
        self.setup_move().fault = ("^UID COPY", "before")
        self.assertFalse(sweep.run())
        self.finished(copies=2)

    def test_refused_removal(self):
        self.setup_move().fault = ("^UID EXPUNGE", "no")
        self.assertFalse(sweep.run())
        self.assertIn("Unconfirmed action", self.problems())
        self.assertFalse(self.records())
        self.finished()

    def test_disconnect_after_removal(self):
        self.setup_move().fault = ("^UID EXPUNGE", "after")
        self.assertFalse(sweep.run())
        self.assertFalse(self.records())
        digest.run()
        self.assertIn("Unconfirmed actions: 1", self.post.sent[-1][1].get_content())
        self.finished()
        digest.run()
        self.assertNotIn("Unconfirmed actions", self.post.sent[-1][1].get_content())

    def test_modified_copy_blocks_retry(self):
        s = self.setup_move()
        s.fault = ("^UID EXPUNGE", "no")
        self.assertFalse(sweep.run())
        s.folders[s.trash][0].raw = message(subject="different")
        self.assertFalse(sweep.run())
        self.assertEqual(len(s.folders[s.spam]), 1)
        self.assertEqual(len(s.folders[s.trash]), 1)
        self.assertFalse(self.records())

    def test_missing_copy_replaced(self):
        s = self.setup_move()
        s.fault = ("^UID EXPUNGE", "no")
        self.assertFalse(sweep.run())
        s.folders[s.trash].clear()
        self.finished(copies=2)

    def test_manual_interruption_reconciled_by_sweep(self):
        s = self.server("icloud", [message()])
        account = accounts.load_accounts(self.config())[0][0]
        listed = digest.list_remaining(account)["mail"][0]
        s.fault = ("^UID COPY", "after")
        with mock.patch.object(panel.work, "find", return_value=(account, listed)), mock.patch.object(panel.work, "read_mail"):
            with self.assertRaises(mailbox_io.Unconfirmed):
                panel.trash({"id": listed["mark"]})
        self.assertTrue(sweep.run(new_only=True))
        self.assertEqual([r["check"] for r in self.records()], ["hand"])
        self.assertEqual(len(s.folders[s.trash]), 1)
        self.assertFalse(s.folders[s.spam])

    def test_distinct_trash_numbering_and_uidnext(self):
        s = self.setup_move()
        s.tell_next, s.trash_validity = True, 22
        s.add(s.trash, self.raw)
        self.assertTrue(sweep.run(), self.problems())
        self.assertEqual(len(s.folders[s.trash]), 2)
        self.assertEqual(len(self.records()), 1)

    def test_trash_renumbered_during_retry(self):
        s = self.setup_move()
        s.fault = ("^UID EXPUNGE", "no")
        self.assertFalse(sweep.run())
        s.trash_validity = 91
        self.assertFalse(sweep.run())
        self.assertEqual(len(s.folders[s.spam]), 1)
        self.assertEqual(len(s.folders[s.trash]), 1)
        self.assertFalse(self.records())

    def test_multiple_possible_copies_are_uncertain(self):
        s = self.setup_move()
        s.fault = ("^UID COPY", "after")
        self.assertFalse(sweep.run())
        s.add(s.trash, self.raw)
        self.assertFalse(sweep.run())
        self.assertEqual(len(s.folders[s.spam]), 1)
        self.assertEqual(len(s.folders[s.trash]), 2)
        self.assertFalse(self.records())

    def test_no_copy_without_saved_recovery_record(self):
        s = self.setup_move()
        with mock.patch.object(mailbox_io.Mailbox, "_remember", side_effect=OSError):
            self.assertFalse(sweep.run())
        self.assertFalse(any(c.startswith(("UID STORE", "UID COPY", "UID EXPUNGE")) for c in s.log))
        self.assertFalse(self.records())


class DisplayNamePunctuation(pretend.Case):
    def test_clear_mailboxes_allow_punctuation(self):
        for name in ("Dr. Alex Smith", "A.B. Jones", "Example.Co", "Sales Inc.", "O'Neil-Smith", '"Jones, A."'):
            with self.subTest(name=name):
                sender = name + " <staff@shop.example>"
                to = "Dr. A. <friend@example.test>, Support.Team <team@example.test>"
                fields = common.extract_fields(common.parse_message(message(sender, to=to)))
                self.assertEqual(fields["addresses"], {"from": ["staff@shop.example"],
                                                       "to": ["friend@example.test", "team@example.test"]})
                item = rule("Team", "from", "staff@shop.example", "address")
                for source in (fields, {"from": sender, "to": to}):
                    self.assertEqual(rules.evaluate(rules.compile_rule(item), source), "matched")
                item["except"] = [rule("Skip", "to", "team@example.test", "address")]
                self.assertEqual(rules.evaluate(rules.compile_rule(item), fields), "excluded")

    def test_subject_domain_and_exception(self):
        protected = message("Dr. Pat <staff@shop.example>", to="A. Jones <friend@example.test>")
        spam = [message("Sales.Team <staff@shop.example>"), protected,
                message("Dr. Pat <staff@gone-test.example>")]
        servers = [self.server(kind, spam) for kind in ("gmail", "icloud")]
        item = rule("Greeting", "subject", "hello")
        item["except"] = [rule("Skip", "to", "friend@example.test", "address")]
        self.config([item], spam_domain_perm_delete=False)
        self.assertTrue(sweep.run())
        for s in servers:
            self.assertEqual([m.raw for m in s.folders[s.spam]], [protected])
            self.assertEqual(len(s.folders[s.trash]), 2)
        self.assertEqual([r["check"] for r in self.records()], ["rule", "domain"] * 2)
        self.assertFalse(self.problems())

    def test_period_never_excuses_ambiguous_sender(self):
        name = "Dr. Pat <staff@gone-test.example>"
        spam = [message(name, extra="From: second@example.test\r\n"),
                message(name + ", second@example.test"),
                message("Dr. Pat <bad..address@gone-test.example>"),
                message("Dr. Pat <bad.@gone-test.example>"),
                message("Dr. Pat <bad@@gone-test.example>")]
        s = self.server("gmail", spam)
        self.config([rule("Greeting", "subject", "hello")], spam_domain_perm_delete=True)
        with mock.patch.object(sweep, "domain_status", side_effect=AssertionError):
            self.assertTrue(sweep.run())
        self.assertEqual([m.raw for m in s.folders[s.spam]], spam)
        self.assertFalse(self.records())
        self.assertFalse(any(c.startswith(("UID STORE", "UID COPY", "UID EXPUNGE")) for c in s.log))


class SenderDomainFirst(pretend.Case):
    def test_domain_actions_skip_recipient_and_rule_processing(self):
        spam = [message("[Notice] <a@gone-test.example>", extra="To: other@example.test\r\n"),
                message('"Alias@shop.example" <a@nodots>', to="A. Jones <broken")]
        servers = [self.server(kind, spam) for kind in ("gmail", "icloud")]
        self.config([rule("Greeting", "subject", "hello")], spam_domain_perm_delete=True)
        with mock.patch.object(sweep, "extract_fields", side_effect=AssertionError("too early")), \
                mock.patch.object(common, "header_addresses", side_effect=AssertionError("recipient parsed")), \
                mock.patch.object(sweep, "first_match", side_effect=AssertionError("rules called")):
            self.assertTrue(sweep.run())
        for s in servers:
            self.assertFalse(s.folders[s.spam])
            self.assertEqual(len(s.folders[s.trash]), 1)
            self.assertTrue(s.folders[s.trash][0].raw.startswith(spam[1]))
        self.assertEqual([r["deletion_type"] for r in self.records()], ["permanent", "trash"] * 2)
        self.assertTrue(all(r["check"] == "domain" and "from" not in r and "subject" not in r for r in self.records()))

    def test_unknown_domain_retried_despite_ambiguous_recipient(self):
        s = self.server("gmail", [message("a@gone-test.example", to="A. Jones <broken")])
        self.config([rule("Greeting", "subject", "hello")])
        with mock.patch.object(sweep, "domain_status", return_value="unknown") as lookup:
            self.assertTrue(sweep.run(new_only=True))
            lookup.assert_called_once()
        self.assertFalse(self.records())
        self.assertTrue(sweep.run(new_only=True))
        self.assertEqual(len(s.folders[s.trash]), 1)
        self.assertEqual([r["check"] for r in self.records()], ["domain"])

    def test_registered_domain_still_protects_recipient_exceptions(self):
        spam = [message('"a@gone-bait.example" <real@shop.example>', extra="To: friend@example.test\r\n"),
                message("Dr. Alex <real@shop.example>", to="A. Jones <friend@example.test>, bad..address@example.test")]
        s = self.server("gmail", spam)
        item = rule("Greeting", "subject", "hello")
        item["except"] = [rule("Skip", "to", "friend@example.test", "address")]
        config = self.config([item], spam_domain_perm_delete=True)
        with mock.patch.object(sweep, "check_domain_registration", return_value="registered") as lookup:
            self.assertTrue(sweep.run())
            self.assertEqual(lookup.call_args_list, [mock.call("shop.example")] * 2)
        self.assertEqual(len(s.folders[s.spam]), 2)
        self.assertFalse(self.records())
        account = accounts.load_accounts(config)[0][0]
        listed = digest.list_remaining(account)["mail"][0]
        with mock.patch.object(panel.work, "find", return_value=(account, listed)), mock.patch.object(panel.work, "read_mail"):
            with self.assertRaisesRegex(common.UserFacingError, "ambiguous"):
                panel.trash({"id": listed["mark"]})
        self.assertFalse(s.folders[s.trash])


class DisplayCleanup(pretend.Case):
    def test_only_displayed_text_changes(self):
        item = {"from": "★ Café\u200b Sol 🍆 <offers+news@example.com>",
                "to": "✦ Dr. A. Jones ➤ <alex.jones@example.org>",
                "subject": "Your ✦ week★end\0 offer 🔥"}
        self.assertEqual(common.display_subject(item["subject"]), "Your weekend offer")
        self.assertEqual(common.display_names(item["from"]), "Café Sol <offers+news@example.com>")
        self.assertEqual(common.display_names(item["to"]), "Dr. A. Jones <alex.jones@example.org>")
        self.assertEqual(common.display_subject("🎁\u2060 ➤ ✦ ★"), "(no subject)")
        self.assertEqual(common.display_subject("日本語 • café 25% €30 + £5"), "日本語 café 25% €30 + £5")
        for field, pattern in (("subject", "week★end"), ("subject", "🔥"), ("from", "🍆"), ("to", "➤")):
            condition = rule("Match", field, pattern)
            self.assertTrue(rules.matches(rules.compile_rule(condition), item))
            other = rule("Skip", "subject", "offer")
            other["except"] = [condition]
            self.assertEqual(rules.evaluate(rules.compile_rule(other), item), "excluded")
        self.assertFalse(rules.matches(rules.compile_rule(rule("No new match", "subject", "weekend")), item))

    def test_addresses_and_names(self):
        for address in ('sales+books@example.test', 'a-b.o_neil@example.test', 'büro@bücher.example',
                        '"a  b"@example.test', 'staff★@shop.example'):
            self.assertEqual(common.display_names("✨ <" + address + ">"), "<" + address + ">")
            self.assertEqual(common.display_names(address), address)
            self.assertIn(address, common.display_names("N" * 250 + " <" + address + ">"))
        self.assertEqual(common.display_subject("✦ Contact staff★@shop.example ➤"), "Contact staff★@shop.example")
        self.assertEqual(common.display_names("⭐ Ana <a@x.test>, ⭐ Sam <b@y.test>"), "Ana <a@x.test>, Sam <b@y.test>")
        self.assertEqual(common.display_names("★🍆"), "")
        self.assertEqual(common.display_names('"🔥" <a@x.test>'), "<a@x.test>")

    def test_home_preview_and_digest(self):
        from email.header import Header
        sender = Header("★ Café Sol 🍆", "utf-8").encode() + " <offers+news@example.com>"
        subject = Header("Your ✦ weekend offer 🔥", "utf-8").encode()
        self.server("gmail", [message(sender, subject)])
        account = accounts.load_accounts(self.config())[0][0]
        left = [digest.list_remaining(account)]
        row = left[0]["mail"][0]
        expected = {"from": "Café Sol <offers+news@example.com>", "subject": "Your weekend offer"}
        with mock.patch.object(panel.work, "left", left), mock.patch.object(panel.work, "read_at", 1):
            shown = panel._left()["folders"][0]["mail"][0]
            self.assertEqual(shown, dict(expected, id=row["mark"], reason="No result yet. Choose Sweep now to check.",
                                         address="offers+news@example.com"))
            asked = {"rule": {"name": "Test", "all": [rule("Test", "subject", "weekend")], "except": []}}
            with mock.patch.dict(os.environ, SIEVE_PLACE=pretend.PLACE, PYTHONPATH=os.path.join(pretend.SOURCE, "tests", "stand_ins")):
                self.assertEqual(panel.try_rule(asked)["caught"], [expected])
        common.append_log({"check": "hand", "account": "gmail", "deletion_type": "trash",
                           "from": row["from"], "subject": row["subject"]})
        self.assertEqual(panel._deleted(self.saved_config())[0]["mail"][0], dict(expected, account="Gmail", forever=False))
        self.assertIn("🍆", self.records()[0]["from"])
        self.assertIn("✦", row["subject"])
        digest.run()
        body = self.post.sent[-1][1].get_content()
        self.assertEqual(body.count("From: Café Sol <offers+news@example.com> | Subject: Your weekend offer"), 2)
        self.assertFalse(set("★🍆✦🔥").intersection(body))

    def test_manual_confirmation_keeps_original_record(self):
        from email.header import Header
        subject = Header("★ Your offer ➤ 🔥", "utf-8").encode()
        self.server("gmail", [message(subject=subject)])
        account = accounts.load_accounts(self.config())[0][0]
        item = digest.list_remaining(account)["mail"][0]
        with mock.patch.object(panel.work, "find", return_value=(account, item)), mock.patch.object(panel.work, "gone"):
            self.assertEqual(panel.trash({"id": item["mark"]}), "Moved “Your offer” to Trash.")
        self.assertEqual(self.records()[0]["subject"], "★ Your offer ➤ 🔥")


class SkipReasons(pretend.Case):
    def rows(self):
        found = accounts.load_accounts(self.saved_config())[0]
        left = [digest.list_remaining(a) for a in found if a.enabled]
        with mock.patch.object(panel.work, "left", left):
            return {m["subject"]: m["reason"] for f in panel._left()["folders"] for m in f["mail"]}

    def test_message_notices_stay_out_of_problems(self):
        self.server("gmail", [message("a@shop.example, b@shop.example", "Two senders")])
        self.server("icloud", [message(subject="Bad recipient", to="Alex <broken")])
        self.config()
        self.assertTrue(sweep.run())
        self.assertEqual(self.rows(), {"Two senders": "The sender address was unclear.",
                                       "Bad recipient": "The recipient list was unclear."})
        for _ in range(2):
            common.logger.warning("Message 103526 in Gmail Spam has an ambiguous From or To header and was left untouched.")
            common.logger.error("Connection failed.")
        before = self.problems()
        self.assertIn("103526", before)
        problems = panel.state()["problems"]
        self.assertEqual(len(problems), 1)
        self.assertIn("Connection failed.", problems[0]["text"])
        self.assertEqual(before, self.problems())
        self.assertTrue(digest.run())
        self.assertEqual(before, self.problems())
        self.assertFalse(panel.state()["problems"])
        common.logger.warning("New failure")
        self.assertEqual([p["text"] for p in panel.state()["problems"]], ["New failure"])

    def test_rule_decisions_survive_new_only_and_expire(self):
        s = self.server("gmail", [message(subject="Private offer"), message(subject="News")])
        offer = rule("Offers", "subject", "offer")
        offer["except"] = [rule("Private", "subject", "private")]
        self.config([offer])
        self.assertTrue(sweep.run())
        s.add(s.spam, message(subject="New"))
        self.assertTrue(sweep.run(new_only=True))
        self.assertEqual(self.rows(), {"Private offer": "A rule exception kept this message.",
                                       "News": "No rule matched.", "New": "No rule matched."})
        with open(sweep.SEEN_PATH) as f:
            saved = f.read()
        self.assertNotIn("Private offer", saved)
        self.assertNotIn("shop.example", saved)
        s.folders[s.spam][1].raw = message(subject="Replacement")
        self.assertIn("No result yet", self.rows()["Replacement"])
        self.config([offer, rule("Later", "subject", "offer")])
        self.assertIn("No result yet", self.rows()["Private offer"])
        self.assertTrue(sweep.run(new_only=True))
        self.assertNotIn("Private offer", self.rows())
        self.assertEqual(len(s.folders[s.trash]), 1)

    def test_retry_and_old_cache(self):
        self.server("icloud", [message()])
        self.config()
        with mock.patch.object(sweep, "domain_status", return_value="unknown"):
            self.assertTrue(sweep.run())
        self.assertIn("inconclusive", self.rows()["Hello"])
        self.assertTrue(sweep.run(new_only=True))
        self.assertEqual(self.rows()["Hello"], "No rules were enabled.")
        with mock.patch.object(sweep, "load_seen", return_value={"icloud": {"uids": [1]}}):
            self.assertIn("No result yet", self.rows()["Hello"])

    def test_operational_failure_still_reported(self):
        self.server("gmail", [message()])
        self.config([rule("Greeting", "subject", "hello")])
        with mock.patch.object(mailbox_io.Mailbox, "to_trash", return_value=None):
            self.assertFalse(sweep.run())
        self.assertEqual(self.rows()["Hello"], "Removal could not be confirmed.")
        self.assertTrue(any("unconfirmed" in p["text"].lower() for p in panel.state()["problems"]))
