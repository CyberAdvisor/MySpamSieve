"""
App passwords in this Mac's Keychain.

A password is handed to macOS on standard input, so it never appears in a
command line, where other programs could see it, nor in a file or a log.

Version: 3.0.0

Change log:
  - v3.0.0 (2026-12-30): Keep password access separate from account migration verification.
  - v2.0.0 (2026-12-17): New file.
"""
import re
import subprocess
from typing import Optional

from common import UserFacingError

SECURITY = "/usr/bin/security"
SERVICE = "My Spam Sieve"  # what the passwords are filed under
NOT_THERE = 44             # what `security` returns when there's no such item


def _security(arguments: list, text: Optional[str] = None):
    try:
        return subprocess.run([SECURITY] + arguments, input=text, stdin=None if text else subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        raise UserFacingError("The Mac's Keychain didn't answer. It may be asking a question on the Mac's screen: "
                              "if so, choose Always Allow. The next run tries again.")
    except OSError:
        raise UserFacingError("The Mac's Keychain tool couldn't be started. Restart the Mac, then try again.")


def _quoted(text: str) -> str:
    return '"%s"' % text.replace("\\", "\\\\").replace('"', '\\"')


def usable(text: str) -> bool:
    """Only plain characters go to the Keychain, so nothing can be misread."""
    return bool(re.fullmatch(r"[!-~]+", text))


def read(address: str) -> Optional[str]:
    """The saved app password, or None if there isn't one."""
    done = _security(["find-generic-password", "-s", SERVICE, "-a", address, "-w"])
    if done.returncode == 0:
        return done.stdout.rstrip("\n")
    if done.returncode == NOT_THERE:
        return None
    raise UserFacingError(f"The Mac's Keychain wouldn't give the app password for {address} (code {done.returncode}). "
                          "It may be locked: log out of the Mac and in again. If that doesn't help, save the password "
                          "again in the control panel's Settings.")


def save(address: str, password: str) -> None:
    if not usable(address) or not usable(password):
        raise UserFacingError("That address or app password has characters they never contain. Copy it again.")
    _security(["-i"], "add-generic-password -U -s %s -a %s -w %s\n"
              % (_quoted(SERVICE), _quoted(address), _quoted(password)))
    if read(address) != password:
        raise UserFacingError("The app password couldn't be saved in this Mac's Keychain. Open Keychain Access, check "
                              "that the login keychain is unlocked, then try again.")


def forget(address: str) -> None:
    _security(["delete-generic-password", "-s", SERVICE, "-a", address])
    if read(address) is not None:
        raise UserFacingError(f"The saved app password for {address} couldn't be removed. Open Keychain Access, search "
                              f"for {SERVICE}, and delete it there.")
