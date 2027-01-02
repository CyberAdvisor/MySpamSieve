"""
Emails the digest: what's been deleted since the last one, any problems, and
what's still in Spam and Junk. Run by daily.py, by the control panel's Send
digest now, or by itself:

    python3 digest.py

Removal records are cleared only after delivery. Current checks determine
which problems need attention. Diagnostic history stays in errors.log.

  - Attention required: failures, uncertain results and monitoring problems
  - New messages for review, then counts of previously listed messages
  - Rule Trashed: each message caught by a rule whose "list_in_digest" is on
  - Rule Trashed, count only: how many each other rule caught
  - Trashed by you: each message moved with Trash it, if any
  - DNS Deleted or DNS Trashed: a count, for the nonexistent-domain check

Version: 3.1.1

Change log:
  - v3.1.1 (2027-01-02): Lead with monitoring status and uptime, then show issues and individual totals.
  - v3.0.2 (2027-01-01): Report unresolved checks and preserve historical warnings.
  - v3.0.0 (2026-12-31): Clean displayed mail names without changing the stored records.
  - v3.0.0 (2026-12-30): Track first listings and send attention-only and weekly summaries.
  - v2.2.0 (2026-12-29): A problem that happened several times is shown once, with how
    often. --wait gives a sweep that's running a moment to finish.
  - v2.0.0 (2026-12-17): One email covers Gmail and iCloud. Mail caught by rules is counted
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
import sys
from collections import Counter
from datetime import datetime, timezone
from email.message import EmailMessage

import activity
import accounts
import common
import sweeper
import mailbox_io
from accounts import LABELS, PASSWORD_PAGES, Account
from common import (
    MOMENT,
    MOUNTAIN_TZ,
    PROJECT_VERSION,
    UserFacingError,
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
    read_log_entries,
    run_safely,
)
from rules import compile_rules, listed_in_digest
from sweep import SPAM_DOMAIN_RULE_NAME, checked_with, load_seen

MAX_LISTED = 200  # for each account or rule, so a lot of spam doesn't swamp the email
SMTP_TIMEOUT = 60


# Only unresolved checks need attention. Ordinary non-matches and exceptions
# already appear in the review section.
ISSUE_TEXT = {
    "sender": "Check unclear sender addresses.",
    "recipient": "Check unclear recipient addresses.",
    "unreadable": "Mail could not be read safely.",
    "dns": "Domain check inconclusive. A later sweep will retry.",
    "domain": "Malformed sender domain. Review the message.",
    "partial": "Some rules could not be checked.",
    "blocked": "Removal blocked. Check account permissions.",
    "refused": "The mail server refused removal.",
    "interrupted": "The sweep was interrupted. Run Sweep now.",
    "unconfirmed": "Unconfirmed action in the spam folder. Check the folder and Trash.",
}


def current_warnings(box, uids, mail, seen):
    """Match current folder numbering, including mail already listed in a digest."""
    account = box.account
    entry = seen.get(account.kind)
    issues = Counter()
    # An interrupted move may have removed the original without verifying Trash.
    # iCloud recovery records persist until reconciliation. Other uncertain
    # actions stay in the last sweep's results until the next check.
    pending = set(box.pending_moves())
    if (isinstance(entry, dict) and entry.get("address") == account.address
            and entry.get("validity") == box.validity and entry.get("folder") == box.spam
            and isinstance(entry.get("reasons"), dict)):
        marks = {str(m["uid"]): m["mark"] for m in mail}
        present = {str(uid) for uid in uids}
        for uid, saved in entry["reasons"].items():
            if not (isinstance(saved, list) and len(saved) == 2 and isinstance(saved[1], str)):
                continue
            mark, code = saved
            if uid in marks and marks[uid] != mark:
                continue
            if code == "unconfirmed":
                pending.add(uid)
            elif uid in present and uid not in pending and code in ISSUE_TEXT:
                issues[code] += 1
    if pending:
        issues["unconfirmed"] = len(pending)
    return [f"{ISSUE_TEXT[code]} ({account.folder}, {count})" for code, count in issues.items()]


def list_remaining(account: Account, history=None, seen=None) -> dict:
    """What's still in one account's Spam, newest last: {"account", "total",
    "mail": [{"from", "subject", "to", "body", "uid", "mark"}]}, or {"account", "problem"}."""
    mail = []
    try:
        with mailbox_io.opened(account) as box:
            uids = box.uids()
            scope = activity.scope(box)
            prior = history.get(scope, []) if isinstance(history, dict) else []
            known = set(prior).intersection(uids) if isinstance(prior, list) and all(type(n) is int for n in prior) else set()
            unseen = [uid for uid in uids if uid not in known]
            # Give previously omitted mail priority even on days with >200 arrivals.
            deferred = history.get("deferred-" + scope, []) if isinstance(history, dict) else []
            waiting = set(deferred) if isinstance(deferred, list) and all(type(n) is int for n in deferred) else set()
            older = [uid for uid in unseen if uid in waiting][:MAX_LISTED]
            space = MAX_LISTED - len(older)
            selected = older + ([uid for uid in unseen if uid not in waiting][-space:] if space else [])
            for uid in selected:
                raw = box.read(uid)
                if raw is None:
                    uids.remove(uid)
                    continue
                try:
                    fields = extract_fields(parse_message(raw))
                except Exception:
                    fields = {"unreadable": True, "from": "(couldn't be read)", "subject": "(couldn't be read)", "to": "", "body": ""}
                mail.append({**fields, "uid": uid, "mark": box.mark(uid, raw)})
            warnings = current_warnings(box, uids, mail, seen) if seen is not None else []
    except Exception as e:
        return {"account": account, "problem": describe_failure(e)}
    present = set(uids)
    unseen = [uid for uid in unseen if uid in present]
    listed = {m["uid"] for m in mail}
    return {"account": account, "warnings": warnings, "total": len(uids), "mail": mail, "previous": len(known),
            "deferred": [uid for uid in unseen if uid not in listed],
            "omitted": len(unseen) - len(mail), "scope": scope, "covered": sorted(known | listed)}


def _line(item: dict, kind: str) -> str:
    """Gmail isn't named, as in 1.x, which only cleaned Gmail."""
    return (f"From: {common.display_names(item.get('from'))} | Subject: {common.display_subject(item.get('subject'))}"
            + ("" if kind == "gmail" else f" | {LABELS.get(kind, 'unknown')}"))


