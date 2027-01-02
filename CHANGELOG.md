# Changelog

All notable changes to My Spam Sieve (called Gmail Spam Cleaner, in the MySpammy folder, before 1.1.0) are documented here.

---

## [3.1.1] — 2027-01-02

- Digests and attention alerts now start with each mailbox’s last successful check and the automatic monitor’s uptime. The separate monitoring heading and combined automatic total have been removed. Mail handling and delivery settings are unchanged.

## [3.1.0] — 2027-01-01

- Choose whether all conditions (AND) or any condition (OR) must match in the rule editor. Existing rules keep their behaviour. Exceptions apply to the whole rule in both modes.

## [3.0.2] — 2027-01-01

- Digests report current problems and keep historical warnings in the local diagnostic log. Resolved warnings no longer trigger attention-only emails.

## [3.0.1] — 2026-12-31

- Home shows how long the automatic monitor has been running. The timer resets when the monitor restarts. Reopening Home or reconnecting an account leaves it running.
- Home shows **Off** when automatic sweeping is disabled and **Stopped** when it is enabled but the monitor is no longer running.

## [3.0.0] — 2026-12-31

This release includes a full application review and bug fixes for mail monitoring, rule matching, message removal, settings recovery and digest delivery.

### Home and monitoring

- Home shows why each message stayed in Spam or Junk. **Problems since the last digest** lists operational issues.
- Home, Rules and Settings stay stacked vertically at every window width. Home shows each account’s last successful check and flags overdue checks.
- If a server rejects real-time monitoring, My Spam Sieve checks every 15 minutes and retries the connection. Switching off automatic sweeping cancels pending automatic checks. Daily and manual sweeps remain available.
- The monthly summary shows how much mail still needs review. Each rule shows its last 30 days of catches alongside its lifetime total.

### Mail safety and rules

- The sender’s domain is checked first. A missing or ambiguous sender leaves the message untouched. An unclear recipient blocks rule actions and manual moves.
- Dotless domains always go to Trash. Only confirmed nonexistent dotted domains qualify for permanent deletion when you enable it. Switching it off takes effect immediately. Switching it on takes effect at the next sweep.
- My Spam Sieve verifies a new matching copy in iCloud Trash before removing the original from Junk. It checks interrupted moves before retrying and counts only confirmed actions.
- Address conditions use the email addresses in From and To. Renaming a rule preserves its history. **Try it** reports matches, exceptions, unevaluated messages and how much mail was tested.
- Home, rule previews and the digest hide emoji, invisible characters and decorative symbols in displayed subjects and names. Email addresses remain intact. Subject rules and exceptions check both original and cleaned text.

### Digest, privacy and recovery

