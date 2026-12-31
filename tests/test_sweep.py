# Change log: v3.0.0 (2026-12-31) Isolate pending move records between mailbox scenarios.
import json
import os

from tests import pretend
from tests.pretend import message, rule
import common
import domain_check
import mailbox_io
import sweep

PRIZE = rule("Prize", "subject", "prize")
GONE = "X <a@gone-away.example>"


class Sweep(pretend.Case):
    def both(self, spam):
        return self.server("gmail", spam), self.server("icloud", spam)

    def test_both_accounts(self):
        spam = [message(subject="A prize"), message(GONE, "From nowhere"), message(subject="Left alone"), message(GONE, "prize nowhere")]
        servers = self.both(spam)
        self.config([PRIZE], spam_domain_perm_delete=True)
        self.assertTrue(sweep.run())
        for s in servers:
            self.assertEqual(s.subjects(s.spam), ["Left alone"])
            self.assertEqual(s.subjects(s.trash), ["A prize"])
            self.assertEqual(s.subjects("INBOX"), ["An Inbox message"])
            self.assertNotIn("\\Seen", s.folders[s.spam][0].flags)
            self.assertEqual("\\Seen" in s.folders[s.trash][0].flags, s.kind == "icloud")
            self.assertFalse([c for c in s.log if c.startswith(("CLOSE", "EXPUNGE"))])
        self.assertEqual([(r["account"], r["matched_rule"], r["deletion_type"]) for r in self.records()],
                         [(k, n, h) for k in ("gmail", "icloud") for n, h in (("Prize", "trash"), ("Spam Domain", "permanent"), ("Spam Domain", "permanent"))])
        self.assertEqual(self.saved_config()["rules"][0]["last_hit"], common.local_date())
        self.assertEqual(self.saved_config()["rules"][0]["total_hits"], sum(r["matched_rule"] == self.saved_config()["rules"][0]["name"] for r in self.records()))
        self.assertEqual(self.problems(), "")

    def test_rules_never_delete_permanently(self):
        servers = self.both([message(subject="A prize")])
        self.config([{**PRIZE, "perm_delete": True}], spam_domain_perm_delete=True)
        sweep.run()
        self.assertEqual([s.subjects(s.trash) for s in servers], [["A prize"]] * 2)

    def test_domain_goes_to_trash_unless_set_exactly_to_true(self):
        for value in (False, "true", 1, None):
            servers = self.both([message(GONE, "From nowhere")])
            self.config([], spam_domain_perm_delete=value)
            sweep.run()
            self.assertEqual([s.subjects(s.trash) for s in servers], [["From nowhere"]] * 2, value)

    def test_uncertain_dns_never_deletes(self):
        for name, dns in (("silent", lambda *_: None), ("failing", lambda *_: 2), ("says no to everything", lambda *_: 3)):
            domain_check._domain_status_cache.clear()
            domain_check._dns_state.update(off_reason=None, inconclusive_in_a_row=0)
            self.dns = dns
            servers = self.both([message(GONE, "From nowhere"), message("a@b@c..d", "Odd")])
            self.config([], spam_domain_perm_delete=True)
            sweep.run()
            self.assertEqual([s.subjects(s.spam) for s in servers], [["From nowhere", "Odd"]] * 2, name)

    def test_one_account_failing_leaves_the_other_cleaned(self):
        gmail, icloud = self.both([message(subject="A prize")])
        self.config([PRIZE])
        for break_it, words in ((lambda: setattr(gmail, "password", "x"), "refused the app password"),
                                (lambda: self.saved.pop("me@gmail.example"), "no saved app password"),
                                (lambda: setattr(gmail, "fault", ("^LIST", "before")), "connection dropped"),
                                (lambda: gmail.folders.pop(gmail.spam), "Show in IMAP")):
            icloud.add("Junk", message(subject="A prize"))
            before = dict(gmail.__dict__)
            break_it()
            self.assertFalse(sweep.run())
            self.assertEqual(icloud.subjects("Junk"), [])
            self.assertIn(words, self.problems())
            gmail.password, self.saved["me@gmail.example"] = pretend.PASSWORDS["me@gmail.example"], pretend.PASSWORDS["me@gmail.example"]
            gmail.folders.setdefault(gmail.spam, [])
            self.assertTrue(before)

    def test_account_off_is_left_alone(self):
        gmail, icloud = self.both([message(subject="A prize")])
        config = self.config([PRIZE])
        for off in (False, "true"):
            config["accounts"]["icloud"]["enabled"] = off
            json.dump(config, open(common.CONFIG_PATH, "w"))
            sweep.run()
            self.assertEqual((icloud.subjects("Junk"), icloud.log), (["A prize"], []))

    def test_updating_from_1x_carries_on(self):
        gmail = self.server("gmail", [message(subject="A prize")])
        self.saved.clear()
        json.dump({"email": "me@gmail.example", "app_password": pretend.PASSWORDS["me@gmail.example"]}, open(common.CREDENTIALS_PATH, "w"))
        old = {"digest_recipient": "me@gmail.example", "rules": [{"name": "Old", "field": "subject", "pattern": "pri[zs]e"}]}
        json.dump(old, open(common.CONFIG_PATH, "w"))
        self.assertTrue(sweep.run())
        self.assertEqual(gmail.subjects(gmail.trash), ["A prize"])
        self.assertEqual(json.load(open(common.CONFIG_BEFORE_2_PATH)), old)
        self.assertEqual(json.load(open(common.CONFIG_LAST_GOOD_PATH)), self.saved_config())

    def test_icloud_login_by_first_part_of_address(self):
        icloud = self.server("icloud", [message(subject="A prize")])
        icloud.login = "me"
        self.config([PRIZE])
        self.assertTrue(sweep.run())
        self.assertEqual(icloud.subjects("Junk"), [])

    def test_broken_config_deletes_nothing_and_names_the_spare(self):
        servers = self.both([message(subject="Keep")])
        self.config([PRIZE])
        sweep.run()
        before = [len(s.log) for s in servers]
        open(common.CONFIG_PATH, "w").write('{"rules": [}')
        self.assertFalse(common.attempt("Sweep", sweep.run))
        self.assertEqual([len(s.log) for s in servers], before)
        self.assertIn("put back the last version that worked", self.problems())

    def test_settings_changed_during_a_sweep_are_kept(self):
        self.both([message(subject="A prize")])
        self.config([PRIZE])
        real = common.append_log

        def meanwhile(entry):
            real(entry)
            with common.changing_config() as config:
                config["digest_recipient"] = "new@example.org"
        sweep.append_log = meanwhile
        self.addCleanup(setattr, sweep, "append_log", real)
        sweep.run()
        saved = self.saved_config()
        self.assertEqual((saved["digest_recipient"], saved["rules"][0]["last_hit"]), ("new@example.org", common.local_date()))

    def test_second_run_wont_start(self):
        gmail = self.server("gmail", [message(subject="A prize")])
        self.config([PRIZE])
        with common.one_run_at_a_time():
            self.assertFalse(common.attempt("Sweep", sweep.run))
        self.assertEqual((gmail.log, self.problems()), ([], ""))
        self.assertIn("already running", self.said.getvalue())

    def test_unrecorded_deletion_stops_everything(self):
        gmail, icloud = self.both([message(subject="prize 1"), message(subject="prize 2")])
        self.config([PRIZE])
        os.mkdir(common.LOG_JSONL_PATH)
        self.assertFalse(common.attempt("Sweep", sweep.run))
        self.assertEqual((gmail.subjects(gmail.spam), len(icloud.subjects("Junk"))), (["prize 2"], 2))
        self.assertIn("couldn't record what it deleted", self.problems())


