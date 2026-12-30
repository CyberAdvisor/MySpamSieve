"""
Cleans Gmail Spam and iCloud Junk. Run by daily.py, by the control panel's
Sweep now, or by itself:

    python3 sweep.py

sweeper.py runs it as sweep.py --new, which skips messages an earlier sweep
checked and left alone. Every other sweep checks everything.

Each message is checked in this order:
  1. The sender's domain doesn't exist, according to DNS (domain_check.py):
     deleted. This is the only mail that can be deleted permanently, and only
     if config.json's spam_domain_perm_delete is true. Otherwise it goes to
     Trash. Only a definite "does not exist" counts; a failed or uncertain
     lookup never causes a deletion. A dotless domain always goes to Trash.
  2. The first rule that matches (rules.py): moved to Trash, always.
  3. Otherwise it's left alone.

A message that can't be read, or a deletion the mail server doesn't confirm,
is reported and left. If one account fails, the other is still cleaned.

Every deletion is recorded in log.jsonl for the digest, only once confirmed.
A rule that caught something gets today's date as its "last_hit", and the
number it caught is added to its "total_hits".

Version: 3.0.0

Change log:
  - v3.0.0 (2026-12-30): Track successful sweeps and schedule optional weekly reporting.
  - v3.0.0 (2026-12-30): Recheck account, target and permissions. Track confirmed outcomes by rule ID.
  - v2.2.0 (2026-12-29): --new checks only what hasn't been checked with the same rules.
    seen.json remembers which those are, by number only. --wait gives a sweep
    that's already running a moment to finish.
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
import hashlib
import imaplib
import json
import sys
import traceback
from collections import Counter
from datetime import datetime, timezone

import activity
import common
import mailbox_io
import usage
from accounts import load_accounts
from common import (
    MOMENT,
    PROJECT_VERSION,
    SEEN_PATH,
    CannotRecord,
    UserFacingError,
    _write_json,
    append_log,
    changing_config,
    describe_failure,
    extract_fields,
    get_bool_setting,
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
NEW_WAIT = 120  # seconds an automatic sweep waits for another run to finish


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


def clean(box: mailbox_io.Mailbox, rules: list, domain_forever: bool, hits: Counter, checked: set, epoch, batch) -> tuple[int, int, bool]:
    """Clean one account's open Spam folder. Returns (messages there,
    messages deleted, whether deleting worked throughout). Adds what each rule caught to hits.
    Skips the numbers in `checked`, and adds each message it leaves alone. One
    that should have gone but couldn't isn't added, so it's tried again."""
    folder, deleted, blocked, fine = box.account.folder, 0, set(), True
    uids = box.uids()
    batch["uids"] = uids
    checked.intersection_update(uids)
    for uid in uids:
        if uid in checked:
            continue
        raw = box.read(uid)
        if raw is None:
            continue  # it left the folder since the list was made
        batch["results"][uid] = None
        try:
            fields = extract_fields(parse_message(raw))
        except Exception as e:
            logger.warning("A message in %s (number %d) was too malformed to check, so it was left alone: %s", folder, uid, e)
            checked.add(uid)
            continue

        status = domain_status(fields["from"])
        if status == "malformed":
            logger.warning("A sender in %s, %r, has no well-formed domain, so only your rules were used on that message.",
                           folder, printable(fields["from"]))
        if status in ("unregistered", "dotless"):
            name, how = SPAM_DOMAIN_RULE_NAME, "permanent" if domain_forever and status == "unregistered" else "trash"
        else:
            rule = first_match(fields, rules, _too_slow)
            if not rule:
                if status != "unknown" or not sender_domain(fields["from"]):
                    checked.add(uid)
                continue
            name, how = rule.name, "trash"
        if how in blocked:
            continue

        try:
            with common.settings_lock():
                current = load_config()
                common.active_account(box.account, current)
                if how == "permanent" and (current.get("spam_domain_perm_delete") is not True or
                                           current.get("spam_domain_perm_delete_epoch") != epoch):
                    how = "trash"
                if how in blocked:
                    continue
                box.change(uid, raw, how == "permanent")
        except mailbox_io.Gone:
            batch["results"].pop(uid, None)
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
            **({} if status in ("unregistered", "dotless") else
               {"from": fields["from"], "subject": fields["subject"], "rule_id": rule.rule_id}),
            "check": "domain" if status in ("unregistered", "dotless") else "rule",
            "matched_rule": name,
            "deletion_type": how,
            "version": PROJECT_VERSION,
        })
        batch["results"][uid] = "domain" if status in ("unregistered", "dotless") else rule.rule_id
        deleted += 1
        if status not in ("unregistered", "dotless"):
            hits[rule.rule_id] += 1
    return len(uids), deleted, fine and not blocked


def _save_hits(hits: Counter) -> None:
    """Saved even if the run stopped part-way."""
    if not hits:
        return
    try:
        with changing_config() as config:
            for rule_id, caught in hits.items():
                record_rule_hit(config, rule_id, local_date(), caught)
    except Exception as e:
        logger.warning("Could not save what each rule caught to config.json: %s", e)


