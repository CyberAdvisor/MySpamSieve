"""
Scans the Gmail Spam folder over IMAP and deletes any message matching an
enabled rule in config.json. Intended to run once a day via a scheduled
automation.

Before config.json rules are checked at all, every message's sender domain
is checked via DNS: if DNS confirms the domain does not exist (NXDOMAIN),
or the domain has no dot and so can't be a real domain, the
message is hardcoded-flagged as "Spam Domain". Whether that match moves the
message to Trash or permanently deletes it is controlled by
config.json's spam_domain_perm_delete setting, which defaults to Trash. If
the check is inconclusive (DNS error, unexpected failure), the message is
NOT flagged on that basis alone; it falls through to normal config.json rule
matching instead. A lookup failure must never cause a deletion by itself.

Messages matched by a config.json rule go to Trash by default (see
common.trash_message), giving a 30-day recovery window in case a rule is
too broad. A rule can opt into permanent deletion with "perm_delete": true
(see common.permanently_delete_message).

Every deletion is appended to log.jsonl for digest.py to summarize later.
Connection and per-message errors go to errors.log rather than stopping
the run.

Each config.json rule that matches at least one message during a run gets
its "last_hit" field set to today's date (Mountain Time). config.json is
only rewritten if at least one rule was actually hit this run, to avoid
needless diffs on days with no matches. This does not apply to the
hardcoded Spam Domain check, which has no config.json entry.

Version: 1.1.2

Change log:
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
from datetime import datetime, timezone

from common import (
    load_config,
    compile_rules,
    get_imap_connection,
    parse_message,
    extract_fields,
    match_rule,
    get_bool_setting,
    email_address,
    trash_message,
    permanently_delete_message,
    append_log,
    logger,
    PROJECT_VERSION,
    local_timestamp,
    local_date,
    save_config,
    record_rule_hit,
    select_spam_folder,
    run_safely,
)
from domain_check import check_domain_registration

SPAM_DOMAIN_RULE_NAME = "Spam Domain"


def sender_domain(from_header: str) -> str:
    """Extract the domain portion of the sender's email address,
    lowercased (domains are case-insensitive), or '' if it can't be
    determined."""
    addr = email_address(from_header)
    if "@" not in addr:
        return ""
    return addr.split("@", 1)[1].strip().lower()


def run():
    config = load_config()
    rules = compile_rules(config)
    spam_domain_perm_delete = get_bool_setting(config, "spam_domain_perm_delete")

    if not rules:
        logger.warning("No enabled/valid config.json rules found -- only the hardcoded Spam Domain check will run.")

    imap = get_imap_connection()
    deleted_count = 0
    total_count = 0
    today = local_date()
    config_changed = False

    try:
        spam_folder = select_spam_folder(imap)

        status, data = imap.uid("search", None, "ALL")
        if status != "OK":
            raise RuntimeError(f"IMAP search of {spam_folder} failed (status={status})")

        uids = data[0].split()
        total_count = len(uids)

        for uid in uids:
            status, msg_data = imap.uid("fetch", uid, "(BODY.PEEK[])")
            if status != "OK" or not msg_data or msg_data[0] is None:
                logger.warning("Failed to fetch message UID %s", uid.decode())
                continue

            try:
                raw_bytes = msg_data[0][1]
                msg = parse_message(raw_bytes)
                fields = extract_fields(msg)
            except Exception as e:
                # Belt and suspenders: extract_fields already guards each
                # field individually, but this catches anything still
                # unforeseen (e.g. a malformed MIME structure that breaks
                # parse_message itself) so one bad message can't abort the
                # whole run.
                logger.warning("Failed to process message UID %s, skipping: %s", uid.decode(), e)
                continue

            # Hardcoded check first, ahead of any config.json rule. Only an
            # explicit "unregistered" result (domain does not exist) counts
            # -- "unknown" (check failed for any other reason) falls through
            # to normal rule matching below rather than being treated as spam.
            domain = sender_domain(fields["from"])
            try:
                registration_status = check_domain_registration(domain) if domain else "unknown"
            except Exception as e:
                logger.warning("Domain check errored unexpectedly for domain '%s': %s", domain, e)
                registration_status = "unknown"

            if registration_status == "malformed":
                logger.warning(
                    "Message UID %s: sender %r has no well-formed domain, so the Spam Domain "
                    "check skipped it; config.json rules still apply", uid.decode(), fields["from"],
                )

            is_spam_domain = registration_status == "unregistered"
            rule = None
            if is_spam_domain:
                matched_rule = SPAM_DOMAIN_RULE_NAME
            else:
                rule = match_rule(fields, rules)
                matched_rule = rule.name if rule else None

            if matched_rule:
                # Spam Domain matches use the global deletion setting. Config
                # rules go to Trash by default, but permanently delete if the
                # rule that matched has "perm_delete": true.
                if is_spam_domain:
                    should_perm_delete = spam_domain_perm_delete
                else:
                    should_perm_delete = rule.perm_delete

                if should_perm_delete:
                    deletion_succeeded = permanently_delete_message(imap, uid)
                    deletion_type = "permanent"
                else:
                    deletion_succeeded = trash_message(imap, uid)
                    deletion_type = "trash"

                if not deletion_succeeded:
                    logger.warning(
                        "Failed to delete message UID %s (%s deletion did not confirm OK) -- "
                        "not counted as deleted", uid.decode(), deletion_type,
                    )
                    continue

                append_log({
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "uid": uid.decode(),
                    "from": fields["from"],
                    "subject": fields["subject"],
                    "matched_rule": matched_rule,
                    "deletion_type": deletion_type,
                    "version": PROJECT_VERSION,
                })
                deleted_count += 1

                # Track last_hit for config.json rules only -- the hardcoded
                # Spam Domain check (is_spam_domain) has no config.json
                # entry to update.
                if not is_spam_domain:
                    if record_rule_hit(config, matched_rule, today):
                        config_changed = True

    finally:
        # Saved here so last_hit dates survive a run that stops part-way.
        if config_changed:
            try:
                save_config(config)
            except Exception as e:
                logger.warning("Could not save last_hit dates to config.json: %s", e)
        try:
            imap.close()
        except Exception:
            pass
        try:
            imap.logout()
        except Exception:
            pass

    print(
        f"[{local_timestamp()}] Sweep v{PROJECT_VERSION} complete: "
        f"{deleted_count} message(s) deleted out of {total_count} in spam."
    )


if __name__ == "__main__":
    run_safely("Sweep", run)
