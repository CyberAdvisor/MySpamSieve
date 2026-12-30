"""
The mail accounts to clean, and how to sign in to them.

config.json may hold:
    "accounts": {"gmail":  {"address": "you@gmail.com", "enabled": true},
                 "icloud": {"address": "you@icloud.com", "enabled": true}}

App passwords are in the Keychain. Until Gmail is set up that way, it's read
from 1.x's credentials.json, so the daily run carries on after updating.

Version: 3.0.0

Change log:
  - v3.0.0 (2026-12-30): Use only enabled accounts for digest delivery.
  - v2.0.0 (2026-12-17): New file. load_credentials() moved here from common.py.
"""
import json
from dataclasses import dataclass
from typing import Optional

import common
import keychain
from common import UserFacingError

KINDS = ("gmail", "icloud")
LABELS = {"gmail": "Gmail", "icloud": "iCloud"}
FOLDERS = {"gmail": "Gmail Spam", "icloud": "iCloud Junk"}  # as shown to people
PASSWORD_PAGES = {"gmail": "myaccount.google.com/apppasswords",
                  "icloud": "account.apple.com (Sign-In and Security, then App-Specific Passwords)"}


@dataclass(frozen=True)
class Account:
    kind: str
    address: str
    enabled: bool = True
    login: str = ""  # the sign-in name, if it was found to differ from the address

    @property
    def label(self) -> str:
        return LABELS[self.kind]

    @property
    def folder(self) -> str:
        return FOLDERS[self.kind]


def load_credentials() -> Optional[dict]:
    """{"email": ..., "app_password": ...} from 1.x's credentials.json, or
    None if there isn't one."""
    try:
        with open(common.CREDENTIALS_PATH, "r", encoding="utf-8") as f:
            creds = json.load(f)
    except FileNotFoundError:
        return None
    except ValueError:
        raise UserFacingError("credentials.json can't be read, so Gmail wasn't cleaned. Save Gmail's address and app "
                              "password in the control panel's Settings instead.")
    if not isinstance(creds, dict) or not all(isinstance(creds.get(k), str) and creds.get(k) for k in ("email", "app_password")):
        raise UserFacingError('credentials.json must hold both "email" and "app_password", so Gmail wasn\'t cleaned. Save '
                              "them in the control panel's Settings instead.")
    return creds


def load_accounts(config: dict) -> tuple[list[Account], list[str]]:
    """Return (every account that's set up, and what's wrong with others).

    An account is only On if "enabled" is true or left out; anything else is
    treated as Off, the safe side.
    """
    found, wrong = [], []
    given = config.get("accounts", {})
    if not isinstance(given, dict):
        return [], ['"accounts" in config.json must be { ... }, so no mail was cleaned. Set your accounts again in the '
                    "control panel's Settings."]
    for kind in KINDS:
        if kind not in given:
            if kind == "gmail":  # not moved over from 1.x yet
                try:
                    creds = load_credentials()
                except UserFacingError as e:
                    wrong.append(str(e))
                    continue
                if creds:
                    found.append(Account("gmail", creds["email"]))
            continue
        item = given[kind]
        if not isinstance(item, dict) or not isinstance(item.get("address"), str) or "@" not in item["address"]:
            wrong.append(f"{LABELS[kind]} has no usable address in config.json, so it wasn't cleaned. Set it again in the "
                         "control panel's Settings.")
            continue
        enabled = item.get("enabled", True)
        if not isinstance(enabled, bool):
            wrong.append(f"{LABELS[kind]} is off: \"enabled\" in config.json must be true or false, without quotes.")
            enabled = False
        login = item.get("login", "")
        found.append(Account(kind, item["address"].strip(), enabled, login if isinstance(login, str) else ""))
    return found, wrong


def password(account: Account) -> str:
    saved = keychain.read(account.address)
    if saved is None and account.kind == "gmail":
        creds = load_credentials()
        if creds and creds["email"].strip().lower() == account.address.lower():
            saved = "".join(creds["app_password"].split())  # Google shows it with spaces, which the Keychain refuses
    if saved is None:
        raise UserFacingError(f"There's no saved app password for {account.address}, so {account.folder} wasn't cleaned. "
                              f"Make one at {PASSWORD_PAGES[account.kind]}, then paste it in the control panel's Settings.")
    return saved


def for_digest(found: list[Account]) -> list[Account]:
    """The accounts to send the digest from, in the order to try them."""
    return sorted((a for a in found if a.enabled), key=lambda a: KINDS.index(a.kind))

