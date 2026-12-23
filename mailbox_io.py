"""
Talking to Gmail and iCloud: reading Spam, and deleting one message from it.

Nothing else in My Spam Sieve changes mail. Every command passes through
_command() below, which refuses anything that isn't on its list before it's
sent. A connection can only look unless it's opened with may_delete=True, and
then can only act on one message at a time, in Spam.

Gmail: Trash is a label, so a message moves by changing its labels.
iCloud: there's no "move". The message is marked as read, so that its copy will
be too, and copied to Trash. The copy is read back and compared, and only then
is that one message removed from Junk.

CLOSE is never sent: it would remove every message in the folder that any mail
app had marked as deleted.

Version: 2.0.7

Change log:
  - v2.0.7 (2026-12-22): iCloud mail is marked as read when it's moved to Trash.
  - v2.0.0 (2026-12-17): New file. Finding Spam and deleting from Gmail moved here from
    common.py. Added iCloud. The folder is no longer closed with CLOSE, which
    could remove messages that 1.x hadn't chosen.
"""
import contextlib
import hashlib
import imaplib
import re
import socket
import ssl
import time
from typing import Optional

import accounts
from accounts import LABELS, PASSWORD_PAGES, Account
from common import UserFacingError

HOSTS = {"gmail": "imap.gmail.com", "icloud": "imap.mail.me.com"}
TIMEOUT = 60
WHOLE = "(UID BODY.PEEK[])"  # PEEK: reading doesn't mark mail as read
DELETED = "(\\Deleted)"
SEEN = "(\\Seen)"
TRASH_WAITS = (0, 1, 3)  # seconds before each look for a copy in Trash
# The special-use mark, then the usual name, of each folder. iCloud doesn't mark Junk.
ROLES = {"spam": ("\\junk", {"gmail": "[Gmail]/Spam", "icloud": "Junk"}),
         "trash": ("\\trash", {"gmail": "[Gmail]/Trash", "icloud": "Deleted Messages"})}

imaplib._MAXLINE = 10_000_000  # search replies and header lines can be long


class NotAllowed(Exception):
    """A fault in this program: it tried to send a command it mustn't."""


class CannotDelete(UserFacingError):
    """This way of deleting can't be used any more in this account on this run."""


class Gone(Exception):
    """The message left Spam while it was being dealt with."""


class Guarded:
    """Goes in front of imaplib's classes, whose commands all pass this way."""
    kind, may_delete, spam, trash = "", False, None, None

    def _fine(self, name: str, arguments: tuple) -> bool:
        if name in ("CAPABILITY", "LOGIN", "LOGOUT", "LIST", "EXAMINE"):
            return True
        if name == "SELECT":
            return self.may_delete and self.spam is not None and arguments == (quote(self.spam),)
        if name != "UID":
            return False
        what, rest = str(arguments[0]).upper(), tuple(arguments[2:])
        if what == "SEARCH":
            return tuple(arguments[1:]) == ("ALL",)
        if not re.fullmatch(r"[1-9]\d*", str(arguments[1])):
            return False  # one message at a time
        if what == "FETCH":
            return rest == (WHOLE,)
        if not self.may_delete:
            return False
        if what == "COPY":
            return self.kind == "icloud" and self.trash is not None and rest == (quote(self.trash),)
        if what == "STORE":
            if self.kind == "icloud" and rest == ("+FLAGS", SEEN):
                return True
            labels = (("+X-GM-LABELS", "(\\Trash)"), ("-X-GM-LABELS", "(\\Spam)"))
            return rest in (("+FLAGS", DELETED), ("-FLAGS", DELETED)) or (self.kind == "gmail" and rest in labels)
        return what == "EXPUNGE" and not rest

    def _command(self, name, *arguments):
        arguments = tuple(a for a in arguments if a is not None)
        if not self._fine(name.upper(), arguments):
            raise NotAllowed(f"{name} isn't allowed on this connection")
        return super()._command(name, *arguments)


