"""
Emails the digest: what's been deleted since the last one, any problems, and
what's still in Spam and Junk. Run by daily.py, by the control panel's Send
digest now, or by itself:

    python3 digest.py

Every digest covers only what's new since the last one that was sent, however
it was started. The records it covers are cleared only once the email has
gone, so a failed send loses nothing.

  - Problems: the lines in errors.log
  - Moved to Trash: a count for each rule, with each message's sender and
    subject if the rule's "list_in_digest" is on. Also a count for the
    nonexistent-domain check, if that's set to use Trash
  - Deleted permanently: a count, for the nonexistent-domain check
  - Still in Spam and Junk: sender and subject

Version: 2.0.0

Change log:
  - v2.0.0: One email covers Gmail and iCloud. Mail caught by rules is counted
    for each rule, and listed too if that rule's list_in_digest is on. Rules
    from 1.x without it still follow rule_deleted_summary_only. An account
    that can't be read no longer stops the digest; it says so instead. Sent
    from iCloud if Gmail isn't set up or refuses the sign-in. Clears only
    what the email covered.
  - v1.1.6 (2026-12-12): Messages that point to the documentation now name
    a step in the new INSTALL.md or a named section of README.md, since the
    README's numbered setup sections moved to INSTALL.md.
  - v1.1.0 (2026-12-12): Renamed to My Spam Sieve: the digest subject is
    now "My Spam Sieve Digest v..." and its first line "My Spam Sieve v...".
    When Spam holds more than MAX_LISTED messages, the newest are
    listed (it was the oldest). The Spam folder is found by its \\Junk flag.
    A digest_recipient that isn't an email address stops the run with a
    plain message. Anything that stops the run is recorded in errors.log in
    plain words, so the next digest reports it.
  - v1.0.7 (2026-11-19): Remaining header shows the true total in Spam
    (noting when the list is capped). Fetch with BODY.PEEK[] so building
    the digest no longer marks Spam messages as read. Errors logged during
    the digest run are kept for the next digest instead of being cleared.
    rule_deleted_summary_only is now validated as true/false. Errors header
    reads "since last digest". Removed unused state.json write.
  - v1.0.5 (2026-08-17): Include the release version in the digest subject,
    body, and completion line captured by run.log.
  - v1.0.4 (2026-08-17): Synchronized module version metadata with the
    Spam Domain deletion-safety release.
"""
import smtplib
import ssl
from collections import Counter
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Optional

import accounts
import mailbox_io
from accounts import LABELS, PASSWORD_PAGES, Account
from common import (
    MOUNTAIN_TZ,
    PROJECT_VERSION,
    UserFacingError,
    clear_error_log,
    clear_log,
    clear_run_log,
    describe_failure,
    extract_fields,
    load_config,
    local_timestamp,
    logger,
    note_state,
    one_run_at_a_time,
    parse_message,
    printable,
    read_error_log,
    read_log_entries,
    run_safely,
)
from rules import listed_in_digest
from sweep import SPAM_DOMAIN_RULE_NAME

MAX_LISTED = 200  # for each account or rule, so a lot of spam doesn't swamp the email
SMTP_TIMEOUT = 60


def list_remaining(account: Account) -> dict:
    """What's still in one account's Spam, newest last: {"account", "total",
    "mail": [{"from", "subject", "to", "body"}]}, or {"account", "problem"}."""
    mail = []
    try:
        with mailbox_io.opened(account) as box:
            uids = box.uids()
            for uid in uids[-MAX_LISTED:]:
                raw = box.read(uid)
                if raw is None:
                    continue
                try:
                    fields = extract_fields(parse_message(raw))
                except Exception:
                    fields = {"from": "(couldn't be read)", "subject": "(couldn't be read)", "to": "", "body": ""}
                mail.append(fields)
    except Exception as e:
        return {"account": account, "problem": describe_failure(e)}
    return {"account": account, "total": len(uids), "mail": mail}


def _by_account(entries: list[dict]) -> str:
    """(Gmail 10, iCloud 2). 1.x only cleaned Gmail, and didn't say so."""
    counts = Counter(LABELS.get(e.get("account", "gmail"), "unknown") for e in entries)
    return "(" + ", ".join(f"{label} {n}" for label, n in sorted(counts.items())) + ")"


def by_domain(entry: dict) -> bool:
    """Whether the nonexistent-domain check caught it. 1.x only gave it a name."""
    return entry.get("check") == "domain" or ("check" not in entry and entry.get("matched_rule") == SPAM_DOMAIN_RULE_NAME)


def rules_listed(config: dict) -> frozenset:
    """The names of the rules whose messages are shown one by one."""
    return frozenset(printable(r.get("name")) for r in config.get("rules", []) if isinstance(r, dict) and listed_in_digest(r, config))


