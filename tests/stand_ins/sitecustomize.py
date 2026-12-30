"""Python loads this by itself in the programs test_panel.py starts, as it's on
their PYTHONPATH. It swaps real mail, Keychain and DNS for pretend ones."""
import imaplib
import json
import os
import smtplib
import sys

import only_this_mac  # noqa: F401  first, so nothing real can be reached

PLACE = os.environ["SIEVE_PLACE"]
sys.path.insert(0, PLACE)
import domain_check  # noqa: E402
import keychain  # noqa: E402
import mailbox_io  # noqa: E402
import sweeper  # noqa: E402

SAVED = os.path.join(PLACE, "pretend-keychain.json")
SENT = os.path.join(PLACE, "pretend-sent.txt")


class Plain(mailbox_io.Guarded, imaplib.IMAP4):
    pass


class WaitingPlain(mailbox_io.Patient, Plain):
    pass


def _saved():
    with open(SAVED) as f:
        return json.load(f)


def _save(address, password):
    with open(SAVED) as f:
        now = json.load(f)
    with open(SAVED, "w") as f:
        json.dump({**now, address: password}, f)


class Smtp:
    def __init__(self, *_, **__):
        pass

    def starttls(self, **_):
        pass

    def login(self, address, password):
        assert password in (_saved().get(address), "abcdabcdabcdabcd")  # the second is for one still in credentials.json

    def send_message(self, mail):
        with open(SENT, "a") as f:
            f.write(mail["To"] + "\n" + mail.get_content())

    def close(self):
        pass


mailbox_io.connect = lambda kind, waiting=False: (WaitingPlain if waiting else Plain)("127.0.0.1", json.loads(os.environ["SIEVE_PORTS"])[kind])
mailbox_io.TRASH_WAITS = (0, 0.01)
keychain.read = lambda address: _saved().get(address)
keychain.save = _save
# Not digest.connect: a program started as digest.py isn't the module called digest.
smtplib.SMTP = smtplib.SMTP_SSL = Smtp
domain_check.query_rcode = lambda server, name: 3 if name.startswith("gone-") else 0
domain_check.system_nameservers = lambda: ["127.0.0.1"]
sweeper.FALLBACK = 0.5
sweeper.LOOK, sweeper.SETTLE, sweeper.GAP, sweeper.RETRY, mailbox_io.WAIT_STEP = 0.2, 0.1, 0.2, 0.3, 0.1
