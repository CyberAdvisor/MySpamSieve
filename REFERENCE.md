# My Spam Sieve technical reference

[User guide](README.md) · [Installation](INSTALL.md) · [Recovery and older versions](UPGRADING.md)

Use the control panel for everyday changes. These notes cover the files behind it, advanced rules and local diagnostics.

## Configuration

Keep the installation folder and its backups private. The app stores settings in `config.json` and app passwords in the Mac’s Keychain. The panel refreshes `config.last-good.json` after a valid save. An older installation may still depend on `credentials.json` until you [move its password into Keychain](UPGRADING.md#steps-to-update).

| Setting | Effect |
| --- | --- |
| `usage_reporting` | Defaults to on when absent. Set to `false` to disable [weekly reporting](README.md#usage-reporting). Invalid values suppress reporting. |
| `sweep_automatically` | Set to `true` to watch enabled accounts between daily sweeps. |
| `attention_only` | Set to `true` for [attention-only delivery](README.md#the-digest). The default is daily. |
| `digest_recipient` | One email address. Only enabled accounts can send. Gmail is tried first, with iCloud available if connection or sign-in fails before sending. |
| `spam_domain_perm_delete` | Defaults to `false`. See [Safety](README.md#safety) before changing this. |

Use JSON booleans without quotes. If you edit files directly, pause automation, let any sweep finish and make a private backup first. Keep the existing account entries and rule IDs.

## Rule examples

The panel’s [rule editor](README.md#rules) saves each rule as an object in the `rules` array. For example, this rule matches a subject phrase except when the From address belongs to Library Friends.

```json
{
  "name": "Prize offers",
  "enabled": true,
  "list_in_digest": false,
  "all": [
    {"field": "subject", "match": "contains", "pattern": "free prize"}
  ],
  "except": [
    {"field": "from", "match": "address", "pattern": "events@example.org"}
  ]
}
```

Use `"all"` for AND or replace it with `"any"` for OR. Each takes a nonempty list of conditions. A rule containing both keys is skipped. Any matching exception blocks the entire rule. Single-condition and existing `"all"` rules need no conversion. Versions through 3.0.2 cannot run `"any"` rules. Before rolling back, keep a backup of your current settings and restore the matching earlier settings with the earlier app.

The available fields are `from`, `to`, `subject` and `body`. Match types are `contains`, `is`, `address` and `regex`. On From and To, `address` compares parsed addresses. On Subject or Message text, it searches for a complete address within the text. With other match types, a From or To field includes the display name. Subject matching uses the original text and a copy with emoji and invisible characters removed. The panel and digest also hide decorative symbols in subjects and mail display names. This extra formatting happens only for display, so a rule or exception can match an original symbol. A display name that becomes empty leaves the address visible. The body check searches plain text and HTML parts.

A missing `match` defaults to `regex`. The older single-condition form still accepts `field` and `pattern` on the rule itself. Let the app maintain `id`, `last_hit` and `total_hits`. Older records that can’t be linked reliably to a rule remain count-only.

### Patterns

Choose **matches pattern** for a Python regular expression. Patterns ignore case. Use **Try it** to check real examples before saving. Invalid rules are skipped and reported. A pattern that takes too long is skipped for the rest of that sweep.

| Example in the panel | What it matches |
| --- | --- |
| `free.*(gift\|prize)` | “free” followed by “gift” or “prize” |
| `\bwin\b` | “win” as a whole word, without matching “window” |
| `one.?time (offer\|deal)` | “one-time offer” or “one time deal” |
| `bitcoin.*(wallet\|payment\|address)` | “bitcoin” followed by one of the three terms |

In JSON, double each backslash. The panel pattern `\bwin\b` becomes `"\\bwin\\b"`. A broad pattern can catch legitimate mail. To narrow the match, add an exception or use AND with an additional condition.

## The Spam Domain check

The domain check uses the mailbox in a single **From** header. Missing, repeated, malformed or multiple sender addresses leave the message untouched. A separate Sender address or a server listed in Received cannot replace the author’s address for this check. Display names and To headers have no bearing on which domain is checked.

Recipient validation happens only after the domain check leaves a message for rules. Ambiguous recipients block rules and manual moves, and **Try it** counts those messages as unevaluated. Multiple recipients in one valid To header and an absent To header are allowed.

A well-formed domain without a dot sends the message to Trash. The check ignores a trailing dot and converts international domains to their ASCII form.

For a dotted domain the app looks up the base domain. For example, it checks `example.org` for `mail.example.org`. The list of multi-part suffixes in [domain_check.py](domain_check.py) accounts for names like `example.co.uk`. An unlisted suffix can cause the app to check only the suffix and miss a nonexistent domain. A domain can exist without a website.

The app queries the DNS resolver listed in `/etc/resolv.conf` and checks known domains before trusting a negative response. A timeout or inconclusive answer lets ordinary rules run. The app caches results for one sweep. Automatic monitoring retries inconclusive checks at the next automatic sweep or scheduled folder check.

If the domain check repeatedly switches off, check whether your network or VPN blocks DNS queries. The other rules continue to run.

## Monitoring and mail handling

The panel and daily Shortcut perform full sweeps. The monitor groups arrivals for five seconds and spaces automatic starts by at least 30 seconds. A follow-up handles new arrivals during the opening sweep. After a connection drops, the monitor checks the folder again on reconnect. See [monitoring modes](README.md#automatic-sweeping).

Reading mail leaves its read status alone. An iCloud move marks the message read before copying it to Trash. An interrupted move can leave a read message in Junk. Before copying, the app checks how Trash numbers new messages. It verifies the new message number and reads back the contents. If iCloud supplies no copy receipt, only one matching new message can qualify. An older identical message cannot qualify.

The app saves pending moves in `state.json` using a message fingerprint, folder and message numbers, and the reason for the move. It saves no message text in the pending record. Keep this file with your installation. On the next sweep, My Spam Sieve checks incomplete moves, including manual ones. It reuses a verified copy or retries if the copy is absent. If the original has already left Junk after a removal attempt, the app verifies the recorded Trash copy before counting the move. Uncertain actions appear separately on Home and in the digest. If a rule no longer matches, review the message in your mail app.

## Weekly count

Successful full and automatic sweeps share a single schedule in `state.json`. The app records the next eligible time before starting a separate helper. The helper rechecks the preference and uses a single HTTPS GET without a cookie, referrer, user-specific identifier, redirect or JavaScript. The count path identifies the app and version. The fixed client header also identifies the platform as Mac. The local schedule and the time the setting was re-enabled stay on the Mac.

Count attempts are spaced at least seven days apart while local state is intact. Restoring an older backup or losing state can change the schedule. Off switches, offline Macs, filtering and shared connections can all affect the estimate. Weekly totals cannot establish the number of distinct people.

## Diagnostics

The optional `debug_spam.py` script connects to **live mail** using read-only access. It can display sensitive information. Keep its output private. Use **Try it** for a single proposed rule. The commands below require a source checkout that includes the script.

```bash
cd ~/Documents/Projects/MySpamSieve && python3 debug_spam.py
```

To inspect a particular message, append its number, for example `python3 debug_spam.py 42`.

## Development

GitHub Actions runs the isolated test suite on macOS for pushes to `main` and pull requests. It uses simulated services and has no deployment step.

```bash
sandbox=$(mktemp -d) && HOME="$sandbox" TMPDIR="$sandbox" PYTHONPYCACHEPREFIX="$sandbox/cache" python3 -B -m unittest discover -q -s tests -t .
```

Standard library only. Runs on Python 3.9 or later (the Command Line Tools version). The tests use pretend mail servers, a pretend Keychain and pretend DNS, on a copy in a temporary folder, and can't connect to anything outside your Mac. One compares the sweep with the real 1.1.6, and is skipped if that tag isn't in your copy's git history.

Every release raises `VERSION`, adds a section to `CHANGELOG.md`, and adds a `Change log:` entry to each changed script, and its git tag (`vX.Y.Z`) matches `VERSION`.

| File | Purpose |
|---|---|
| `usage.py` | Optional weekly count after a successful sweep |
| `daily.py` | Daily sweep and digest delivery decision |
| `activity.py` | Monthly totals and rolling rule history in local state |
| `sweeper.py` | Automatic sweeping: runs the sweep as soon as junk arrives |
| `sweep.py` | Cleans Spam and Junk: the Spam Domain check first, then your rules |
| `digest.py` | Sends the digest |
| `panel.py`, `web/` | The control panel |
| `debug_spam.py` | Shows what the sweep would do; deletes nothing |
| `rules.py` | Checks rules and matches them |
| `accounts.py`, `keychain.py` | Your accounts, and their app passwords in the Keychain |
| `mailbox_io.py` | The only code that can change mail |
| `domain_check.py` | The DNS check behind the Spam Domain check |
| `common.py` | Shared code: settings, message parsing, logs |
| `tests/` | The tests |
| `config.json` | Your rules and settings (made by the control panel; never share or commit it) |
| `log.jsonl`, `state.json`, `seen.json`, `sweeper.json` | Deletions since the last digest, check times, activity counts, reported and checked message IDs, reasons for keeping messages (codes and message fingerprints in `seen.json`, without message text), and the automatic monitor’s start time and connection status (managed automatically) |
| `errors.log`, `run.log` | Diagnostic history retained locally across digests, and output from recent runs. The digest saves a position in state.json for Home. errors.log grows as warnings accumulate and has no automatic expiry. |