class Connection(Guarded, imaplib.IMAP4_SSL):
    pass


def connect(kind: str):
    return Connection(HOSTS[kind], 993, ssl_context=ssl.create_default_context(), timeout=TIMEOUT)


def explain(error: Exception, account: Account) -> UserFacingError:
    """Put any mail failure in plain words."""
    if isinstance(error, UserFacingError):
        return error
    not_cleaned = f"{account.folder} wasn't fully checked"
    if isinstance(error, ssl.SSLCertVerificationError):
        return UserFacingError(f"{account.label}'s security certificate couldn't be checked, so {not_cleaned}. Check the "
                               "Mac's date and time, and that its internet connection isn't waiting for a sign-in.")
    if isinstance(error, (socket.gaierror, OSError, EOFError, imaplib.IMAP4.abort)):
        return UserFacingError(f"{account.label} couldn't be reached, or the connection dropped, so {not_cleaned}. The next "
                               "run tries again. If this carries on, check the Mac's internet connection.")
    return UserFacingError(f"{account.label}'s mail server turned down a request ({error}), so {not_cleaned}. The next run "
                           "tries again.")


def refused(account: Account) -> UserFacingError:
    return UserFacingError(
        f"{account.label} refused the app password for {account.address}, so {account.folder} wasn't cleaned. This happens "
        f"if you change your main password or remove the app password. Make a new one at {PASSWORD_PAGES[account.kind]}, then "
        "paste it in the control panel's Settings.")


def _ok(reply: tuple, doing: str):
    if reply[0] != "OK":
        raise imaplib.IMAP4.error(f"it wouldn't {doing}")
    return reply[1]


def quote(name: str) -> str:
    return '"%s"' % name.replace("\\", "\\\\").replace('"', '\\"')


_LIST_LINE = re.compile(r'^\((?P<flags>[^)]*)\) (?:"(?:[^"\\]|\\.)*"|NIL) (?P<name>.*)$', re.S)


def _list_folders(imap) -> list:
    """[(name, {marks in lower case})]"""
    found = []
    for line in _ok(imap.list('""', '"*"'), "list its folders"):
        if isinstance(line, tuple):  # a name sent separately
            match = _LIST_LINE.match(re.sub(rb"\{\d+\}$", b"", line[0]).decode("utf-8", "replace"))
            name = line[1].decode("utf-8", "replace")
        elif isinstance(line, bytes) and line:
            match = _LIST_LINE.match(line.decode("utf-8", "replace"))
            name = match.group("name") if match else ""
            if len(name) > 1 and name.startswith('"') and name.endswith('"'):
                name = re.sub(r"\\(.)", r"\1", name[1:-1])
        else:
            continue
        if match:
            found.append((name, set(match.group("flags").lower().split())))
    return found


def _find(folders: list, role: str, kind: str) -> Optional[str]:
    """By its mark if exactly one folder has it, otherwise by its usual name."""
    mark, usual = ROLES[role]
    marked = [name for name, marks in folders if mark in marks]
    named = [name for name, marks in folders if name == usual[kind] and "\\noselect" not in marks]
    return marked[0] if len(marked) == 1 else named[0] if named else None


def _own_part(data, uid: int) -> Optional[bytes]:
    """The message itself. A server can add news of other messages to any
    reply, so only what came with this message's number counts."""
    for n, part in enumerate(data or []):
        if isinstance(part, tuple):  # iCloud puts the number after the message
            after = data[n + 1] if n + 1 < len(data) and isinstance(data[n + 1], bytes) else b""
            if re.search(rb"\bUID %d\b" % uid, part[0] + b" " + after):
                return part[1]
    return None


def _digest(raw: bytes) -> bytes:
    return hashlib.sha256(raw).digest()


