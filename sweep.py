"""
Cleans Gmail Spam and iCloud Junk. Run by daily.py, by the control panel's
Sweep now, or by itself:

    python3 sweep.py

Each message is checked in this order:
  1. The sender's domain doesn't exist, according to DNS (domain_check.py):
     deleted. This is the only mail that can be deleted permanently, and only
     if config.json's spam_domain_perm_delete is true. Otherwise it goes to
     Trash. Only a definite "does not exist" counts; a failed or uncertain
     lookup never causes a deletion.
  2. The first rule that matches (rules.py): moved to Trash, always.
  3. Otherwise it's left alone.

A message that can't be read, or a deletion the mail server doesn't confirm,
is reported and left. If one account fails, the other is still cleaned.

Every deletion is recorded in log.jsonl for the digest, only once confirmed.
A rule that caught something gets today's date as its "last_hit", and the
number it caught is added to its "total_hits".

Version: 2.0.0

Change log:
  - v2.0.0 (2026-12-17): Cleans iCloud Junk as well as Gmail Spam. Rules only move mail to
    Trash; a rule's perm_delete is ignored. Only one sweep or digest runs at
    a time. last_hit dates no longer overwrite settings changed meanwhile.
  - v1.1.2 (2026-12-12): Docstring and comments describe the Spam Domain
    check's new rule: only a DNS "does not exist" (NXDOMAIN) answer counts.
  - v1.1.0 (2026-12-12): Each matched rule's own perm_delete is applied
    (a rule sharing its name with a perm_delete rule could be permanently
    deleted). A malformed sender domain is logged and skipped by the Spam
    Domain check; config.json rules still apply. The Spam folder is found
    by its \\Junk flag. last_hit dates are saved even if the run stops
    part-way. Anything that stops the run is recorded in errors.log in
    plain words, so the next digest reports it.
  - v1.0.8 (2026-11-19): Docstring now describes per-rule perm_delete and
    drops reasoning left over from the earlier deletion policy.
  - v1.0.7 (2026-11-19): Fetch with BODY.PEEK[] so scanning Spam no longer
    marks messages as read. Sender domains are lowercased before the Spam
    Domain check so the per-run cache treats case variants as one domain.
    Reads spam_domain_perm_delete via common.get_bool_setting().
  - v1.0.5 (2026-08-17): Include the release version in deletion records and
    the completion line captured by run.log.
  - v1.0.4 (2026-08-17): Honor spam_domain_perm_delete for Spam Domain
    matches; the default now follows the documented recoverable Trash policy.
"""
import imaplib
import traceback
from collections import Counter
from datetime import datetime, timezone

import mailbox_io
from accounts import Account, load_accounts
from common import (
    PROJECT_VERSION,
    CannotRecord,
    UserFacingError,
    append_log,
    changing_config,
    describe_failure,
    extract_fields,
    get_bool_setting,
    keep_last_good,
    load_config,
    local_date,
    local_timestamp,
    logger,
    note_state,
    one_run_at_a_time,
    parse_message,
    printable,
    record_rule_hit,
    run_safely,
    sender_domain,
)
from domain_check import check_domain_registration
from rules import Rule, compile_rules, first_match

SPAM_DOMAIN_RULE_NAME = "Spam Domain"


def domain_status(sender: str) -> str:
    """check_domain_registration()'s verdict on a sender. Only
    "unregistered" may lead to a deletion."""
    domain = sender_domain(sender)
    if not domain:
        return "unknown"
    try:
        return check_domain_registration(domain)
    except Exception as e:
        logger.warning("Domain check errored unexpectedly for domain '%s': %s", printable(domain), e)
        return "unknown"


def _too_slow(rule: Rule) -> None:
    logger.warning('The rule "%s" took too long on one message, so it was not used for the rest of this run. Simplify its '
                   "pattern: avoid repeats inside repeats, such as (a+)+.", rule.name)


