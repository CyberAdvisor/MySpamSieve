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
        self.assertTrue(view["month"]["partial"])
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