class Mailbox:
    """One signed-in account, with its Spam folder open."""

    def __init__(self, imap, account: Account, may_delete: bool):
        self.imap, self.account, self.may_delete = imap, account, may_delete
        capability = b" ".join(x for x in _ok(imap.capability(), "say what it can do") if isinstance(x, bytes))
        self.able = capability.decode("ascii", "replace").upper().split()  # only told in full after the sign-in
        folders = _list_folders(imap)
        self.spam, self.trash = _find(folders, "spam", account.kind), _find(folders, "trash", account.kind)
        if not self.spam:
            raise UserFacingError(
                f"Gmail isn't showing its Spam folder for {account.address}, so it wasn't cleaned. In Gmail, open Settings, "
                "then Labels, and tick Show in IMAP beside Spam." if account.kind == "gmail" else
                f"iCloud has no folder called Junk for {account.address}, so it wasn't cleaned. In iCloud Mail, mark any "
                "message as junk, which makes the folder, or rename yours back to Junk.")
        imap.kind, imap.may_delete, imap.spam, imap.trash = account.kind, may_delete, self.spam, self.trash
        self.validity = None
        self._open_spam()

    def _open(self, name: str, look_only: bool) -> str:
        _ok(self.imap.select(quote(name), readonly=look_only), f"open the folder {name}")
        numbering = self.imap.response("UIDVALIDITY")[1]
        if not numbering or not numbering[0]:
            raise imaplib.IMAP4.error("it didn't say how its messages are numbered")
        return numbering[0].decode("ascii", "replace")

    def _open_spam(self) -> None:
        """Message numbers only mean the same thing in the same folder, while
        its numbering lasts. Any doubt about either ends this account's run:
        UserFacingError does, where a refusal of one command wouldn't."""
        try:
            now = self._open(self.spam, look_only=not self.may_delete)
        except imaplib.IMAP4.abort:
            raise
        except imaplib.IMAP4.error as e:
            raise explain(e, self.account) from e
        if self.validity not in (None, now):
            raise UserFacingError(f"{self.account.label} renumbered its messages part-way, so {self.account.folder} wasn't fully "
                                  "checked. The next run tries again.")
        self.validity = now

    def uids(self) -> list[int]:
        # iCloud sends no list at all, rather than an empty one, for an empty folder.
        found = _ok(self.imap.uid("SEARCH", "ALL"), "list its messages")
        return [int(u) for u in ((found and found[0]) or b"").split()]

    def read(self, uid: int) -> Optional[bytes]:
        """The whole message, or None if it has gone."""
        return _own_part(_ok(self.imap.uid("FETCH", str(uid), WHOLE), "read a message"), uid)

    def mark(self, uid: int, raw: bytes) -> str:
        """Says exactly which message this is: the account, the folder's
        numbering, the number in it, and what the message holds."""
        return f"{self.account.kind}-{self.validity}-{uid}-{hashlib.sha256(raw).hexdigest()[:32]}"

    # ---- the only functions that change mail. Each raises unless the server
    # ---- confirmed every step, and the caller must not count it as deleted.

    def to_trash(self, uid: int, raw: bytes) -> None:
        if self.account.kind == "gmail":
            # Both must be confirmed: without the second, it would still be in Spam.
            _ok(self.imap.uid("STORE", str(uid), "+X-GM-LABELS", "(\\Trash)"), "move a message to Trash")
            _ok(self.imap.uid("STORE", str(uid), "-X-GM-LABELS", "(\\Spam)"), "take a message out of Spam")
            return
        if not self.trash:
            raise CannotDelete("iCloud isn't showing its Trash folder (Deleted Messages), so nothing was moved out of iCloud "
                              "Junk. Delete any message in iCloud Mail, which makes the folder.")
        self._check_can_remove()
        # Before the copy, because a copy keeps the marks: Trash is only ever opened to look.
        _ok(self.imap.uid("STORE", str(uid), "+FLAGS", SEEN), "mark a message as read")
        self._copy_to_trash(uid, raw)
        self._remove(uid)

    def delete_forever(self, uid: int) -> None:
        """IRREVERSIBLE: there's no copy in Trash."""
        self._check_can_remove()
        self._remove(uid)

    def _check_can_remove(self) -> None:
        if "UIDPLUS" not in self.able:
            raise CannotDelete(f"{self.account.label} isn't offering a way to remove a single message, so nothing was deleted "
                              f"from {self.account.folder}. The next run tries again.")

    def _copy_to_trash(self, uid: int, raw: bytes) -> None:
        """Put a copy in Trash, and see for certain that it's there. Leaves
        the Spam folder open."""
        _ok(self.imap.uid("COPY", str(uid), quote(self.trash)), "copy a message to Trash")
        said = self.imap.response("COPYUID")[1]
        told = re.fullmatch(rb"\d+ \d+ (\d+)", (said and said[-1]) or b"")
        # iCloud adds one line ending to the end of a copied message.
        wanted = {_digest(raw), _digest(raw + b"\r\n")}
        there = False
        try:
            for wait in TRASH_WAITS:  # the copy can take a moment to show
                time.sleep(wait)
                self._open(self.trash, look_only=True)
                # If the server didn't say which is the copy, look at the newest.
                likely = [int(told.group(1))] if told else sorted(self.uids(), reverse=True)[:5]
                there = any(_digest(self.read(u) or b"") in wanted for u in likely)
                if there:
                    break
        finally:
            self._open_spam()
        if there:
            return
        if self.read(uid) is None:
            raise Gone()
        raise CannotDelete("A copy put in iCloud's Trash couldn't be confirmed, so the message was left in iCloud Junk and "
                           "nothing more was moved there. Try again later. If this carries on, report it.")

    def _remove(self, uid: int) -> None:
        """Remove this one message for good. A plain EXPUNGE would also remove
        any other message marked as deleted, so it's never used."""
        try:
            _ok(self.imap.uid("STORE", str(uid), "+FLAGS", DELETED), "mark a message as deleted")
            _ok(self.imap.uid("EXPUNGE", str(uid)), "remove a message")
        except imaplib.IMAP4.abort:
            raise  # the connection has gone; the next run starts again
        except imaplib.IMAP4.error:
            with contextlib.suppress(imaplib.IMAP4.error):  # or another mail app could remove it later
                self.imap.uid("STORE", str(uid), "-FLAGS", DELETED)
            raise