def build_digest_body(deleted: list[dict], remaining: list[dict], problems: list[str], missed: Optional[str] = None,
                      listed: frozenset = frozenset()) -> str:
    """Build the plain-text digest. `listed` holds the names of the rules whose
    messages are shown one by one."""
    lines = [f"My Spam Sieve v{PROJECT_VERSION} digest, {local_timestamp()}", "Covers everything since the last digest.", ""]

    def section(title: str, content: list[str]) -> None:
        lines.extend([title, "-" * 50] + (content or ["(none)"]) + [""])

    if missed:
        problems = [missed] + problems
    section(f"Problems: {len(problems)}", [f"  {p}" for p in problems])

    # 1.x's rules could delete permanently, so the first digest after updating may have some.
    for how, title in (("trash", "Moved to Trash"), ("permanent", "Deleted permanently")):
        these = [e for e in deleted if (e.get("deletion_type") == "permanent") == (how == "permanent")]
        content = []
        domains = [e for e in these if by_domain(e)]
        if domains:
            content.append(f"  Sender's domain doesn't exist: {len(domains)} {_by_account(domains)}")
        groups: dict = {}
        for e in these:
            if not by_domain(e):
                groups.setdefault(printable(e.get("matched_rule")), []).append(e)
        for name, group in sorted(groups.items(), key=lambda item: -len(item[1])):
            content.append(f"  {name}: {len(group)} {_by_account(group)}")
            if name in listed:
                content.extend(f"      {printable(e.get('from'))} | {printable(e.get('subject'))}" for e in group[-MAX_LISTED:])
                if len(group) > MAX_LISTED:
                    content.append(f"      (the newest {MAX_LISTED} are listed)")
        section(f"{title}: {len(these)}", content)

    for left in remaining:
        folder = left["account"].folder
        if "problem" in left:
            section(f"Still in {folder}: not known", [f"  {left['problem']}"])
            continue
        shown = len(left["mail"])
        note = f" (the newest {shown} are listed)" if left["total"] > shown else ""
        section(f"Still in {folder}: {left['total']}{note}",
                [f"  {printable(m['from'])} | {printable(m['subject'])}" for m in left["mail"]])
    return "\n".join(lines).rstrip() + "\n"


def connect(kind: str):
    """An encrypted connection to the account's sending server."""
    context = ssl.create_default_context()
    if kind == "gmail":
        return smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=SMTP_TIMEOUT, context=context)
    smtp = smtplib.SMTP("smtp.mail.me.com", 587, timeout=SMTP_TIMEOUT)
    try:
        smtp.starttls(context=context)
    except BaseException:
        smtp.close()
        raise
    return smtp


def send(found: list[Account], recipient: str, body: str) -> Account:
    """Send the digest, and return the account it went from. The next account
    is only tried if this one failed before the email was handed over, so it
    can't be sent twice."""
    reasons = []
    for account in accounts.for_digest(found):
        smtp = None
        try:
            password = accounts.password(account)
            smtp = connect(account.kind)
            smtp.login(account.address, password)
        except smtplib.SMTPAuthenticationError:
            reasons.append(f"{account.label} refused the app password for {account.address}. Make a new one at "
                           f"{PASSWORD_PAGES[account.kind]}, then paste it in the control panel's Settings.")
        except UserFacingError as e:
            reasons.append(str(e))
        except (OSError, smtplib.SMTPException) as e:
            reasons.append(f"{account.label}'s sending server couldn't be reached ({e}). Check the Mac's internet connection.")
        else:
            message = EmailMessage()
            message["From"], message["To"] = account.address, recipient
            message["Subject"] = f"My Spam Sieve digest, {datetime.now(MOUNTAIN_TZ).strftime('%Y-%m-%d')}"
            message.set_content(body)
            try:
                smtp.send_message(message)
            except smtplib.SMTPRecipientsRefused:
                raise UserFacingError(f"The digest wasn't sent, because {account.label} refused the address {recipient}. Check "
                                      "it in the control panel's Settings. Nothing is lost: the next digest covers the same time.")
            except (OSError, smtplib.SMTPException) as e:
                raise UserFacingError(f"The digest may not have been sent, because {account.label} reported a problem ({e}). "
                                      "Nothing is lost: the next digest covers the same time.")
            finally:
                smtp.close()
            for reason in reasons:  # it still went, from the other account
                logger.warning("The digest was sent from %s instead: %s", account.label, reason)
            return account
        if smtp is not None:
            smtp.close()
    raise UserFacingError("The digest couldn't be sent. " + " ".join(reasons) + " Nothing is lost: the next digest covers the same time.")


def digest(missed: Optional[str] = None) -> bool:
    """Send one digest. The caller holds one_run_at_a_time()."""
    config = load_config()
    recipient = config.get("digest_recipient")
    if not isinstance(recipient, str) or "@" not in recipient or recipient == "you@example.com":
        raise UserFacingError("The digest has nowhere to go. Set the address to send it to in the control panel's Settings.")

    # Read first, so that anything logged while this digest is being made goes in the next one.
    problems = read_error_log()
    deleted, covered = read_log_entries()
    found, _ = accounts.load_accounts(config)  # the sweep reports what's wrong with the others
    if not found:
        raise UserFacingError("The digest couldn't be sent, because no mail account is set up. Add Gmail or iCloud in the "
                              "control panel's Settings.")
    remaining = [list_remaining(a) for a in found if a.enabled]
    sender = send(found, recipient.strip(), build_digest_body(deleted, remaining, problems, missed, rules_listed(config)))

    clear_log(covered)
    clear_error_log(len(problems))
    note_state(digest={"at": datetime.now(timezone.utc).isoformat()})
    print(f"[{local_timestamp()}] Digest v{PROJECT_VERSION} sent to {recipient} from {sender.label}: {len(deleted)} deleted, "
          f"{len(problems)} problem(s).")
    return True


def run() -> bool:
    with one_run_at_a_time():
        clear_run_log()
        return digest()


if __name__ == "__main__":
    run_safely("Digest", run)