def by_domain(entry: dict) -> bool:
    """Whether the nonexistent-domain check caught it. 1.x only gave it a name."""
    return entry.get("check") == "domain" or ("check" not in entry and entry.get("matched_rule") == SPAM_DOMAIN_RULE_NAME)


def rules_listed(config: dict) -> frozenset:
    """Only unique IDs authorize disclosure. Legacy records remain count-only."""
    items = [r for r in config.get("rules", []) if isinstance(r, dict) and isinstance(r.get("id"), str)]
    counts = Counter(r["id"] for r in items)
    return frozenset(r["id"] for r in items if len(r["id"]) == 32 and counts[r["id"]] == 1 and listed_in_digest(r, config))


def monitor_uptime(enabled, alive, started, now):
    if not enabled:
        return "Off"
    if not alive:
        return "Stopped"
    if type(started) not in (float, int) or not 0 < started <= now:
        return "Unavailable"
    start = datetime.fromtimestamp(started, MOUNTAIN_TZ)
    clock = str(start.hour % 12 or 12)
    if start.minute:
        clock += f":{start.minute:02d}"
    clock += "am" if start.hour < 12 else "pm"
    minutes = int((now - started) // 60)
    if minutes >= 60:
        hours = minutes // 60
        duration = f"{hours} hour{'' if hours == 1 else 's'}"
    elif minutes:
        duration = f"{minutes} minute{'' if minutes == 1 else 's'}"
    else:
        duration = "less than a minute"
    return f"Up since {start:%Y-%m-%d} {clock} ({duration})"


def monitoring_lines(rows, uptime):
    lines = []
    for row in rows:
        stamp = "not yet"
        if row["last"]:
            try:
                stamp = datetime.fromtimestamp(row["last"], MOUNTAIN_TZ).strftime("%Y-%m-%d %H:%M")
            except (ValueError, OverflowError, OSError):
                stamp = "unavailable"
        lines.append(f'{row["folder"]}: {row["mode"]}' + (" (overdue)" if row["overdue"] else "") +
                     f' · last successful check {stamp}' + (f' · {row["problem"]}' if row["problem"] else ""))
    return lines + [f"Uptime: {uptime}"]


def build_digest_body(deleted: list[dict], remaining: list[dict], problems: list[str],
                      listed: frozenset = frozenset(), *, monitoring=()) -> str:
    lines = [f"My Spam Sieve v{PROJECT_VERSION} -- Digest ({local_timestamp()})", "", *monitoring]

    def section(title, rows):
        if rows:
            lines.extend([title, "-" * 50, *rows, ""])

    def details(entries, prefix):
        rows = [prefix(e) + _line(e, e.get("account", "gmail")) for e in entries[-MAX_LISTED:]]
        if len(entries) > MAX_LISTED:
            rows.append(f"Showing the newest {MAX_LISTED}.")
        return rows

    def counts(entries):
        return [f"{name}: {n}" for name, n in Counter(printable(e.get("matched_rule")) for e in entries).most_common()]

    issues = list(problems)
    issues += [f'({r["account"].folder} not known) {r["problem"]}' for r in remaining if "problem" in r]
    issues += [f'{r["account"].folder}: {r["omitted"]} new messages not listed yet.' for r in remaining if r.get("omitted")]
    uncertain = [line for line in issues if "Unconfirmed action in " in line]
    other = [line for line in issues if "Unconfirmed action in " not in line]
    if not issues and not any(r.get("mail") for r in remaining):
        lines.extend(["No issues requiring attention.", ""])
    elif monitoring:
        lines.append("")
    section(f"Attention required: {len(other)}", other)
    section(f"Unconfirmed actions: {len(uncertain)}", uncertain)
    fresh = [_line(m, r["account"].kind) for r in remaining for m in r.get("mail", [])]
    section(f"New messages requiring review: {len(fresh)}", fresh)
    previous = [r for r in remaining if r.get("previous")]
    section(f"Previously reported: {sum(r['previous'] for r in previous)}",
            [f'{r["account"].folder}: {r["previous"]}' for r in previous])

    domains = [e for e in deleted if by_domain(e)]
    others = [e for e in deleted if not by_domain(e)]
    hand = [e for e in others if e.get("check") == "hand"]
    auto = [e for e in others if e.get("check") != "hand"]
    for label, permanent in (("DNS Deleted", True), ("DNS Trashed", False)):
        n = sum((e.get("deletion_type") == "permanent") == permanent for e in domains)
        if n:
            section(f"{label}: {n}", [f"{n} spam email{'' if n == 1 else 's'} from nonexistent sender domains (Spam Domain check)"])
    old = [e for e in auto if e.get("deletion_type") == "permanent"]
    section(f"Rule Deleted: {len(old)}", counts(old))
    trashed = [e for e in auto if e.get("deletion_type") != "permanent"]
    each = [e for e in trashed if e.get("rule_id") in listed]
    counted = [e for e in trashed if e.get("rule_id") not in listed]
    section(f"Rule Trashed: {len(each)}", details(each, lambda e: f"rule={printable(e.get('matched_rule'))} | "))
    section(f"Rule Trashed, count only: {len(counted)}", counts(counted))
    section(f"Trashed by you: {len(hand)}", details(hand, lambda e: ""))
    return "\n".join(lines).rstrip() + "\n"


def weekly_due(state):
    try:
        last = datetime.fromisoformat(state["digest"]["at"])
        days = (datetime.now(MOUNTAIN_TZ).date() - last.astimezone(MOUNTAIN_TZ).date()).days
        return days >= 7 or days < 0
    except (TypeError, ValueError, KeyError, OverflowError):
        return True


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
            message["Subject"] = f"My Spam Sieve Digest v{PROJECT_VERSION} - {datetime.now(MOUNTAIN_TZ).strftime('%Y-%m-%d')}"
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


def digest(scheduled=False, sweep_failed=False) -> bool:
    try:
        return _deliver(sweep_failed, scheduled)
    except UserFacingError as error:
        note_state(delivery_problem=str(error))
        raise


def _deliver(sweep_failed, scheduled):
    """Send one digest. The caller holds one_run_at_a_time()."""
    with common.settings_lock():
        config = load_config()
        common.preserve_previous()
    recipient = config.get("digest_recipient")
    if not common.valid_recipient(recipient):
        raise UserFacingError("The digest has nowhere to go. Set exactly one valid recipient address in the control panel's Settings.")

    position = common.diagnostic_position()
    deleted, covered = read_log_entries()
    found, wrong = accounts.load_accounts(config)
    if not accounts.for_digest(found):
        raise UserFacingError("The digest couldn't be sent, because no enabled account is available. Enable Gmail or iCloud in the "
                              "control panel's Settings.")
    state = common.load_state()
    history = state.get("reported", {})
    if not isinstance(history, dict):
        history = {}
    seen = load_seen(checked_with(config))
    remaining = [list_remaining(a, history, seen) for a in found if a.enabled]
    _, mistakes = compile_rules(config.get("rules", []))
    warnings = wrong + mistakes
    for row in remaining:
        warnings.extend(row.get("warnings", []))
    if sweep_failed and not wrong and not any(r.get("problem") for r in remaining):
        warnings.append("The daily sweep did not finish. Check Home and run Sweep now.")
    enabled = sweeper.setting(config)[0]
    alive = enabled and sweeper.running()
    saved = sweeper.details()
    rows = sweeper.monitoring(config, found, saved=saved, alive=alive)
    for row in rows:
        if row["overdue"] or row["problem"] or row["mode"] == "Stopped":
            warnings.append(f'{row["folder"]}: {row["mode"]}' + (" (overdue)" if row["overdue"] else ""))
    attention = warnings or any(r.get("mail") or r.get("problem") or r.get("omitted") for r in remaining)
    if scheduled and config.get("attention_only") is True and not attention and not weekly_due(state):
        return True
    uptime = monitor_uptime(enabled, alive, saved.get("started"), datetime.now(MOUNTAIN_TZ).timestamp())
    body = build_digest_body(deleted, remaining, warnings, rules_listed(config),
                             monitoring=monitoring_lines(rows, uptime))
    with common.settings_lock():
        current = load_config()
        if current != config or accounts.load_accounts(current)[0] != found:
            raise UserFacingError("Digest settings changed. Check Settings and send again. Unreported activity is kept.")
        sender = send(found, recipient.strip(), body)

    clear_log(covered)
    for row in remaining:
        if "scope" in row:
            history[row["scope"]] = row["covered"]
            history["deferred-" + row["scope"]] = row["deferred"]
    note_state(diagnostic_position=position, reported=history, delivery_problem=None,
               digest={"at": datetime.now(timezone.utc).isoformat()})
    count = len(warnings) + sum(bool(r.get("problem")) + bool(r.get("omitted")) for r in remaining)
    print(f"[{local_timestamp()}] Digest v{PROJECT_VERSION} sent to {recipient} from {sender.label}: {len(deleted)} deleted, "
          f"{count} problem(s).")
    return True


def run(wait: float = 0) -> bool:
    with one_run_at_a_time(wait):
        clear_run_log()
        return digest()


if __name__ == "__main__":
    run_safely("Digest", lambda: run(MOMENT if "--wait" in sys.argv[1:] else 0))