def _sign_in(imap, account: Account, login: str, password: str) -> bool:
    """False if the name or password was refused."""
    try:
        imap.login(login, password)
        return True
    except imaplib.IMAP4.abort:
        raise
    except imaplib.IMAP4.error as e:
        said = str(e).upper()
        if any(w in said for w in ("UNAVAILABLE", "TOO MANY", "LIMIT", "TRY AGAIN", "TEMPORAR", "INUSE", "SERVERBUG")):
            raise UserFacingError(f"{account.label} isn't accepting sign-ins for {account.address} at the moment, so "
                                  f"{account.folder} wasn't cleaned. The next run tries again.")
        return False


@contextlib.contextmanager
def opened(account: Account, may_delete: bool = False, password: str = ""):
    """Yields a Mailbox. Every mail failure comes out as a UserFacingError.
    Uses the saved app password unless given one to try."""
    password = password or accounts.password(account)
    # Apple accepts the whole address or only the part before the @, depending on the account.
    logins = [account.login or account.address]
    if account.kind == "icloud" and not account.login:
        logins.append(account.address.split("@")[0])
    imap = None
    try:
        for login in logins:
            imap = connect(account.kind)
            if _sign_in(imap, account, login, password):
                break
            _hang_up(imap)
            imap = None
        if imap is None:
            raise refused(account)
        box = Mailbox(imap, account, may_delete)
        box.login = login  # the name that worked
        yield box
    except (OSError, EOFError, imaplib.IMAP4.error) as e:
        raise explain(e, account) from e
    finally:
        if imap is not None:
            _hang_up(imap)


def _hang_up(imap) -> None:
    with contextlib.suppress(Exception):
        imap.logout()
    with contextlib.suppress(Exception):
        imap.shutdown()
