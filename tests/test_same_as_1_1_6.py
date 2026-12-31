"""The real 1.1.6, taken from git, and this version clean the same made-up
Gmail Spam. They must catch the same messages, by the same rule. Allow for 3.0's
protected ambiguous headers, dotless domains and Trash-only user rules."""
# Change log: v3.0.0 (2026-12-31) Check intentional differences in header and deletion handling.
import base64
import itertools
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests import pretend
import sweep

OLD = ("common.py", "sweep.py", "domain_check.py", "VERSION")
DRIVER = """
import imaplib, sys
sys.path.append(sys.argv[3])
import only_this_mac
import common, domain_check, sweep
def connect():
    imap = imaplib.IMAP4("127.0.0.1", int(sys.argv[1]))
    imap.login("me@gmail.example", sys.argv[2])
    return imap
sweep.get_imap_connection = connect
domain_check.system_nameservers = lambda: ["127.0.0.1"]
domain_check.query_rcode = lambda server, name: 3 if name.endswith(".invalid") or name.startswith("gone-") else 0
sweep.run()
"""
RULES = [
    {"name": "prize", "field": "subject", "pattern": "free.*prize|you.?ve won"},
    {"name": "forever", "field": "body", "pattern": r"bitcoin\s+wallet", "perm_delete": True},
    {"name": "deep", "field": "from", "pattern": r"@(?:(?:[a-z0-9-]+\.){4,}[a-z0-9-]+(?<!\.uk)(?<!\.au)|(?:[a-z0-9-]+\.){5,}(?:uk|au))(?![a-z0-9.-])"},
    {"name": "alias", "field": "to", "pattern": r"old-alias@yours\.example"},
    {"name": "off", "enabled": False, "field": "subject", "pattern": "."},
    {"name": "quoted", "enabled": "true", "field": "subject", "pattern": "."},
    {"name": "broken", "field": "subject", "pattern": "("},
    {"name": "empty", "field": "subject", "pattern": ""},
    {"name": "nofield", "field": "cc", "pattern": "."},
    "not a rule",
    {"name": "link", "field": "body", "pattern": "evil\\.example/track"},
]


def corpus():
    senders = ["Shop <a@shop.example>", "A <a@gone-away.example>", "a@made-up.invalid", "X <x@nodots>", "B <b@a.b.c.d.example.com>",
               "bad <good.com>; b@c d>", "", "=?UTF-8?B?aGVsbG8?= <c@shop.example>", '"a@gone-x.example" <d@shop.example>', "e@Gone-Case.EXAMPLE",
               "f@mail.gone-uk.co.uk", "g@com.cn"]
    subjects = ["Hello", "A FREE big prize", "You've won", "=?utf-8?B?RnJlZSBwcml6ZQ==?=", "=?utf-8?B?broken"]
    found = [pretend.message(a, b) for a, b in itertools.product(senders, subjects)]
    for body in ("Your bitcoin\r\nwallet", "bitcoin&nbsp;wallet", "http://EVIL.example/track?1", "é你 nothing"):
        found.append(pretend.message(body=body))
        html = base64.encodebytes(f"<p>{body}</p>".encode()).decode().replace("\n", "\r\n")
        for end in ("--b--", "", "--c--"):
            found.append((f'From: h@shop.example\r\nSubject: parts\r\nContent-Type: multipart/alternative; boundary="b"\r\n\r\n--b\r\nContent-Type: '
                          f"text/plain\r\n\r\ndecoy\r\n--b\r\nContent-Type: text/html; charset=x-odd\r\nContent-Transfer-Encoding: base64\r\n\r\n{html}{end}").encode())
        found.append(f"From: i@shop.example\r\nContent-Type: multipart/mixed\r\n\r\n{body}".encode())
    found += [pretend.message(to="Me <OLD-alias@yours.example>"), b"", b"\r\n\r\n", b"no headers at all", b"From: j@shop.example\r\nSubject: \xff\xfe won\r\n\r\n\xff",
              b"From: k@shop.example\r\nContent-Type: text/plain; charset=unknown-8bit\r\n\r\nbitcoin wallet \xe9"]
    return found


class SameAs116(pretend.Case):
    def old_run(self, spam, config):
        folder = tempfile.mkdtemp(prefix="spam-sieve-1.1.6-")
        self.addCleanup(shutil.rmtree, folder)
        for name in OLD:
            got = subprocess.run(["git", "-C", pretend.SOURCE, "show", "v1.1.6:" + name], capture_output=True)
            if got.returncode:
                raise unittest.SkipTest("1.1.6 isn't in this copy's git history")
            open(os.path.join(folder, name), "wb").write(got.stdout)
        json.dump(config, open(os.path.join(folder, "config.json"), "w"))
        open(os.path.join(folder, "driver.py"), "w").write(DRIVER)
        server = self.server("gmail", spam)
        server.chatty = False
        done = subprocess.run([sys.executable, "-B", "driver.py", str(server.server_address[1]), server.password, os.path.join(pretend.SOURCE, "tests", "stand_ins")], cwd=folder, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        log = os.path.join(folder, "log.jsonl")
        return server, [json.loads(line) for line in open(log)] if os.path.exists(log) else []

    def test_same_decisions(self):
        spam = corpus()
        for forever in (False, True):
            config = {"spam_domain_perm_delete": forever, "rules": RULES}
            old, old_log = self.old_run(spam, config)
            new = self.server("gmail", spam)
            original = list(new.folders[new.spam])
            self.config(RULES, kinds=["gmail"], spam_domain_perm_delete=forever)
            before = len(self.records())
            self.assertTrue(sweep.run())
            # 3.0 intentionally protects malformed and empty From headers, even
            # when a subject would have matched in 1.1.6. Keep all other comparisons.
            protected = {m.uid for m, raw in zip(original, spam)
                         if b"From: bad <good.com>;" in raw or b"From: \r\n" in raw}
            self.assertEqual(len(protected), 10)
            self.assertTrue(protected.issubset({m.uid for m in new.folders[new.spam]}))
            old_log = [r for r in old_log if int(r["uid"]) not in protected]
            new_log = self.records()[before:]
            self.assertEqual([(r["uid"], r["matched_rule"]) for r in old_log],
                             [(r["uid"], r["matched_rule"]) for r in new_log])
            for was, now in zip(old_log, new_log):
                if now["check"] == "domain":
                    self.assertTrue({"subject", "from"}.isdisjoint(now))
                else:
                    self.assertEqual((was["from"], was["subject"]), (now["from"], now["subject"]))
            self.assertEqual([m.raw for m in old.folders[old.spam] if m.uid not in protected],
                             [m.raw for m in new.folders[new.spam] if m.uid not in protected])
            for was, now in zip(old_log, new_log):
                self.assertEqual(now["deletion_type"], was["deletion_type"] if was["matched_rule"] == "Spam Domain" and "@nodots" not in was["from"] else "trash")
            caught = {r["matched_rule"] for r in old_log}
            self.assertEqual(caught, {"prize", "forever", "deep", "alias", "link", "Spam Domain"})
            sys.__stderr__.write(f"\n{len(spam)} messages: {len(old_log)} common catches, {len(protected)} protected header cases\n")