- Digests highlight problems and new messages, then summarize previously reported mail. Daily delivery remains the default. You can choose attention-only delivery with a weekly confirmation.
- Only enabled accounts can send to the single validated recipient. If delivery fails, unreported activity stays on your Mac.
- New records for nonexistent-domain removals omit the sender and subject. Support requests open as email drafts with limited diagnostics for you to review and send.
- Weekly usage reporting is on by default. The first successful sweep starts a wait of at least 24 hours. You can [switch reporting off](README.md#usage-reporting) at any time.
- Settings recovery preserves each damaged file separately and switches off permanent deletion and usage reporting.

### Updating

Read [Updating to 3.0](README.md#updating-to-30) before installing. Back up your installation and check the permanent deletion setting. Opening the updated panel starts a sweep and rechecks existing mail.

## [2.2.0] — 2026-12-29

### Added
- **Automatic sweeping:** your mail is swept as soon as junk arrives, usually within a minute. Switch it on in **Settings**; it's off until then. A small program keeps a connection open to each account, and the mail server says when something arrives. It checks only mail it hasn't checked before; the daily run and **Sweep now** still check everything.
- Home and the digest say if automatic sweeping has stopped. The daily run, and opening the control panel, start it again.

### Changed
- A problem that keeps happening is shown once in the digest and on Home, with how often and since when.
- **Trash it**, **Sweep now** and **Send digest now** wait up to 10 seconds for a sweep that's already running, instead of refusing at once.
- Home reads what's left again after a sweep it didn't start.

### Safety
- The connections that wait for mail can't read or change it.
- What may be deleted, and how, hasn't changed. A message that should have been moved but couldn't be is tried again by the next sweep. If there's any doubt about which messages have been checked, all are checked again.

## [2.0.7] — 2026-12-22

### Changed
- iCloud mail moved to Trash is also marked as read, whether a rule, the Spam Domain check or **Trash it** moved it. Mail left in Junk isn't marked, unless a move was started and couldn't be finished. Gmail is unchanged.

## [2.0.6] — 2026-12-17

### Changed
- Opening the control panel starts a sweep, so mail is deleted as soon as you open it. Before, nothing was deleted until you chose **Sweep now**. It happens once each time you open it, and not if no account is on or another sweep or digest is running.

## [2.0.5] — 2026-12-17

### Changed
- Home follows each rule's own switch, as the digest does. A rule's messages are listed only if it's on; otherwise Home shows how many it caught. Messages you moved with **Trash it** are still listed.
- The switch is now called **List each message**, because it covers Home as well as the digest.

## [2.0.4] — 2026-12-17

### Changed
- Home no longer lists messages while **Sweep now** is running. The lists come back with the final results, once the sweep has finished and what's left in Spam and Junk has been read.

## [2.0.3] — 2026-12-17

### Changed
- The control panel shows its version on every screen, under the name. It links to the README.

## [2.0.2] — 2026-12-17

### Removed
- `config.json.example` and `requirements.txt`. The control panel makes `config.json`, and there's nothing to install.

### Fixed
- If `config.json` has gone missing, the control panel offers to put back the last version that worked, instead of starting again with no rules.

## [2.0.1] — 2026-12-17

### Removed
- `credentials.json.example`. New setups don't use that file: app passwords are saved in the Mac's Keychain, from the control panel. If you're updating from 1.x, your own `credentials.json` still works until you've moved its password to the Keychain.

No change to the programs, and nothing to do when updating from 2.0.0.

## [2.0.0] — 2026-12-17

iCloud as well as Gmail, a control panel, and rules that never delete permanently. **Existing setups:** see "Upgrading from 1.x" in the README. Your rules, settings and Shortcuts keep working.

### Added
- **iCloud Junk** is cleaned as well as Gmail Spam, with the same rules.
- **A control panel** in your browser: see what was deleted and what's left, sweep or send the digest at any time, trash single messages, and change rules and settings.
- **Better rules:** several conditions, exceptions, and plain matching (contains, is exactly, is the address) as well as patterns. **Try it** shows what a rule would catch before you save it.
- Each rule can list its messages in the digest or only count them, and shows how many it has caught.
- `daily.py` does the sweep and the digest from one Shortcut. Missed daily runs are reported.
- App passwords are kept in the Mac's Keychain.
- Automated tests, on pretend mail servers.

### Changed
- **Rules only move mail to Trash.** `perm_delete` on a rule is ignored. Permanent deletion is only for nonexistent sender domains, if switched on.
- Rules check From, To and Subject as you see them, so one split over two lines or padded with odd spaces is no longer missed.
- The digest covers both accounts. Its **Rule Deleted** section is now **Rule Trashed, count only**.

### Safety fixes
- The sweep no longer closes the folder in a way that could also remove messages another mail app had marked as deleted.
- A rule whose pattern takes too long to check is left out of that run, instead of holding up the run.
- If `config.json` can't be read, the last version that worked can be put back.

## [1.1.6] — 2026-12-12

The documentation now follows the same layout as the other "My" projects.

### Documentation
- The README starts with an Overview, then How it works, Safety, Using it (rules, examples, the Spam Domain check, the digest, troubleshooting), Upgrading from MySpammy and Development, and ends with Installation, Disclaimer and License.
- Setup moved to a new INSTALL.md, in numbered steps, with an Updating section.
- New DISCLAIMER.md.

### Changed
- Error messages that point to the documentation now name an INSTALL.md step or a README section, such as "INSTALL.md, step 5" or "the Rules section of README.md", instead of the old README section numbers.

## [1.1.5] — 2026-12-12

Documentation only. The README has a tagline under the title, "Free, automatic Gmail spam clean-up for Mac", as in the other "My" projects. No change to the scripts.

## [1.1.4] — 2026-12-12

Documentation only. The README shows the logo as a small icon beside the title, as in the other "My" projects. No change to the scripts.

## [1.1.3] — 2026-12-12

Documentation only. In the README, "Michael Lines" now links to the projects page at [michaellines.fyi/tools](https://michaellines.fyi/tools). No change to the scripts.

## [1.1.2] — 2026-12-12

### Safety fix
- **The Spam Domain check no longer moves real mail to Trash.** It now deletes only when DNS answers that a sender's domain does not exist. Up to 1.1.1 it looked for a website address, so these real senders could be moved to Trash: senders under country suffixes missing from its list (such as `com.cn`, `co.in`, `com.sg`, `co.kr`, `com.hk` and `gov.in`), domains used only for email, and domains with only IPv6 addresses.
- If DNS can't be reached, the check switches itself off for that run and says so in the digest. Your `config.json` rules keep running.

### Documentation
- The README says My Spam Sieve is part of the "My" family of free utilities from Michael Lines.

## [1.1.1] — 2026-12-12

Documentation only. The change log has moved from the README into this file, as in the other "My" projects. No change to the scripts.

## [1.1.0] — 2026-12-12

Renamed **My Spam Sieve**, with a new logo. The digest email now reads "My Spam Sieve" in its subject and first line, and the project folder, GitHub repository and Shortcuts paths are now `MySpamSieve`. **Existing setups:** follow "Upgrading from MySpammy (v1.0.x)" in section 9 of the README.

### Safety fixes
- A rule with a missing or empty `pattern` is now skipped and reported. It used to match, and delete, every message.
- `"enabled": "false"` in quotes now disables a rule instead of running it.
- Each rule's own `perm_delete` is applied, even when two rules share a name.
- A garbled sender address, a trailing dot (`gmail.com.`) or a DNS outage can no longer cause a Spam Domain deletion.

### Reliability
- The Spam folder is found automatically, including on `[Google Mail]/Spam` accounts.
- One unreadable `log.jsonl` line no longer stops the digest.
- `config.json` is saved safely, so a crash mid-save can't break it.
- Anything that stops a run is reported, in plain words, in the next digest's Errors section.
- When Spam holds more than 200 messages, the digest lists the newest 200.

## [1.0.9] — 2026-11-19

`config.json.example` and the README rule examples now include a disabled sample `deep_subdomain_sender` rule that flags sender domains with unusually many subdomain levels.

## [1.0.8] — 2026-11-19

Documentation-only release: README setup steps, Spam Domain wording, file table, and change log history corrected; code docstrings and `requirements.txt` brought in line with current behavior.

## [1.0.7] — 2026-11-19

Senders under common two-part country suffixes (`co.uk`, `com.au`, etc.) are now DNS-checked on the correct domain instead of the suffix itself. Permanent deletion now removes only the matched message. Scanning Spam no longer marks messages as read. The digest's Remaining count shows the true total, errors logged during a digest run carry over to the next digest, and `rule_deleted_summary_only` is validated as `true`/`false`. Removed the unused `state.json`.

## [1.0.6] — 2026-11-19

`__pycache__/` is now gitignored so Python bytecode caches created when the scripts run are never committed.

## [1.0.5] — 2026-08-17

Deletion records, error logs, sweep completion lines, and digest email subjects and bodies now identify the running version.

## [1.0.4] — 2026-08-17

Spam Domain matches now honor `spam_domain_perm_delete`, which defaults to recoverable Trash moves. DNS resolver failures are now treated as inconclusive unless the resolver explicitly reports that the domain does not exist.

## [1.0.3] — 2026-08-17

Consolidated to a single project folder (`~/Documents/Projects/MySpammy`); removed the separate runtime/development copies.

## [1.0.2] — 2026-08-17

Replaced Lingon scheduling with daily macOS Shortcuts automations.

## [1.0.1] — 2026-08-13

Removed unused code (`rules_need_body()`) and documented the DNS check's limitations.
