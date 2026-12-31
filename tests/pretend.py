"""Pretend mail servers for the tests. They copy the ways the real Gmail and
iCloud were seen to behave. No test contacts a real account, the Keychain or
DNS, and all run on a copy of the program in a temporary folder, so the real
settings and logs are never touched."""
# Change log: v3.0.0 (2026-12-31) Simulate Trash numbering and copy receipts.
import atexit
import contextlib
import glob
import imaplib
import io
import json
import os
import re
import select
import shutil
import socketserver
import sys
import tempfile
import threading
import unittest
from unittest import mock

from tests.stand_ins import only_this_mac  # noqa: F401  first, so nothing real can be reached

SOURCE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLACE = tempfile.mkdtemp(prefix="spam-sieve-tests-")
atexit.register(shutil.rmtree, PLACE, ignore_errors=True)
for _name in glob.glob(os.path.join(SOURCE, "*.py")) + [os.path.join(SOURCE, "VERSION")]:
    shutil.copy(_name, PLACE)
shutil.copytree(os.path.join(SOURCE, "web"), os.path.join(PLACE, "web"))
sys.path.insert(0, PLACE)
sys.dont_write_bytecode = True

import accounts  # noqa: E402
import common  # noqa: E402
import digest  # noqa: E402
import domain_check  # noqa: E402
import keychain  # noqa: E402
import mailbox_io  # noqa: E402

assert common.BASE_DIR == os.path.realpath(PLACE) or common.BASE_DIR == PLACE
PASSWORDS = {"me@gmail.example": "abcdabcdabcdabcd", "me@icloud.example": "abcd-efgh-ijkl-mnop"}
KEEP = {os.path.basename(p) for p in glob.glob(os.path.join(PLACE, "*"))}


def message(sender="Someone <a@shop.example>", subject="Hello", body="Plain text", to="me@icloud.example", extra=""):
    return (f"Received: from sender.example\r\nFrom: {sender}\r\nTo: {to}\r\nSubject: {subject}\r\n{extra}"
            f"Content-Type: text/plain; charset=utf-8\r\n\r\n{body}\r\n").encode("utf-8")


class Msg:
    def __init__(self, uid, raw, flags=()):
        self.uid, self.raw, self.flags = uid, raw, set(flags)


class MailServer(socketserver.ThreadingTCPServer):
    """One account. It really does delete and move when told to, so a test
    that finds everything unchanged means something.

    fault = (pattern, how): the first command that matches goes wrong.
    "no": refused. "before"/"after": the connection drops before or after it
    takes effect. Set `always` for every match, not only the first."""
    allow_reuse_address = daemon_threads = True

    def __init__(self, kind, spam=()):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.kind, self.log, self.fault, self.always = kind, [], None, False
        self.password = PASSWORDS["me@gmail.example" if kind == "gmail" else "me@icloud.example"]
        self.login, self.refusal = None, "[AUTHENTICATIONFAILED] bad login"
        self.tell_next, self.trash_validity = False, None
        self.validity, self.next, self.able = 7, 100, b" UIDPLUS IDLE" if kind == "icloud" else b" UIDPLUS IDLE MOVE X-GM-EXT-1"
        self.waiting, self.mute, self.hang_up = 0, False, 0  # connections in IDLE; says nothing in it; a new number drops them
        self.says_copyuid, self.spoil, self.lose_copies, self.chatty = True, None, False, True
        self.spam, self.trash = ("[Gmail]/Spam", "[Gmail]/Trash") if kind == "gmail" else ("Junk", "Deleted Messages")
        self.marks = {"INBOX": "", self.spam: "\\Junk" if kind == "gmail" else "", self.trash: "\\Trash"}
        self.folders = {name: [] for name in self.marks}
        self.add("INBOX", message(subject="An Inbox message"))
        for raw in spam:
            self.add(self.spam, raw)
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()

    def add(self, folder, raw, flags=()):
        self.next += 3
        self.folders[folder].append(Msg(self.next, raw, flags))
        return self.next

    def subjects(self, folder):
        return [re.search(rb"Subject: ([^\r]*)", m.raw).group(1).decode() for m in self.folders.get(folder, [])]

    def handle_error(self, *_):
        pass