class Deleting(pretend.Case):
    """Every way a deletion can go wrong. A message may be left for the next
    run, but never lost, and never counted unless it has left Spam."""

    def check(self, kind, domain, fault, always=False, prepare=None):
        # Each scenario creates an independent mailbox with reused test UIDs.
        common.note_state(icloud_moves={})
        s = self.server(kind, [message(GONE if domain else "a@b.example", "prize 1"), message(subject="other"),
                               message(GONE if domain else "a@b.example", "prize 2")])
        s.folders[s.spam][1].flags.add("\\Deleted")  # marked by some other mail app: not ours to remove
        s.fault, s.always = fault, always
        if os.path.exists(common.LOG_JSONL_PATH):
            os.remove(common.LOG_JSONL_PATH)
        if prepare:
            prepare(s)
        self.config([PRIZE], kinds=[kind], spam_domain_perm_delete=True)
        names = dict(zip((str(m.uid) for m in s.folders[s.spam]), s.subjects(s.spam)))
        fine = sweep.run()
        counted = [names[r["uid"]] for r in self.records()]
        left, trash = s.subjects(s.spam), s.subjects(s.trash)
        self.assertIn("other", left)
        for subject in ("prize 1", "prize 2"):
            if subject in counted:
                self.assertNotIn(subject, left)
            if not domain:
                self.assertTrue(subject in left or subject in trash, f"{subject} was lost")
        return s, fine, counted

    def test_every_fault(self):
        commands = {"gmail": ["SELECT", "SEARCH", "FETCH", "STORE .*Trash", "STORE .*Spam", r"STORE .*Deleted", "UID EXPUNGE"],
                    "icloud": ["SELECT", "EXAMINE", "SEARCH", "FETCH", "STORE .*Seen", "COPY", r"STORE .*Deleted", "UID EXPUNGE"]}
        tried = 0
        for kind, names in commands.items():
            for name in names:
                for how in ("no", "before", "after"):
                    for domain in (False, True):
                        for always in (False, True):
                            with self.subTest(kind=kind, name=name, how=how, domain=domain, always=always):
                                s, _, counted = self.check(kind, domain, (name, how), always)
                                tried += 1
                                if not always:  # the next run finishes the job
                                    s.fault = None
                                    sweep.run()
                                    self.assertEqual(s.subjects(s.spam), ["other"])
        self.assertEqual(tried, 180)

    def test_a_copy_that_isnt_the_same_leaves_the_original(self):
        for spoil in (lambda raw: raw[:-20], lambda raw: raw + b"\r\n", lambda raw: b"X-New: 1\r\n" + raw, lambda raw: b""):
            for told in (True, False):
                def prepare(s):
                    s.spoil, s.says_copyuid = spoil, told
                s = self.server("icloud", [message(subject="prize 1"), message(subject="prize 2")])
                common.note_state(icloud_moves={})
                prepare(s)
                self.config([PRIZE], kinds=["icloud"])
                self.assertFalse(sweep.run())
                self.assertEqual(s.subjects("Junk"), ["prize 1", "prize 2"])
                self.assertEqual(sum(c.startswith("UID COPY") for c in s.log), 1)  # it doesn't fill Trash with copies
                self.assertEqual(self.records(), [])
                self.assertIn("couldn't be confirmed", self.problems())

    def test_a_copy_that_never_arrives(self):
        s, fine, counted = self.check("icloud", False, None, prepare=lambda s: setattr(s, "lose_copies", True))
        self.assertEqual((fine, counted, s.subjects("Junk")), (False, [], ["prize 1", "other", "prize 2"]))

    def test_server_that_doesnt_say_which_is_the_copy(self):
        s, fine, counted = self.check("icloud", False, None, prepare=lambda s: setattr(s, "says_copyuid", False))
        self.assertEqual((fine, counted, s.subjects("Junk")), (True, ["prize 1", "prize 2"], ["other"]))

    def test_no_way_to_remove_one_message(self):
        for domain in (False, True):
            s, fine, counted = self.check("icloud", domain, None, prepare=lambda s: setattr(s, "able", b""))
            self.assertEqual((fine, counted, len(s.subjects("Junk")), s.subjects(s.trash)), (False, [], 3, []))

    def test_no_trash_folder(self):
        s = self.server("icloud", [message(subject="prize 1"), message(GONE, "nowhere")])
        del s.folders[s.trash]
        self.config([PRIZE], spam_domain_perm_delete=True)
        self.assertFalse(sweep.run())
        self.assertEqual(s.subjects("Junk"), ["prize 1"])
        self.assertIn("Deleted Messages", self.problems())

    def test_junk_not_reopened_after_a_copy(self):
        """Trash was the open folder, where the same number may be another message.
        (imaplib also refuses to read on after a refused SELECT.)"""
        s = self.server("icloud", [message(subject="prize 1"), message(subject="prize 2"), message(subject="prize 3")])
        second = s.folders["Junk"][1].uid
        s.folders[s.trash].append(pretend.Msg(second, message(subject="prize, but another one")))
        self.config([PRIZE])
        real = mailbox_io.Mailbox._copy_to_trash

        def refuse(box, uid, raw):
            if uid != second:
                s.fault = ("^SELECT", "no")
            real(box, uid, raw)
        mailbox_io.Mailbox._copy_to_trash = refuse
        self.addCleanup(setattr, mailbox_io.Mailbox, "_copy_to_trash", real)
        self.assertFalse(sweep.run())
        self.assertEqual(s.subjects("Junk"), ["prize 1", "prize 2", "prize 3"])
        self.assertEqual(self.records(), [])

    def test_renumbered_part_way(self):
        s = self.server("icloud", [message(subject="prize 1")])
        self.config([PRIZE])
        real = mailbox_io.Mailbox._copy_to_trash

        def renumber(box, uid, raw):
            s.validity += 1
            real(box, uid, raw)
        mailbox_io.Mailbox._copy_to_trash = renumber
        self.addCleanup(setattr, mailbox_io.Mailbox, "_copy_to_trash", real)
        self.assertFalse(sweep.run())
        self.assertEqual(s.subjects("Junk"), ["prize 1"])

    def test_unmarked_if_removing_is_refused(self):
        s, _, counted = self.check("icloud", True, ("UID EXPUNGE", "no"), always=True)
        self.assertEqual([sorted(m.flags) for m in s.folders["Junk"]], [[], ["\\Deleted"], []])