def checked_with(config: dict) -> str:
    """Changes whenever a message left alone before might be caught now."""
    notes = ("id", "last_hit", "total_hits", "list_in_digest")
    rules = [{k: v for k, v in r.items() if k not in notes} if isinstance(r, dict) else r for r in config.get("rules", [])]
    return hashlib.sha256(json.dumps([PROJECT_VERSION, rules]).encode()).hexdigest()


def load_seen(key: str) -> dict:
    """{account kind: {"address", "validity", "uids"}}. Anything doubtful
    counts as nothing seen, so everything is checked again."""
    try:
        with open(SEEN_PATH, encoding="utf-8") as f:
            seen = json.load(f)
        if seen["checked_with"] == key and isinstance(seen["accounts"], dict):
            return seen["accounts"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {}


def already_checked(seen: dict, box: mailbox_io.Mailbox) -> set:
    """Numbers only mean the same message in the same account, while its
    folder's numbering lasts."""
    try:
        entry = seen[box.account.kind]
        if (entry["address"], entry["validity"], entry["folder"]) == (box.account.address, box.validity, box.spam):
            return {u for u in entry["uids"] if type(u) is int}
    except (KeyError, TypeError):
        pass
    return set()


def _save_seen(key: str, seen: dict) -> None:
    try:
        _write_json({"checked_with": key, "accounts": seen}, SEEN_PATH)
    except OSError as e:
        logger.warning("Could not save which messages have been checked, so the next sweep checks them again: %s", e)


def sweep(new_only: bool = False, requested=None) -> bool:
    """Clean every account that's On. Returns False if anything in either
    was left unfinished. The caller holds one_run_at_a_time()."""
    config = common.refresh_spare()
    if requested is not None and (config.get("sweep_automatically") is not True or
                                  config.get("sweep_automatically_epoch") != requested["epoch"]):
        return True
    rules, mistakes = compile_rules(config.get("rules", []))
    found, wrong = load_accounts(config)
    for text in wrong + mistakes:
        logger.warning("%s", text)
    if not found and not wrong:
        raise UserFacingError("No mail account is set up yet, so nothing was cleaned. Add Gmail or iCloud in the control "
                              "panel's Settings.")
    if not rules and mistakes:
        logger.warning("No working rules are switched on, so only the nonexistent-domain check was used.")
    domain_forever = get_bool_setting(config, "spam_domain_perm_delete")

    results, hits, fine = {}, Counter(), not wrong
    if requested is not None:
        last = common.load_state().get("sweep")
        if isinstance(last, dict) and isinstance(last.get("results"), dict):
            results.update(last["results"])
    key = checked_with(config)
    seen = load_seen(key)
    checked_account = successful = False
    try:
        for account in found:
            if not account.enabled or (requested is not None and
                                       requested["accounts"].get(account.kind) != account.address):
                continue
            try:
                with mailbox_io.opened(account, may_delete=True) as box:
                    checked = already_checked(seen, box) if new_only else set()
                    batch = {"results": {}, "uids": []}
                    try:
                        there, deleted, finished = clean(box, rules, domain_forever, hits, checked, config.get("spam_domain_perm_delete_epoch"), batch)
                        batch["complete"] = finished
                    finally:
                        if "complete" in batch or batch["results"]:
                            activity.record(box=box, batch=batch)
                        removed = [uid for uid, outcome in batch["results"].items() if outcome]
                        seen[account.kind] = {"address": account.address, "validity": box.validity, "folder": box.spam,
                                              "uids": sorted(checked), "removed": sorted(removed)}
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
            checked_account = True
            results[account.kind] = {"there": there, "deleted": deleted}
            print(f"[{local_timestamp()}] Sweep v{PROJECT_VERSION}: {deleted} of {there} message(s) deleted from {account.folder}.")
        successful = checked_account and fine and not mistakes
    finally:
        _save_hits(hits)
        _save_seen(key, seen)
        now = datetime.now(timezone.utc).isoformat()
        updates = {"sweep": {"at": now, "results": results}}
        if new_only:
            updates["auto"] = {"at": now}
        if successful:
            updates["successful_sweep"] = {"at": now}
        note_state(**updates)
    if successful:
        usage.after_sweep()
    return fine


def run(new_only: bool = False, wait: float = 0, queued=None) -> bool:
    with one_run_at_a_time(wait):
        if queued is None:
            return sweep(new_only)
        config = load_config()
        if config.get("sweep_automatically") is not True or config.get("sweep_automatically_epoch") != queued["epoch"]:
            return True
        seen = load_seen(checked_with(config))
        pending = set()
        for kind, request in queued["pending"].items():
            before = seen.get(kind, {})
            if not isinstance(before, dict) or any(before.get(k) != request.get(k) for k in ("address", "validity", "folder")):
                pending.add(kind)
            elif not all(isinstance(before.get(field), list) and all(type(n) is int for n in before[field])
                         for field in ("uids", "removed")):
                pending.add(kind)
            elif set(request["uids"]) - set(before["uids"]) - set(before["removed"]):
                pending.add(kind)
        targets = {kind: queued["pending"][kind]["address"] for kind in pending}
        return sweep(True, {"epoch": queued["epoch"], "accounts": targets}) if pending else True


if __name__ == "__main__":
    new = "--new" in sys.argv[1:]
    run_safely("Sweep", lambda: run(new, NEW_WAIT if new else MOMENT if "--wait" in sys.argv[1:] else 0,
                                   json.load(sys.stdin) if new else None))
