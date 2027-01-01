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

A third kind of connection only waits to be told that mail has arrived, for
sweeper.py. It can't read a message, let alone change one.

CLOSE is never sent: it would remove every message in the folder that any mail
app had marked as deleted.

Version: 3.0.2

Change log:
  - v3.0.2 (2027-01-01): Allow the digest to check outstanding iCloud recovery records.
  - v3.0.0 (2026-12-31): Recheck only the sender for domain actions, retaining full message verification.
  - v3.0.0 (2026-12-30): Verify new Trash UIDs and reconcile interrupted iCloud moves.
  - v3.0.0 (2026-12-30): Handle early IDLE notifications and verify message changes.
  - v2.2.0 (2026-12-29): Can wait for mail to arrive (IDLE). A refused password has an error
    of its own.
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
import common
from accounts import PASSWORD_PAGES, Account
from common import UserFacingError

HOSTS = {"gmail": "imap.gmail.com", "icloud": "imap.mail.me.com"}
TIMEOUT = 60
WHOLE = "(UID BODY.PEEK[])"  # PEEK: reading doesn't mark mail as read
DELETED = "(\\Deleted)"
SEEN = "(\\Seen)"
WAIT_STEP = 10  # seconds between looks at whether to stop waiting
TRASH_WAITS = (0, 1, 3)  # seconds before each look for a copy in Trash
# The special-use mark, then the usual name, of each folder. iCloud doesn't mark Junk.
ROLES = {"spam": ("\\junk", {"gmail": "[Gmail]/Spam", "icloud": "Junk"}),
         "trash": ("\\trash", {"gmail": "[Gmail]/Trash", "icloud": "Deleted Messages"})}

imaplib.Commands.setdefault("IDLE", ("SELECTED",))  # Python only knows it from 3.14
imaplib._MAXLINE = 10_000_000  # search replies and header lines can be long


class NotAllowed(Exception):
    """A fault in this program: it tried to send a command it mustn't."""


class IdleRejected(UserFacingError):
    """The folder can be checked but its server will not wait for arrivals."""


class Unconfirmed(UserFacingError):
    """Do not count this change or blindly repeat it."""


class SignInRefused(UserFacingError):
    """The name or app password was turned down."""


class CannotDelete(UserFacingError):
    """This way of deleting can't be used any more in this account on this run."""


class Gone(Exception):
    """The message left Spam while it was being dealt with."""


class Guarded:
    """Goes in front of imaplib's classes, whose commands all pass this way."""
    kind, may_delete, waiting, spam, trash = "", False, False, None, None

    def _fine(self, name: str, arguments: tuple) -> bool:
        if name in ("CAPABILITY", "LOGIN", "LOGOUT", "LIST", "EXAMINE"):
            return True
        if name == "IDLE":
            return self.waiting and not arguments
        if name == "SELECT":
            return self.may_delete and self.spam is not None and arguments == (quote(self.spam),)
        if name != "UID":
            return False
        what, rest = str(arguments[0]).upper(), tuple(arguments[2:])
        if what == "SEARCH":
            return tuple(arguments[1:]) == ("ALL",) or (
                len(arguments) == 3 and arguments[1] == "UID" and bool(re.fullmatch(r"[1-9]\d*", str(arguments[2]))))
        if not re.fullmatch(r"[1-9]\d*", str(arguments[1])):
            return False  # one message at a time
        if what == "FETCH":
            return not self.waiting and rest == (WHOLE,)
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


class Patient:
    """Goes in front of Guarded, on a connection that waits. Python's own way of
    reading can't carry on after running out of time, so this reads for itself."""
    waiting, _unread = True, b""

    def _more(self) -> None:
        data = self.sock.recv(65536)
        if not data:
            raise imaplib.IMAP4.abort("the connection was closed")
        self._unread += data

    def _take(self, size: int) -> bytes:
        taken, self._unread = self._unread[:size], self._unread[size:]
        return taken

    def read(self, size):
        while len(self._unread) < size:
            self._more()
        return self._take(size)

    def readline(self):
        while b"\n" not in self._unread:
            if len(self._unread) > imaplib._MAXLINE:
                raise imaplib.IMAP4.error("it sent a line that's too long")
            self._more()
        return self._take(self._unread.index(b"\n") + 1)

    def line_within(self, seconds: float) -> Optional[bytes]:
        """The next line, or None if there isn't one in time."""
        if b"\n" not in self._unread:
            self.sock.settimeout(seconds)
            try:
                self._more()
            except socket.timeout:
                return None
            finally:
                self.sock.settimeout(TIMEOUT)
        return self.readline() if b"\n" in self._unread else None