class _Handler(socketserver.StreamRequestHandler):
    def send(self, data):
        self.wfile.write(data + b"\r\n")

    def handle(self):
        self.box, self.look, self.known = None, True, False
        with contextlib.suppress(OSError, ValueError):
            self.send(b"* OK hello")
            for line in self.rfile:
                tag, _, rest = line.strip().decode("utf-8").partition(" ")
                name, s, how = rest.split(" ")[0].upper(), self.server, None
                s.log.append("LOGIN" if name == "LOGIN" else rest)
                if s.fault and re.search(s.fault[0], rest):
                    how = s.fault[1]
                    if not s.always:
                        s.fault = None
                if how == "before":
                    return
                if how == "no":
                    self.send(f"{tag} NO refused".encode())
                    continue
                out = []
                words = [re.sub(r"\\(.)", r"\1", q) if q or not w else w
                         for q, w in re.findall(r'"((?:[^"\\]|\\.)*)"|(\([^)]*\)|[^\s"]+)', rest)]
                result = self.run(name, words, rest, out) or "OK done"
                if how == "after":
                    return
                for o in out:
                    self.send(o)
                self.send(f"{tag} {result}".encode())
                if name == "LOGOUT":
                    return

    def idle(self):
        s, there = self.server, {m.uid for m in self.server.folders[self.box]}
        self.send(b"+ idling")
        s.waiting, dropped = s.waiting + 1, s.hang_up
        try:
            while not select.select([self.connection], [], [], 0.02)[0]:
                if s.hang_up != dropped:
                    raise OSError("dropped")
                now = {m.uid for m in s.folders[self.box]}
                if now != there and not s.mute:
                    self.send(b"* OK Still here")
                    for _ in there - now:
                        self.send(b"* 1 EXPUNGE")
                    self.send(b"* %d EXISTS" % len(now))
                    there = now
            return "OK done" if self.rfile.readline().strip() == b"DONE" else "BAD"
        finally:
            s.waiting -= 1

    def expunge(self, only=None):
        s = self.server
        s.folders[self.box] = [m for m in s.folders[self.box] if "\\Deleted" not in m.flags or (only and m.uid != only)]

    def run(self, name, w, rest, out):
        s = self.server
        if name == "LOGIN":
            if w[2] != s.password or (s.login and w[1] != s.login):
                return "NO " + s.refusal
            self.known = True
        elif name == "CAPABILITY":  # as the real ones: what matters is only said after the sign-in
            out.append(b"* CAPABILITY IMAP4rev1" + (s.able if self.known else b""))
        elif name == "LIST":
            for n in s.folders:
                out.append(f'* LIST ({s.marks[n] or chr(92) + "HasNoChildren"}) "/" "{n}"'.encode())
        elif name in ("SELECT", "EXAMINE"):
            if w[1] not in s.folders:
                return "NO no such folder"
            self.box, self.look = w[1], name == "EXAMINE"
            validity = s.trash_validity if self.box == s.trash and s.trash_validity else s.validity
            out += [b"* %d EXISTS" % len(s.folders[self.box]), b"* OK [UIDVALIDITY %d] ok" % validity]
            if s.tell_next:
                out.append(b"* OK [UIDNEXT %d] ok" % (s.next + 3))
        elif name == "IDLE":
            return self.idle()
        elif name in ("CLOSE", "EXPUNGE"):
            if not self.look:
                self.expunge()
        elif name == "UID":
            what, box = w[1].upper(), s.folders[self.box]
            if what == "SEARCH":
                if w[2] == "UID":
                    box = [m for m in box if str(m.uid) == w[3]]
                if box or s.kind == "gmail":  # iCloud sends nothing at all when nothing is found
                    out.append(b"* SEARCH" + b"".join(b" %d" % m.uid for m in box))
                return
            hit = [m for m in box if str(m.uid) == w[2]]
            if what == "FETCH":
                if s.chatty:
                    out.append(b"* 98 FETCH (UID 1 FLAGS (\\Seen))")  # news of another message, which may come at any time
                for m in hit:
                    if "BODY[" in rest and not self.look:
                        m.flags.add("\\Seen")
                    uid = b"UID %d" % m.uid
                    out.append(b"* %d FETCH (%sBODY[] {%d}\r\n" % (box.index(m) + 1, uid + b" " if s.kind == "gmail" else b"", len(m.raw))
                               + m.raw + (b")" if s.kind == "gmail" else b" " + uid + b")"))
                return
            if self.look and what != "COPY":
                return "NO read-only"
            for m in hit:
                if what == "COPY":
                    if s.lose_copies:
                        return "OK done"
                    raw = m.raw + b"\r\n"  # what iCloud was seen to do
                    new = s.add(w[3], s.spoil(raw) if s.spoil else raw, m.flags)
                    return f"OK [COPYUID {s.trash_validity or s.validity} {m.uid} {new}] done" if s.says_copyuid else "OK done"
                if what == "STORE" and "X-GM-LABELS" in w[3]:
                    if s.kind != "gmail":
                        return "BAD unknown"
                    out.append(b"* %d FETCH (UID %d X-GM-LABELS (\\Trash))" % (box.index(m) + 1, m.uid))
                    if w[3][0] == "-":
                        box.remove(m)
                        s.add(s.trash, m.raw, m.flags)
                elif what == "STORE":
                    marks = set(w[4].strip("()").split())
                    m.flags = m.flags | marks if w[3][0] == "+" else m.flags - marks
                elif what == "EXPUNGE":
                    if "\\Deleted" in m.flags:
                        out.append(b"* %d EXPUNGE" % (box.index(m) + 1))
                    self.expunge(m.uid)
        elif name not in ("LOGOUT", "NOOP"):
            return "BAD unknown"