def clean(box: mailbox_io.Mailbox, rules: list, domain_forever: bool, hits: Counter) -> tuple[int, int, bool]:
    """Clean one account's open Spam folder. Returns (messages there,
    messages deleted, whether deleting worked throughout). Adds what each rule caught to hits."""
    folder, deleted, blocked, fine = box.account.folder, 0, set(), True
    uids = box.uids()
    for uid in uids:
        raw = box.read(uid)
        if raw is None:
            continue  # it left the folder since the list was made
        try:
            fields = extract_fields(parse_message(raw))
        except Exception as e:
            logger.warning("A message in %s (number %d) was too malformed to check, so it was left alone: %s", folder, uid, e)
            continue

        status = domain_status(fields["from"])
        if status == "malformed":
            logger.warning("A sender in %s, %r, has no well-formed domain, so only your rules were used on that message.",
                           folder, printable(fields["from"]))
        if status == "unregistered":
            name, how = SPAM_DOMAIN_RULE_NAME, "permanent" if domain_forever else "trash"
        else:
            rule = first_match(fields, rules, _too_slow)
            if not rule:
                continue
            name, how = rule.name, "trash"
        if how in blocked:
            continue

        try:
            if how == "permanent":
                box.delete_forever(uid)
            else:
                box.to_trash(uid, raw)
        except mailbox_io.Gone:
            continue
        except mailbox_io.CannotDelete as e:
            logger.error("%s", e)
            blocked.add(how)
            continue
        except imaplib.IMAP4.abort:
            raise
        except imaplib.IMAP4.error as e:
            logger.warning("A message in %s couldn't be deleted (%s), so it was left there and isn't counted. The next run "
                           "tries again.", folder, e)
            fine = False
            continue

        append_log({
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "account": box.account.kind,
            "uid": str(uid),
            "from": fields["from"],
            "subject": fields["subject"],
            "check": "domain" if status == "unregistered" else "rule",
            "matched_rule": name,
            "deletion_type": how,
            "version": PROJECT_VERSION,
        })
        deleted += 1
        if status != "unregistered":
            hits[name] += 1
    return len(uids), deleted, fine and not blocked


def _save_hits(hits: Counter) -> None:
    """Saved even if the run stopped part-way."""
    if not hits:
        return
    try:
        with changing_config() as config:
            for name, caught in hits.items():
                record_rule_hit(config, name, local_date(), caught)
    except Exception as e:
        logger.warning("Could not save what each rule caught to config.json: %s", e)


def sweep() -> bool:
    """Clean every account that's On. Returns False if anything in either
    was left unfinished. The caller holds one_run_at_a_time()."""
    config = load_config()
    keep_last_good(config)
    rules, mistakes = compile_rules(config.get("rules", []))
    found, wrong = load_accounts(config)
    for text in wrong + mistakes:
        logger.warning("%s", text)
    if not found and not wrong:
        raise UserFacingError("No mail account is set up yet, so nothing was cleaned. Add Gmail or iCloud in the control "
                              "panel's Settings.")
    if not rules:
        logger.warning("No working rules are switched on, so only the nonexistent-domain check was used.")
    domain_forever = get_bool_setting(config, "spam_domain_perm_delete")

    results, hits, fine = {}, Counter(), not wrong
    try:
        for account in found:
            if not account.enabled:
                continue
            try:
                with mailbox_io.opened(account, may_delete=True) as box:
                    there, deleted, finished = clean(box, rules, domain_forever, hits)
            except CannotRecord:
                raise
            except Exception as e:  # the other account is still cleaned
                reason = describe_failure(e)
                if not isinstance(e, UserFacingError):
                    traceback.print_exc()
                logger.error("%s", reason)
                print(f"[{local_timestamp()}] {reason}")
                results[account.kind] = {"problem": reason}
                fine = False
                continue
            fine = fine and finished
            results[account.kind] = {"there": there, "deleted": deleted}
            print(f"[{local_timestamp()}] Sweep v{PROJECT_VERSION}: {deleted} of {there} message(s) deleted from {account.folder}.")
    finally:
        _save_hits(hits)
        note_state(sweep={"at": datetime.now(timezone.utc).isoformat(), "results": results})
    return fine


def run() -> bool:
    with one_run_at_a_time():
        return sweep()


if __name__ == "__main__":
    run_safely("Sweep", run)
