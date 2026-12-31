"""
Diagnostic tool -- does NOT delete anything, and does not mark messages as
read. Its connection can only look.

For every message now in Gmail Spam and iCloud Junk it shows the sender and
subject, the nonexistent-domain check's verdict, which rules match, and what
sweep.py would do. Use it when a rule "isn't catching" something.

Usage:
    python3 debug_spam.py            # check all rules against all spam
    python3 debug_spam.py 42         # only message number 42, in full

Version: 3.0.0

Change log:
  - v3.0.0 (2026-12-31): Use the same mail name display as Home.
  - v3.0.0 (2026-12-31): Preview domain actions before reading recipients or testing rules.
  - v3.0.0 (2026-12-30): Reflect ambiguous header protection in diagnostics.
  - v3.0.0 (2026-12-30): Suppress domain details and clean subject displays.
  - v2.0.0 (2026-12-17): Covers both accounts and the new rules.
  - v1.1.0 (2026-12-12): Prints which folder is Spam (found by its \\Junk
    flag), reports the per-rule perm_delete that sweep.py would apply, and
    shows the Spam Domain check's new "malformed" verdict.
  - v1.0.7 (2026-11-19): Fetch with BODY.PEEK[] so inspecting Spam no longer
    marks messages as read. A non-numeric message index now prints a usage
    message instead of crashing with a traceback.
  - v1.0.5 (2026-08-17): Synchronized module version metadata with the
    logging and digest traceability release.
  - v1.0.4 (2026-08-17): Synchronized module version metadata with the
    Spam Domain deletion-safety release.
"""
import sys
from typing import Optional

import mailbox_io
from accounts import load_accounts
from common import extract_fields, get_bool_setting, load_config, parse_message, printable, run_safely
from rules import compile_rules, first_match
from common import display_names, display_subject, sender_address
from sweep import domain_status


def describe_structure(msg, indent=""):
    lines = []
    if msg.is_multipart():
        lines.append(f"{indent}{msg.get_content_type()} (multipart)")
        for part in msg.get_payload():
            lines.extend(describe_structure(part, indent + "  "))
    else:
        payload = msg.get_payload(decode=True)
        size = len(payload) if payload else 0
        disp = msg.get("Content-Disposition", "")
        lines.append(f"{indent}{msg.get_content_type()} ({size} bytes) disposition={disp!r}")
    return lines


def parse_index() -> Optional[int]:
    try:
        return int(sys.argv[1]) if len(sys.argv) > 1 else None
    except ValueError:
        raise SystemExit("Usage: python3 debug_spam.py [message_number]")


def run(only: Optional[int] = None) -> None:
    config = load_config()
    rules, mistakes = compile_rules(config.get("rules", []))
    found, wrong = load_accounts(config)
    forever = get_bool_setting(config, "spam_domain_perm_delete")
    print(f"{len(rules)} working rule(s) switched on.")
    for text in wrong + mistakes:
        print(text)

    number = 0
    for account in found:
        if not account.enabled:
            print(f"\n{account.folder}: off")
            continue
        with mailbox_io.opened(account) as box:
            uids = box.uids()
            print(f"\n{account.folder}: {len(uids)} message(s)")
            for uid in uids:
                number += 1
                if only is not None and number != only:
                    continue
                raw = box.read(uid)
                if raw is None:
                    continue
                msg = parse_message(raw)
                sender = sender_address(msg)
                if not sender:
                    print(f"    [{number}] Left alone because the sender is ambiguous.")
                    continue
                status = domain_status(sender)
                if status in ("unregistered", "dotless"):
                    verdict = "deleted permanently: " if forever and status == "unregistered" else "moved to Trash: "
                    verdict += "the sender's domain doesn't exist"
                    print(f"    Would be:     {verdict}")
                    continue
                fields = extract_fields(msg)
                if fields.get("unreadable"):
                    print(f"    [{number}] Left alone because To is ambiguous.")
                    continue
                rule = first_match(fields, rules, lambda r: print(f'    The rule "{r.name}" is too slow.'))
                verdict = f"moved to Trash by the rule {rule.name}" if rule else "left alone"
                print(f"\n[{number}] {display_subject(fields['subject'])}")
                print(f"    From:         {display_names(fields['from'])}")
                print(f"    Domain check: {status}")
                print(f"    First rule:   {rule.name if rule else 'none'}")
                print(f"    Would be:     {verdict}")
                print(f"    Text:         {len(fields['body'])} characters: {printable(fields['body'], 150)}")
                if only is not None:
                    print("\n".join("    " + line for line in describe_structure(msg)))


if __name__ == "__main__":
    index = parse_index()
    run_safely("debug_spam.py", lambda: run(index))