class Plain(mailbox_io.Guarded, imaplib.IMAP4):
    """The program's own guarded connection, without encryption."""


class WaitingPlain(mailbox_io.Patient, Plain):
    pass


class Post:
    """Where the digest goes instead of a real sending server."""

    def __init__(self):
        self.sent, self.refuse, self.fail = [], {}, None

    def connect(self, kind):
        post = self

        class Link:
            def login(self, address, password):
                if kind in post.refuse:
                    raise post.refuse[kind]
                if PASSWORDS.get(address) != password:
                    raise digest.smtplib.SMTPAuthenticationError(535, b"no")

            def send_message(self, mail):
                if post.fail:
                    raise post.fail
                post.sent.append((kind, mail))

            def close(self):
                pass
        return Link()


def rcode(_server, name):
    """Pretend DNS: anything ending .invalid or starting gone- doesn't exist."""
    return 3 if name.endswith(".invalid") or name.startswith("gone-") else 0


class Case(unittest.TestCase):
    dns = staticmethod(rcode)

    def setUp(self):
        for name in os.listdir(PLACE):
            if name not in KEEP and not name.startswith("errors.log"):
                path = os.path.join(PLACE, name)
                shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
        open(common.ERROR_LOG_PATH, "w").close()
        self.servers, self.saved, self.post = {}, dict(PASSWORDS), Post()
        domain_check._domain_status_cache.clear()
        domain_check._dns_state.update(off_reason=None, inconclusive_in_a_row=0)
        for target, name, value in (
                (mailbox_io, "connect", lambda kind, waiting=False: (WaitingPlain if waiting else Plain)("127.0.0.1", self.servers[kind].server_address[1])),
                (mailbox_io, "TRASH_WAITS", (0, 0.01)),
                (keychain, "read", lambda address: self.saved.get(address)),
                (digest, "connect", self.post.connect),
                (domain_check, "query_rcode", lambda server, name: self.dns(server, name)),
                (domain_check, "system_nameservers", lambda: ["127.0.0.1"])):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.said = io.StringIO()
        for stream in (contextlib.redirect_stdout(self.said), contextlib.redirect_stderr(self.said)):
            stream.__enter__()
            self.addCleanup(stream.__exit__, None, None, None)

    def server(self, kind, spam=()):
        self.servers[kind] = server = MailServer(kind, spam)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def config(self, rules=(), kinds=None, **more):
        address = {"gmail": "me@gmail.example", "icloud": "me@icloud.example"}
        value = {"digest_recipient": "me@gmail.example", "rules": list(rules),
                 "accounts": {k: {"address": address[k], "enabled": True} for k in (kinds or self.servers)}, **more}
        with open(common.CONFIG_PATH, "w") as f:
            json.dump(value, f)
        return value

    def saved_config(self):
        with open(common.CONFIG_PATH) as f:
            return json.load(f)

    def records(self):
        return common.read_log_entries()[0]

    def problems(self):
        return "\n".join(common.read_error_log())


def rule(name, field, pattern, match="contains", **more):
    return {"name": name, "enabled": True, "field": field, "match": match, "pattern": pattern, **more}


__all__ = ["accounts"]