class Connection(Guarded, imaplib.IMAP4_SSL):
    pass


class WaitingConnection(Patient, Connection):
    pass


def connect(kind: str, waiting: bool = False):
    return (WaitingConnection if waiting else Connection)(HOSTS[kind], 993, ssl_context=ssl.create_default_context(), timeout=TIMEOUT)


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


def refused(account: Account) -> SignInRefused:
    return SignInRefused(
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
        self.moves = {}
        self.intent = {"check": "hand", "matched_rule": "Trashed by you"}
        if may_delete and account.kind == "icloud":
            self.moves = self.pending_moves()

    @property
    def move_key(self):
        scope = "\0".join((self.account.address, self.spam, self.validity))
        return hashlib.sha256(scope.encode()).hexdigest()

    def pending_moves(self):
        """Read recovery records for this iCloud folder without changing mail."""
        if self.account.kind != "icloud":
            return {}
        saved = common.load_state(strict=True).get("icloud_moves", {})
        moves = saved.get(self.move_key, {}) if isinstance(saved, dict) else None
        if not isinstance(moves, dict):
            raise UserFacingError("Incomplete iCloud move records are unreadable. Check Junk and Trash.")
        return moves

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
        scope = "\0".join((self.account.address, self.spam)).encode()
        fingerprint = hashlib.sha256(scope + b"\0" + raw).hexdigest()[:32]
        return f"{self.account.kind}-{self.validity}-{uid}-{fingerprint}"

    def wait_for_mail(self, count: int, seconds: float, stop, ready=None) -> bool:
        """Wait until the folder, holding `count` messages, gets another. Returns
        False if time runs out, or stop() says so."""
        if "IDLE" not in self.able:
            raise IdleRejected(f"{self.account.label} isn't offering to say when mail arrives.")
        # Forget old responses after SEARCH. A fresh UID comparison below
        # covers arrivals announced outside the normal IDLE response loop.
        pending = self.imap.response("EXISTS")[1]
        tag = self.imap._command("IDLE")
        came = bool(pending and pending[-1] and int(pending[-1]) > count)

        def notice(line):
            nonlocal came, count
            news = re.match(rb"\* (\d+) (EXISTS|EXPUNGE)\b", line or b"", re.I)
            if news and news.group(2).upper() == b"EXPUNGE":
                count -= 1
            elif news:
                total = int(news.group(1))
                came, count = came or total > count, total

        while True:
            line = self.imap._get_response()
            if self.imap.tagged_commands[tag]:
                raise IdleRejected("The server wouldn't wait for new mail.")
            if line is None:
                break
            notice(line)
        self.imap.response("EXISTS")
        self.imap.response("EXPUNGE")
        if ready:
            ready()
        # Both clocks: one stands still while the Mac sleeps, and the other can be put back.
        until, ends = time.time() + seconds, time.monotonic() + seconds
        while not came and time.time() < until and time.monotonic() < ends and not stop():
            line = self.imap.line_within(min(WAIT_STEP, seconds))
            if line and line.startswith(tag + b" "):
                raise IdleRejected("The server ended real-time monitoring.")
            if line and line.startswith(b"* BYE"):
                raise imaplib.IMAP4.abort("connection dropped")
            notice(line)
        self.imap.send(b"DONE\r\n")
        _ok(self.imap._command_complete("IDLE", tag), "stop waiting")
        return came

    # ---- the only functions that change mail. Each raises unless the server
    # ---- confirmed every step, and the caller must not count it as deleted.

    def change(self, uid, raw, permanent=False):
        """Confirm the target immediately before mutation and its departure afterwards."""
        msg = common.parse_message(raw)
        if self.intent["check"] == "domain":
            if not common.sender_address(msg):
                raise UserFacingError("The sender is ambiguous. The message was left untouched.")
        elif common.header_addresses(msg) is None:
            raise UserFacingError("The From or To header is ambiguous. The message was left untouched.")
        if self.read(uid) != raw:
            raise Gone()
        try:
            if permanent:
                self.delete_forever(uid)
            else:
                self.to_trash(uid, raw)
            try:
                found = _ok(self.imap.uid("SEARCH", "UID", str(uid)), "confirm removal")
            except imaplib.IMAP4.error as error:
                raise Unconfirmed("Could not check the result.") from error
            if any(found):
                raise Unconfirmed("The target remains in its folder.")
            if str(uid) in self.moves:
                self._remember(uid, None)
        except (imaplib.IMAP4.abort, EOFError, OSError, common.Busy, Unconfirmed) as error:
            if self.account.kind == "icloud" and not permanent:
                raise self._uncertain(uid) from error
            raise Unconfirmed(f"Unconfirmed action in {self.account.folder} on message {uid}. "
                              "Check Spam or Junk and Trash before retrying.") from error

    def to_trash(self, uid: int, raw: bytes) -> None:
        if self.account.kind == "gmail":
            # Both must be confirmed: without the second, it would still be in Spam.
            response = _ok(self.imap.uid("STORE", str(uid), "+X-GM-LABELS", "(\\Trash)"), "move a message to Trash")
            # An OK alone is also permitted for a UID that disappeared.
            acknowledged = any(isinstance(line, bytes) and re.search(rb"\bUID %d\b" % uid, line)
                               and b"\\trash" in line.lower() for line in response or [])
            if not acknowledged:
                raise Unconfirmed("No matching Trash label confirmation.")
            _ok(self.imap.uid("STORE", str(uid), "-X-GM-LABELS", "(\\Spam)"), "take a message out of Spam")
            return
        if not self.trash:
            raise CannotDelete("iCloud isn't showing its Trash folder (Deleted Messages), so nothing was moved out of iCloud "
                              "Junk. Delete any message in iCloud Mail, which makes the folder.")
        self._check_can_remove()
        try:
            target = self._copy_to_trash(uid, raw)
            if self.read(uid) != raw:
                raise Unconfirmed("Source changed during verification.")
            self._remember(uid, dict(self.moves[str(uid)], target=target, removing=True, intent=self.intent))
            self._remove(uid)
        except (imaplib.IMAP4.error, common.UserFacingError) as error:
            raise self._uncertain(uid) from error

    def _uncertain(self, uid):
        return Unconfirmed(f"Unconfirmed action in Junk on message {uid}. The iCloud Trash move couldn't be confirmed. "
                           "The next sweep will check both folders before retrying.")

    def delete_forever(self, uid: int) -> None:
        """IRREVERSIBLE: there's no copy in Trash."""
        self._check_can_remove()
        self._remove(uid)

    def _check_can_remove(self) -> None:
        if "UIDPLUS" not in self.able:
            raise CannotDelete(f"{self.account.label} isn't offering a way to remove a single message, so nothing was deleted "
                              f"from {self.account.folder}. The next run tries again.")

    def _remember(self, uid, entry):
        """The run lock serializes moves. Commit recovery data before changing mail."""
        updated = dict(self.moves)
        if entry is None:
            updated.pop(str(uid), None)
        else:
            updated[str(uid)] = entry
        with common.edit_state() as state:
            moves = state.setdefault("icloud_moves", {})
            if updated:
                moves[self.move_key] = updated
            else:
                moves.pop(self.move_key, None)
        self.moves = updated

    @contextlib.contextmanager
    def _trash_view(self, entry=None):
        validity = self._open(self.trash, look_only=True)
        try:
            if entry is not None and (entry["trash"] != self.trash or entry["validity"] != validity):
                raise Unconfirmed("Trash changed or was renumbered.")
            yield validity
        finally:
            self._open_spam()

    def _trash_ids(self):
        # A missing SEARCH response is safe only for an actually empty folder.
        exists = self.imap.response("EXISTS")[1][-1]
        ids = self.uids()
        if exists is None or not exists.isdigit() or len(set(ids)) != int(exists):
            raise Unconfirmed("Incomplete Trash listing.")
        return ids

    def _find_copy(self, entry, raw):
        with self._trash_view(entry):
            target = entry.get("target")
            if target is not None:
                candidates = [target]
            else:
                candidates = [n for n in self._trash_ids() if n >= entry["first"]]
            if candidates and entry.get("bad_receipt"):
                raise Unconfirmed("The server returned a conflicting copy receipt.")
            found = None
            for n in candidates:
                if n < entry["first"]:
                    raise Unconfirmed("The copy predates this move.")
                content = self.read(n)
                if content is None:
                    if n in self._trash_ids():
                        raise Unconfirmed("Could not read the Trash copy.")
                    continue
                if content in (raw, raw + b"\r\n"):
                    if found is not None:
                        raise Unconfirmed("Multiple possible copies.")
                    found = n
                elif target is not None:
                    raise Unconfirmed("The copy changed.")
            if target is None and candidates and found is None:
                raise Unconfirmed("New Trash mail could not be matched to this move.")
            return found

    def _copy_to_trash(self, uid: int, raw: bytes) -> int:
        """Only a new matching UID in the same Trash numbering can authorize removal."""
        entry = self.moves.get(str(uid))
        mark = self.mark(uid, raw)
        if entry is not None:
            if entry["mark"] != mark:
                raise Unconfirmed("The original changed.")
            target = self._find_copy(entry, raw)
            if target is not None:
                return target

        with self._trash_view() as validity:
            # UIDNEXT avoids listing a large Trash on servers that provide it.
            next_uid = self.imap.response("UIDNEXT")[1][-1]
            first = int(next_uid) if next_uid and next_uid.isdigit() else max(self._trash_ids(), default=0) + 1
            if first < 1:
                raise Unconfirmed("Invalid Trash numbering.")
        if self.read(uid) != raw:
            raise Gone()
        entry = dict(mark=mark, trash=self.trash, validity=validity, first=first, intent=self.intent)
        self._remember(uid, entry)
        _ok(self.imap.uid("STORE", str(uid), "+FLAGS", SEEN), "mark a message as read")
        self.imap.response("COPYUID")
        _ok(self.imap.uid("COPY", str(uid), quote(self.trash)), "copy a message to Trash")
        said = self.imap.response("COPYUID")[1]
        if said and said[-1] is not None:
            told = re.fullmatch(rb"(\d+) (\d+) (\d+)", said[-1])
            if not told or told[1].decode() != validity or int(told[2]) != uid or int(told[3]) < first:
                self._remember(uid, dict(entry, bad_receipt=True))
                raise Unconfirmed("The copy receipt did not match.")
            entry["target"] = int(told[3])
            self._remember(uid, entry)
        for wait in TRASH_WAITS:
            time.sleep(wait)
            target = self._find_copy(entry, raw)
            if target is not None:
                return target
        raise Unconfirmed("No new matching copy.")

    def completed_copy(self, uid):
        """A disconnect after UID EXPUNGE can hide a successful move."""
        entry = self.moves[str(uid)]
        try:
            if self.read(uid) is not None or any(_ok(self.imap.uid("SEARCH", "UID", str(uid)), "confirm removal")):
                raise Unconfirmed("Junk listing changed.")
            if not entry.get("removing"):
                # Already gone before we attempted removal. Never claim it.
                self._remember(uid, None)
                return None
            with self._trash_view(entry):
                data = self.read(entry["target"])
                if data is None:
                    raise Unconfirmed("Missing copy.")
                for raw in (data, data[:-2] if data.endswith(b"\r\n") else data):
                    if self.mark(uid, raw) == entry["mark"]:
                        break
                else:
                    raise Unconfirmed("Mismatched copy.")
            self._remember(uid, None)
            return raw, entry["intent"]
        except (imaplib.IMAP4.error, EOFError, OSError, common.UserFacingError) as error:
            raise self._uncertain(uid) from error

    def _remove(self, uid: int) -> None:
        """Remove this one message for good. A plain EXPUNGE would also remove
        any other message marked as deleted, so it's never used."""
        try:
            _ok(self.imap.uid("STORE", str(uid), "+FLAGS", DELETED), "mark a message as deleted")
            self.imap.response("EXPUNGE")  # discard earlier unsolicited changes
            _ok(self.imap.uid("EXPUNGE", str(uid)), "remove a message")
            if not any(self.imap.response("EXPUNGE")[1] or []):
                raise Unconfirmed("Missing removal confirmation.")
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
def opened(account: Account, may_delete: bool = False, password: str = "", waiting: bool = False):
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
            imap = connect(account.kind, waiting)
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