class Guard(pretend.Case):
    def test_commands_that_arent_allowed(self):
        self.server("gmail", [message()])
        self.server("icloud", [message()])
        self.config()
        for kind in ("gmail", "icloud"):
            account = next(a for a in pretend.accounts.load_accounts(common.load_config())[0] if a.kind == kind)
            for may_delete in (False, True):
                with mailbox_io.opened(account, may_delete=may_delete) as box:
                    uid = str(box.uids()[0])
                    bad = [("EXPUNGE",), ("CLOSE",), ("SELECT", '"INBOX"'), ("UID", "EXPUNGE", "1:*"), ("UID", "STORE", "1:*", "+FLAGS", "(\\Deleted)"),
                           ("UID", "STORE", uid + ",2", "+FLAGS", "(\\Deleted)"), ("UID", "COPY", uid, '"INBOX"'), ("UID", "MOVE", uid, '"INBOX"'),
                           ("APPEND", '"INBOX"'), ("DELETE", '"INBOX"'), ("UID", "FETCH", uid, "(BODY[])"), ("UID", "STORE", uid, "-FLAGS", "(\\Seen)")]
                    if kind == "gmail" or not may_delete:
                        bad.append(("UID", "STORE", uid, "+FLAGS", "(\\Seen)"))
                    if not may_delete:
                        bad += [("UID", "EXPUNGE", uid), ("UID", "STORE", uid, "+FLAGS", "(\\Deleted)"), ("SELECT", mailbox_io.quote(box.spam))]
                    for command in bad:
                        with self.assertRaises(mailbox_io.NotAllowed, msg=command):
                            box.imap._command(*command)


class LookingOnly(pretend.Case):
    def test_debug_tool_says_what_would_happen_and_changes_nothing(self):
        import debug_spam
        spam = [message(subject="A prize"), message(GONE, "Nowhere"), message(subject="Fine")]
        servers = [self.server("gmail", spam), self.server("icloud", spam)]
        self.config([PRIZE], spam_domain_perm_delete=True)
        before = [{n: [(m.uid, sorted(m.flags)) for m in f] for n, f in s.folders.items()} for s in servers]
        debug_spam.run()
        self.assertEqual(before, [{n: [(m.uid, sorted(m.flags)) for m in f] for n, f in s.folders.items()} for s in servers])
        said = self.said.getvalue()
        for words in ("moved to Trash by the rule Prize", "deleted permanently: the sender's domain doesn't exist", "left alone"):
            self.assertEqual(said.count(words), 2, words)
