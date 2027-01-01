# Change log: v3.1.0 (2027-01-01) Verify alternative conditions and exceptions.
"""The control panel, started as it really is, on pretend mail."""
import http.client
import json
from pathlib import Path
import os
import re
import stat
import subprocess
import sys
import threading
import time
from unittest import mock

from tests import pretend
from tests.pretend import PASSWORDS, PLACE, SOURCE, message, rule
import common
import panel
import sweeper

PRIZE = rule("Prize", "subject", "prize", list_in_digest=False)
GONE = "X <a@gone-away.example>"
HOSTILE = "<img src=x onerror=alert(1)>"
NEW = {"name": "Shop", "on": True, "listed": True, "all": [{"field": "from", "match": "contains", "pattern": "@shop.example"}], "except": []}


class Panel(pretend.Case):
    def open(self, spam=None, passwords=None, sweep=False, **config):
        spam = [message(subject="prize 1"), message(GONE, "Nowhere"), message(subject=HOSTILE)] if spam is None else spam
        self.server("gmail", spam), self.server("icloud", spam)
        if config.pop("write", True):
            self.config([PRIZE], **config)
        with open(os.path.join(PLACE, "pretend-keychain.json"), "w") as f:
            json.dump(PASSWORDS if passwords is None else passwords, f)
        env = mock.patch.dict(os.environ, SIEVE_PLACE=PLACE, PYTHONPATH=os.path.join(SOURCE, "tests", "stand_ins"),
                              SIEVE_PORTS=json.dumps({k: s.server_address[1] for k, s in self.servers.items()}))
        env.start()
        self.addCleanup(env.stop)
        address = panel.start()
        self.addCleanup(panel.stop)
        self.port, self.key = re.fullmatch(r"http://127\.0\.0\.1:(\d+)/#(.+)", address).groups()
        self.session = self.ask("open", {"key": self.key, "sweep": sweep})[1]["session"]

    def raw(self, method, path, body=None, headers=None):
        link = http.client.HTTPConnection("127.0.0.1", int(self.port), timeout=30)
        self.addCleanup(link.close)
        link.request(method, path, body, headers or {})
        reply = link.getresponse()
        return reply.status, reply.read(), reply.headers

    def ask(self, name, asked=None, **headers):
        given = {"Content-Type": "application/json", "X-Session": getattr(self, "session", ""), **{k.replace("_", "-"): v for k, v in headers.items()}}
        code, body, _ = self.raw("POST", "/api/" + name, json.dumps(asked or {}), given)
        return code, json.loads(body)

    def state(self):
        code, answer = self.ask("state")
        self.assertEqual(code, 200, answer)
        return answer["state"]

    def until(self, ready):
        end = time.time() + 30
        while time.time() < end:
            state = self.state()
            if ready(state):
                return state
            time.sleep(0.05)
        self.fail("Waited too long")

    def read(self):
        return self.until(lambda s: s["left"]["read"] and not s["left"]["reading"])

    def ran(self, what):
        before = (self.state()["finished"] or {"n": 0})["n"]
        self.assertEqual(self.ask("run", {"what": what})[0], 200)
        return self.until(lambda s: s["finished"] and s["finished"]["n"] > before)

    def refused(self, name, asked, words):
        before = self.saved_config()
        code, answer = self.ask(name, asked)
        self.assertEqual(code, 409, answer)
        self.assertIn(words, answer["problem"])
        self.assertEqual(self.saved_config(), before)

    def test_nothing_real_can_be_reached(self):
        self.open()
        tries = ("import smtplib; smtplib.SMTP_SSL('smtp.gmail.example', 465)._x", "import socket; socket.create_connection(('192.0.2.1', 25), 2)",
                 "import socket; socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b'x', ('192.0.2.1', 53))")
        for code, words in zip(tries, ("has no attribute '_x'", "tried to reach 192.0.2.1", "tried to reach 192.0.2.1")):
            done = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True)
            self.assertIn(words, done.stderr)

    # ---- who may ask

    def test_only_its_own_page_may_ask(self):
        self.open()
        here = f"127.0.0.1:{self.port}"
        self.assertEqual(self.ask("open", {"key": self.key})[0], 401)  # the key works once
        for session in ("", "x", self.key):
            self.assertEqual(self.ask("state", X_Session=session)[0], 401)
        for headers in ({"Host": "evil.example"}, {"Host": f"localhost:{self.port}"}, {"Origin": "https://evil.example"}, {"Origin": "null"},
                        {"Sec_Fetch_Site": "cross-site"}, {"Content_Type": "text/plain"}):
            self.assertEqual(self.ask("state", **headers)[0], 403, headers)
        self.assertEqual(self.ask("state", Origin="http://" + here)[0], 200)
        self.assertEqual(self.ask("stop", {"owner": "x"})[0], 404)
        for path in ("/config.json", "/../config.json", "/web/panel.js", "/panel.json", "/?x"):
            self.assertEqual(self.raw("GET", path)[0], 404, path)
        self.assertEqual(self.raw("GET", "/", headers={"Host": "evil.example"})[0], 403)
        for body, size in ((b"[]", "2"), (b"{", "1"), (b"{}", "-1"), (b"{}", "999999999"), (b"{}", "x")):
            code = self.raw("POST", "/api/state", body, {"Content-Type": "application/json", "X-Session": self.session, "Content-Length": size})[0]
            self.assertEqual(code, 400, (body, size))
        for path in panel.FILES:
            code, _, headers = self.raw("GET", path)
            self.assertEqual(code, 200)
            self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
            self.assertNotIn("unsafe", headers["Content-Security-Policy"])
        self.assertEqual(stat.S_IMODE(os.stat(panel.ABOUT_PATH).st_mode), 0o600)

    def test_release_documentation(self):
        root = Path(SOURCE)
        readme = (root / "README.md").read_text()
        self.assertEqual(readme.splitlines()[2:5], [
            f"**Current version {common.PROJECT_VERSION}**", "", "[View changelog](CHANGELOG.md)"])
        self.assertEqual(re.search(r"^## \[([^]]+)\]", (root / "CHANGELOG.md").read_text(), re.M)[1],
                         common.PROJECT_VERSION)
        for image in re.findall(r"!\[[^]]+\]\((images/[^)]+)\)", readme):
            self.assertTrue((root / image).is_file(), image)

    def test_version_on_the_page(self):
        self.open()
        page = self.raw("GET", "/")[1].decode()
        self.assertIn(f'href="https://github.com/CyberAdvisor/MySpamSieve#readme" target="_blank" rel="noopener noreferrer" title="Open the README">v{common.PROJECT_VERSION}</a>', page)
        self.assertNotIn("{VERSION}", page)

    def test_opening_again_replaces_it(self):
        self.open()
        old, session = self.port, self.session
        address = panel.start()
        self.port = old
        with self.assertRaises(OSError):
            self.ask("state")
        self.port = re.search(r":(\d+)/", address).group(1)
        self.assertEqual(self.ask("state", X_Session=session)[0], 401)
        panel.stop()
        end = time.time() + 10
        while os.path.exists(panel.ABOUT_PATH) and time.time() < end:
            time.sleep(0.05)
        self.assertFalse(os.path.exists(panel.ABOUT_PATH))

    def test_it_stops_once_the_page_is_closed(self):
        server = panel.Panel(["a", "b"])
        self.addCleanup(server.server_close)
        going = threading.Thread(target=server.serve_forever)
        going.start()
        with mock.patch.object(panel, "IDLE", 2):
            watch = threading.Thread(target=server.watch)
            watch.start()
            server.used = time.monotonic() + 1  # a page checked in
            going.join(1.5)
            self.assertTrue(going.is_alive())
            going.join(10)
        self.assertFalse(going.is_alive())

    def test_no_password_reaches_the_page(self):
        self.open()
        self.read()
        text = json.dumps(self.state())
        for password in PASSWORDS.values():
            self.assertNotIn(password, text)

    # ---- sweeping and the digest

    def test_sweep_and_digest_by_hand(self):
        self.open(spam_domain_perm_delete=True)
        state = self.ran("sweep")
        self.assertEqual((state["finished"]["ok"], state["finished"]["text"]), (True, "Sweep finished: 4 messages deleted."))
        self.assertEqual({g["why"]: (g["count"], g["note"], len(g["mail"])) for g in state["deleted"]},
                         {"Your rule: Prize": (2, "", 0), "The sender's domain doesn't exist": (2, "2 deleted permanently", 0)})
        self.assertNotIn("Nowhere", json.dumps(state["deleted"]))
        self.assertNotIn("prize 1", json.dumps(state["deleted"]))
        state = self.read()
        self.assertEqual([f["total"] for f in state["left"]["folders"]], [1, 1])
        self.assertEqual(state["left"]["folders"][0]["mail"][0]["subject"], HOSTILE)
        state = self.ran("digest")
        self.assertEqual(state["finished"]["text"], "Digest sent.")
        self.assertEqual(state["deleted"], [])
        self.assertIn("Prize: 2\n", open(os.path.join(PLACE, "pretend-sent.txt")).read())
        self.assertIsNone(state["daily"])

    def test_a_sweep_is_settling_until_whats_left_is_read(self):
        self.open()
        self.read()
        self.assertFalse(self.state()["settling"])
        send = pretend._Handler.send
        slow = mock.patch.object(pretend._Handler, "send", lambda h, data: (time.sleep(0.02), send(h, data)))  # so the reading can be seen
        slow.start()
        self.addCleanup(slow.stop)
        self.assertEqual(self.ask("run", {"what": "sweep"})[0], 200)
        seen = []
        self.until(lambda s: seen.append(s) or not (s["running"] or s["settling"]))
        self.assertTrue(any(s["settling"] for s in seen))
        self.assertEqual([f["total"] for f in seen[-1]["left"]["folders"]], [1, 1])  # never the list from before the sweep
        self.assertFalse(self.ran("digest")["settling"])

    def settled(self):
        return self.until(lambda s: not s["running"] and not s["settling"] and s["left"]["read"] and not s["left"]["reading"])

    def test_opening_it_sweeps_once(self):
        self.open(sweep=True)
        state = self.state()
        self.assertTrue(state["running"] == "sweep" or state["finished"])
        state = self.settled()
        self.assertEqual(state["finished"], {"n": 1, "ok": True, "text": "Sweep finished: 4 messages deleted."})
        self.assertEqual([f["total"] for f in state["left"]["folders"]], [1, 1])
        self.assertEqual(self.ask("open", {"key": self.key, "sweep": True})[0], 401)  # the page reloaded, or the address used again
        self.assertEqual(self.settled()["finished"]["n"], 1)

    def test_opening_it_with_nothing_to_sweep(self):
        off = {k: {"address": f"me@{k}.example", "enabled": False} for k in ("gmail", "icloud")}
        for accounts in ({}, off):
            self.open(sweep=True, accounts=accounts)
            state = self.settled()
            self.assertEqual((state["finished"], state["deleted"], state["problems"]), (None, [], []))
            self.assertTrue(all(len(s.folders[s.spam]) == 3 for s in self.servers.values()))

    def test_opening_it_with_settings_that_cant_be_read(self):
        with open(common.CONFIG_PATH, "w") as f:
            f.write("{oops")
        self.open(sweep=True, write=False)
        code, answer = self.ask("state")
        self.assertEqual((code, answer["unreadable"]), (409, True))
        self.assertTrue(all(len(s.folders[s.spam]) == 3 for s in self.servers.values()))

    def test_opening_it_during_another_run(self):
        with common.one_run_at_a_time():
            self.open(sweep=True)
            state = self.settled()
            self.assertEqual(state["finished"], {"n": 1, "ok": True, "text": common.ALREADY_RUNNING})
            self.assertFalse(self.ran("sweep")["finished"]["ok"])  # asked for by hand, so it's an error
        self.assertEqual(state["problems"], [])
        self.assertTrue(all(len(s.folders[s.spam]) == 3 for s in self.servers.values()))

    def test_home_lists_what_the_digest_would(self):
        self.open()
        self.ran("sweep")
        state = self.read()
        shown = lambda s: {g["why"]: (g["count"], [m["subject"] for m in g["mail"]]) for g in s["deleted"] if g["mail"] or "rule" in g["why"]}
        self.assertEqual(shown(state), {"Your rule: Prize": (2, [])})
        mark = state["left"]["folders"][0]["mail"][0]["id"]
        self.assertEqual(self.ask("trash", {"id": mark})[0], 200)
        rule_now = {k: state["rules"][0][k] for k in ("on", "all", "except")}
        for name, listed, mail in (("Prize", True, ["prize 1", "prize 1"]), ("Prize", False, []), ("Renamed", True, ["prize 1", "prize 1"])):
            code, answer = self.ask("rule/save", {"revision": self.state()["revision"], "index": 0, "rule": {**rule_now, "name": name, "listed": listed}})
            self.assertEqual(code, 200, answer)
            self.assertEqual(shown(answer["state"]), {"Your rule: Prize": (2, mail), panel.TRASHED_BY_YOU: (1, [HOSTILE])})

    def test_trouble_is_shown_and_clears_once_fixed(self):
        self.open(passwords={**PASSWORDS, "me@icloud.example": "wrong"})
        state = self.ran("sweep")
        self.assertFalse(state["finished"]["ok"])
        self.assertIn("iCloud", state["finished"]["text"])
        self.assertIn("2 messages deleted", state["finished"]["text"])
        self.assertTrue(state["accounts"][1]["problem"])
        self.assertTrue(state["problems"])
        code, answer = self.ask("account/save", {"kind": "icloud", "address": "me@icloud.example", "password": PASSWORDS["me@icloud.example"]})
        self.assertEqual(code, 200, answer)
        self.assertIsNone(answer["state"]["accounts"][1]["problem"])

    def test_trash_it(self):
        self.open()
        for n, (kind, server) in enumerate(self.servers.items()):
            folder = self.read()["left"]["folders"][n]
            one = folder["mail"][0]
            self.assertEqual(one["subject"], HOSTILE)
            code, answer = self.ask("trash", {"id": one["id"]})
            self.assertEqual((code, answer.get("say")), (200, f"Moved \u201c{HOSTILE}\u201d to Trash."), answer)
            self.assertEqual(answer["state"]["left"]["folders"][n]["total"], 2)
            self.assertNotIn(HOSTILE, [m["subject"] for m in answer["state"]["left"]["folders"][n]["mail"]])
            self.assertEqual((server.subjects(server.spam), server.subjects(server.trash)), (["prize 1", "Nowhere"], [HOSTILE]))
            self.refused("trash", {"id": one["id"]}, "isn't on the list")
        self.assertEqual([(g["why"], g["count"]) for g in self.state()["deleted"]], [("Trashed by you", 2)])
        self.ran("digest")
        self.assertIn(f"Trashed by you: 2\n{'-' * 50}\nFrom: Someone <a@shop.example> | Subject: {HOSTILE}\n", open(os.path.join(PLACE, "pretend-sent.txt")).read())

    def test_trash_it_only_moves_the_message_on_the_page(self):
        self.open()
        ids = [f["mail"][0]["id"] for f in self.read()["left"]["folders"]]
        for (kind, server), mark in zip(self.servers.items(), ids):
            box = server.folders[server.spam]
            raw, box[2].raw = box[2].raw, message(subject="Another message")  # the same number, another message
            self.refused("trash", {"id": mark}, "any more, so nothing was moved")
            self.assertEqual((len(box), server.folders[server.trash]), (3, []))
            box[2].raw = raw
            self.read()
            gone = box.pop(2)
            self.refused("trash", {"id": mark}, "any more, so nothing was moved")
            box.append(gone)
            self.read()
        for mark in (None, "", "gmail-1-1-x", ["x"], {"a": 1}):
            self.refused("trash", {"id": mark}, "isn't on the list")
        with common.one_run_at_a_time():
            self.refused("trash", {"id": ids[0]}, "is running")
        self.assertEqual(self.state()["deleted"], [])

    def test_trash_it_refused_by_the_server(self):
        self.open()
        ids = [f["mail"][0]["id"] for f in self.read()["left"]["folders"]]
        for server, mark, step in zip(self.servers.values(), ids, ("STORE", "COPY")):
            server.fault = (step, "no")
            code, answer = self.ask("trash", {"id": mark})
            self.assertEqual(code, 409, answer)
            server.fault = None
            self.assertEqual(len(server.folders[server.spam]), 3)
        self.assertEqual(self.state()["deleted"], [])

    # ---- rules

    def test_rules(self):
        self.open()
        now = lambda: self.state()["revision"]
        code, answer = self.ask("rule/save", {"rule": NEW, "index": None, "revision": now()})
        self.assertEqual(code, 200, answer)
        self.assertEqual({k: v for k, v in self.saved_config()["rules"][1].items() if k != "id"}, {"name": "Shop", "enabled": True, "list_in_digest": True, "all": NEW["all"]})
        self.assertEqual([r["listed"] for r in answer["state"]["rules"]], [False, True])
        stale = answer["state"]["revision"]
        self.assertEqual(self.ask("rule/move", {"index": 1, "to": 0, "revision": stale})[0], 200)
        self.assertEqual([r["name"] for r in self.saved_config()["rules"]], ["Shop", "Prize"])
        self.refused("rule/delete", {"index": 1, "revision": stale}, "have changed")
        self.ask("rule/switch", {"index": 0, "on": False, "revision": now()})
        self.assertIs(self.saved_config()["rules"][0]["enabled"], False)
        self.refused("rule/move", {"index": 0, "to": -1, "revision": now()}, "can't move")
        for index in (2, -1, True, "0"):
            self.refused("rule/delete", {"index": index, "revision": now()}, "isn't there")
        self.assertEqual(self.ask("rule/delete", {"index": 0, "revision": now()})[0], 200)
        self.assertEqual([r["name"] for r in self.saved_config()["rules"]], ["Prize"])

    def test_any_preview_save_sweep_and_switch_back(self):
        self.open(spam=[message(subject="Offer"), message(subject="Second", body="Reward"),
                        message("Library <events@example.org>", "Offer", "Reward"), message(subject="Other")])
        self.read()
        original = self.saved_config()["rules"][0]
        self.assertEqual(self.state()["rules"][0]["mode"], "all")
        made = {**NEW, "mode": "any", "all": [{"field": "subject", "match": "contains", "pattern": "Offer"},
                                               {"field": "body", "match": "contains", "pattern": "Reward"}],
                "except": [{"field": "from", "match": "address", "pattern": "events@example.org"}]}
        code, result = self.ask("rule/try", {"rule": made})
        self.assertEqual(code, 200, result)
        self.assertEqual((len(result["tried"]["caught"]), result["tried"]["excluded"]), (4, 2))
        self.assertEqual(self.saved_config()["rules"], [original])
        code, result = self.ask("rule/save", {"rule": made, "revision": self.state()["revision"]})
        self.assertEqual(code, 200, result)
        saved = self.saved_config()["rules"][1]
        self.assertEqual(saved["any"], made["all"])
        self.assertNotIn("all", saved)
        self.ran("sweep")
        for server in self.servers.values():
            self.assertCountEqual(server.subjects(server.trash), ["Offer", "Second"])
            self.assertCountEqual(server.subjects(server.spam), ["Offer", "Other"])
        view = self.state()["rules"][1]
        self.assertEqual((view["mode"], view["total"], view["except"]), ("any", 4, made["except"]))
        code, result = self.ask("rule/save", {"rule": {**view, "mode": "all"}, "index": 1,
                                              "revision": self.state()["revision"]})
        self.assertEqual(code, 200, result)
        restored = self.saved_config()["rules"][1]
        self.assertNotIn("any", restored)
        self.assertEqual(restored["all"], made["all"])
        self.assertEqual((restored["id"], restored["total_hits"]), (saved["id"], 4))

    def test_mode_validation_and_catch_all_protection(self):
        self.open()
        address = {"field": "from", "match": "address", "pattern": "sender@example.org"}
        broad = {"field": "subject", "match": "regex", "pattern": ".*"}
        for endpoint in ("rule/save", "rule/try"):
            self.refused(endpoint, {"rule": {**NEW, "mode": "either"}}, "all or any")
            self.refused(endpoint, {"rule": {**NEW, "mode": "any", "all": [address, broad]}}, "every message")
        self.assertIn("all", panel._made_rule({**NEW, "all": [address, broad]}))

    def test_what_a_rule_caught(self):
        self.open()
        revision = self.state()["revision"]
        rule_now = lambda: {k: self.state()["rules"][0][k] for k in ("total", "hit")}
        self.assertEqual(rule_now(), {"total": 0, "hit": None})
        self.ran("sweep")
        self.servers["gmail"].add(self.servers["gmail"].spam, message(subject="prize 9"))
        self.ran("sweep")
        self.assertEqual(rule_now(), {"total": 3, "hit": common.local_date()})
        self.assertEqual(self.state()["revision"], revision)  # a page being edited can still save
        self.assertEqual(self.ask("rule/save", {"rule": NEW, "index": 0, "revision": revision})[0], 200)
        self.assertEqual(rule_now(), {"total": 3, "hit": common.local_date()})

    def test_bad_rules_are_refused(self):
        self.open()
        one = lambda **c: {**NEW, "all": [{"field": "from", "match": "contains", "pattern": "x", **c}]}
        for made, words in (({**NEW, "name": " "}, "a name"), ({**NEW, "name": "PRIZE"}, "already a rule"), ({**NEW, "all": []}, "at least one"),
                            (one(pattern="  "), "is empty"), (one(match="regex", pattern="("), "won't work"), (one(match="regex", pattern=".*"), "every message"),
                            (one(field="cc"), "won't work"), (one(match="like"), "won't work"), (one(pattern="x" * 3000), "too long"), (7, "couldn't be read"),
                            ({**NEW, "except": [{"field": "to", "match": "is", "pattern": ""}]}, "Exception 1 is empty")):
            self.refused("rule/save", {"rule": made, "index": None, "revision": self.state()["revision"]}, words)

    def test_try_it(self):
        self.open()
        self.read()
        code, answer = self.ask("rule/try", {"rule": {**NEW, "except": [{"field": "subject", "match": "contains", "pattern": "PRIZE"}]}})
        self.assertEqual((code, answer["tried"]["total"], [m["subject"] for m in answer["tried"]["caught"]]), (200, 6, [HOSTILE, HOSTILE]))
        self.assertEqual((answer["tried"]["excluded"], answer["tried"]["unknown"]), (2, 0))
        self.assertEqual([len(s.folders[s.spam]) for s in self.servers.values()], [3, 3])

    def test_a_pattern_that_never_finishes(self):
        self.open(spam=[message(subject="a" * 40 + "!")])
        self.read()
        began = time.time()
        self.refused("rule/try", {"rule": {**NEW, "all": [{"field": "subject", "match": "regex", "pattern": "(a+)+$"}]}}, "too long to check")
        self.assertLess(time.time() - began, panel.TRY_SECONDS + 3)

    # ---- accounts and settings

    def test_new_installation(self):
        self.open(write=False, passwords={})
        state = self.read()
        self.assertEqual((state["recipient"], state["forever"], [a["set"] for a in state["accounts"]]), ("", False, [False, False]))
        self.refused("account/switch", {"kind": "gmail", "on": True}, "Set up Gmail first")
        for address, password, words in (("me", "x", "isn't an email"), ("me@gmail.example", "café", "characters"), ("me@gmail.example", "wrong", "app password")):
            self.refused("account/save", {"kind": "gmail", "address": address, "password": password}, words)
        code, answer = self.ask("account/save", {"kind": "gmail", "address": " me@gmail.example ", "password": "abcd abcd abcd abcd"})
        self.assertEqual(code, 200, answer)
        self.assertEqual(self.saved_config(), {"digest_recipient": "me@gmail.example", "spam_domain_perm_delete": False, "rules": [],
                                               "accounts": {"gmail": {"address": "me@gmail.example", "enabled": True}}})
        self.assertEqual(json.load(open(os.path.join(PLACE, "pretend-keychain.json"))), {"me@gmail.example": PASSWORDS["me@gmail.example"]})

    # Change log: v3.0.0 (2026-12-30) Reporting preference and recovery.
    def test_usage_setting(self):
        self.open()
        self.assertTrue(self.state()["usage"])
        for value, expected in [(False, False), (True, True), ("yes", False)]:
            code, response = self.ask("usage", {"on": value})
            self.assertEqual(code, 200)
            self.assertIs(response["state"]["usage"], expected)
            self.assertIs(self.saved_config()["usage_reporting"], expected)
        self.assertEqual(len(self.saved_config()["rules"]), 1)

    def test_settings(self):
        self.open()
        self.refused("recipient", {"address": "nobody"}, "isn't an email")
        for name, asked in (("recipient", {"address": "you@there.example"}), ("forever", {"on": True}), ("account/switch", {"kind": "icloud", "on": False})):
            self.assertEqual(self.ask(name, asked)[0], 200, name)
        saved = self.saved_config()
        self.assertEqual((saved["digest_recipient"], saved["spam_domain_perm_delete"], saved["accounts"]["icloud"]["enabled"]), ("you@there.example", True, False))
        self.ask("forever", {"on": "yes"})
        self.assertIs(self.saved_config()["spam_domain_perm_delete"], False)
        self.assertEqual([f["label"] for f in self.read()["left"]["folders"]], ["Gmail"])

    def test_automatic_sweeping(self):
        self.open()
        auto = self.read()["auto"]
        self.assertEqual((auto["on"], auto["last"], auto["problem"], auto["stopped"]), (False, None, None, False))
        code, answer = self.ask("auto", {"on": True})
        self.addCleanup(lambda: self.config(sweep_automatically=False))
        self.assertEqual((code, answer["state"]["auto"]["on"], answer["state"]["auto"]["stopped"]), (200, True, False), answer)
        totals = lambda s: [f["total"] for f in s["left"]["folders"]]
        state = self.until(lambda s: s["auto"]["last"] and totals(s) == [1, 1] and not s["left"]["reading"])  # it swept, and the page caught up
        self.assertIsNone(state["finished"])
        self.until(lambda s: [(w["folder"], w["mode"]) for w in s["auto"]["watched"]] == [(f, "Real-time") for f in ("Gmail Spam", "iCloud Junk")])
        code, answer = self.ask("auto", {"on": "yes"})
        self.assertEqual((code, answer["state"]["auto"]["on"]), (200, False))
        end = time.time() + 10
        while sweeper.running() and time.time() < end:
            time.sleep(0.05)
        self.config([PRIZE], sweep_automatically=True)  # as after the Mac restarts
        self.assertTrue(self.state()["auto"]["stopped"])
        self.config([PRIZE], sweep_automatically="yes")
        self.assertIn("couldn't be understood", self.state()["auto"]["problem"])

    def test_moving_from_1x(self):
        with open(common.CREDENTIALS_PATH, "w") as f:
            json.dump({"email": "me@gmail.example", "app_password": "abcd abcd abcd abcd"}, f)
        with open(common.CONFIG_PATH, "w") as f:
            json.dump({"digest_recipient": "me@gmail.example", "rules": [PRIZE, "junk"]}, f)
        self.open(write=False, passwords={})
        state = self.state()
        self.assertEqual((state["accounts"][0]["old"], state["oldFile"], state["rules"][1]["broken"]), (True, False, True))
        self.refused("old-file", {}, "Verify the original Gmail")
        code, answer = self.ask("account/save", {"kind": "gmail", "address": "me@gmail.example", "password": ""})
        self.assertEqual((code, answer["state"]["oldFile"], answer["state"]["accounts"][0]["old"]), (200, True, False), answer)
        self.refused("old-file", {}, "confirm removal")
        self.assertTrue(os.path.exists(common.CREDENTIALS_PATH))
        self.assertEqual(self.ask("old-file", {"confirm": True})[0], 200)
        self.assertFalse(os.path.exists(common.CREDENTIALS_PATH))

    def test_settings_that_have_gone(self):
        self.open()
        self.ran("sweep")
        os.remove(common.CONFIG_PATH)
        address = panel.start()  # opened again
        self.port, key = re.fullmatch(r"http://127\.0\.0\.1:(\d+)/#(.+)", address).groups()
        self.session = self.ask("open", {"key": key})[1]["session"]
        code, answer = self.ask("state")
        self.assertEqual((code, answer["unreadable"], answer["spare"]), (409, True, True))
        self.assertEqual(self.ask("restore")[0], 200)
        self.assertEqual([r["name"] for r in self.saved_config()["rules"]], ["Prize"])

    def test_settings_that_cant_be_read(self):
        self.open()
        self.ran("sweep")
        self.refused("restore", {}, "can be read again")
        good = self.saved_config()
        with open(common.CONFIG_PATH, "w") as f:
            f.write('{"rules": [')
        code, answer = self.ask("state")
        self.assertEqual((code, answer["unreadable"], answer["spare"]), (409, True, True))
        self.assertEqual(self.ask("restore")[0], 200)
        self.assertEqual(self.saved_config()["rules"][0]["name"], good["rules"][0]["name"])
        self.assertIs(self.saved_config()["usage_reporting"], False)
        self.assertEqual(next(Path(PLACE).glob("config.broken-*.json")).read_text(), '{"rules": [')
