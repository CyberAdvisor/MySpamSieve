# <img src="images/logo.svg" alt="" width="32" height="32" align="top"> My Spam Sieve

**Free, automatic Gmail spam clean-up for Mac**

My Spam Sieve cleans out your Gmail Spam folder and emails you a daily digest, so you only look through Spam when something real may be in it. Rules you write, plus an automatic check for sender domains that don't exist, move confirmed spam to Trash; the digest tells you what went and what's left.

It is part of the "My" family of free utilities from [Michael Lines](https://michaellines.fyi/tools). Unlike most of the others, it is not a hosted web app: it runs on your Mac, from macOS Shortcuts.

Formerly called **MySpammy** (Gmail Spam Cleaner). If you set it up under that name, see [Upgrading from MySpammy](#upgrading-from-myspammy). [CHANGELOG.md](CHANGELOG.md) lists what has changed in each version.

---

## Overview

- **Platform:** Mac, run once a day by macOS Shortcuts
- **Mail:** Gmail, over IMAP and SMTP with an app password: no Google Cloud project, no OAuth
- **Matching:** your own regex rules, after an automatic check for sender domains that don't exist
- **Deletion:** to Trash by default (recoverable for 30 days); permanent only where you turn it on
- **Report:** a daily digest email of what was deleted and what's still in Spam
- **Dependencies:** none: Python 3.9 standard library
- **Version:** 1.1.6

---

## Why this exists

Gmail's spam filter catches a lot, but it isn't perfect: every few days a legitimate email ends up in Spam. The only way to catch that is to look through the Spam folder, which can mean wading through up to 100 spam messages a day to make sure nothing real got buried there.

My Spam Sieve cuts that job down. Confirmed spam is deleted automatically, so there's far less to look through by hand. The digest goes a step further: it shows what was deleted and what's still in Spam, so on days when there's nothing worth reviewing, you can tell at a glance and skip the Spam folder entirely.

## How it works

Once a day, `sweep.py` reads every message in your Gmail Spam folder:

1. **Spam Domain check.** It looks up the sender's domain in DNS. If DNS answers that the domain does not exist, the message is deleted as `Spam Domain` and no rules are checked. See [The Spam Domain check](#the-spam-domain-check).
2. **Your rules.** Otherwise, your rules in `config.json` are checked in order, and the first one that matches decides. See [Rules](#rules).
3. **Deletion.** A match is moved to Trash, or permanently deleted if that rule (or, for the Spam Domain check, `spam_domain_perm_delete`) says so. Each deletion is recorded in `log.jsonl` only after Gmail confirms it.

Later the same day, `digest.py` emails you a summary of the deletions since the last digest and of everything still in Spam, then starts a fresh log. `debug_spam.py` shows what the sweep would do, without deleting anything.

## Safety

- **Rule matches go to Trash by default** (recoverable for 30 days), so a rule that's too broad is recoverable, not catastrophic. A rule can opt into **permanent deletion** with `"perm_delete": true`; do this only for rules you're sure can't catch real mail.
- **The Spam Domain check always runs.** Whether it moves to Trash or deletes permanently is set by `spam_domain_perm_delete` in `config.json`, which defaults to `false` (Trash).
- The Spam Domain check only deletes when DNS explicitly answers "this domain does not exist" (NXDOMAIN) while DNS is known to be working. A failed or inconclusive lookup, or a malformed sender address, never causes a deletion by itself.
- A rule with an invalid `field`, a missing, empty or invalid `pattern`, or an `enabled` value other than `true`/`false` is skipped and reported in `errors.log`; it is never run anyway, and it never stops the other rules.
- Any true/false setting with an invalid value is treated as `false`, the safer choice, so a typo can never turn on permanent deletion.
- Reading Spam never marks messages as read: all three scripts fetch without changing a message's read/unread state.
- The Spam folder is found by Gmail's own Spam marker, so accounts whose folders are called `[Google Mail]/...` work too.
- `credentials.json` gives access to your mail. Keep it out of version control (it is gitignored), and revoke the app password from your Google account if it is ever exposed.

---

## Using it

To set it up, see [INSTALL.md](INSTALL.md). After that, the work is writing and tuning rules.

### Rules

Rules live in `config.json`, in the `rules` list. Each rule matches a regex against one field of the message:

```json
{
  "name": "unique_short_name",
  "enabled": true,
  "field": "subject",
  "pattern": "some.*regex",
  "perm_delete": false
}
```

- `name`: give every rule a different name. `last_hit` and the digest go by name, so two rules with the same name are reported in `errors.log` (each still uses its own `perm_delete`).
- `field`: one of `subject`, `from`, `to`, `body`.
- `pattern`: a Python regex, matched case-insensitively, anywhere in the field (not anchored to the whole string). Required: a rule with a missing or empty pattern is skipped and reported, never run, because an empty pattern would match every message.
- `enabled`: set `false` to keep a rule without running it. Write `true` or `false` without quotes; any other value (such as `"false"` in quotes) is reported, and the rule is treated as disabled.
- `perm_delete` (optional, default `false`): if `true`, a match is **permanently deleted** instead of moved to Trash, with no 30-day recovery. Leave it off unless you're sure the rule can't catch real mail.
- `last_hit` (set automatically; don't edit it): the date (Mountain Time) `sweep.py` last saw this rule match. `config.json` is only rewritten on days a rule matched, so a rule with an old or missing `last_hit` may no longer be needed.

**Watch out:** the `from` and `to` fields are the whole header, such as `Some Name <a@domain.com>`, not just the address. A pattern anchored with `$` to end at the domain won't match, because of the trailing `>`. Leave patterns unanchored unless you mean to match the `>`.

**Settings outside `rules`:**

- `digest_recipient`: your real email address. The digest refuses to send to the placeholder `you@example.com`.
- `rule_deleted_summary_only` (optional, default `false`): if `true`, the digest's **Rule Deleted** section shows a count per rule (such as `Top Stories: 2`) instead of each message's From and Subject. **Rule Trashed** is always listed in full.
- `spam_domain_perm_delete` (optional, default `false`): whether Spam Domain matches are permanently deleted (`true`) or moved to Trash (`false`). See [The Spam Domain check](#the-spam-domain-check).

### Rule examples

Patterns to adapt, by field. All match case-insensitively and anywhere in the field unless anchored.

**Subject**

```json
{"name": "prize_bait", "enabled": true, "field": "subject", "pattern": "free.*(gift|prize|money)"}
{"name": "won_notification", "enabled": true, "field": "subject", "pattern": "you.?ve won"}
{"name": "urgent_pressure", "enabled": true, "field": "subject", "pattern": "urgent.*action.*required"}
{"name": "fake_payment", "enabled": true, "field": "subject", "pattern": "\\$\\d+[,.]?\\d*\\s*(million|k|reward)"}
{"name": "account_verify", "enabled": true, "field": "subject", "pattern": "verify your account"}
{"name": "explicit_content", "enabled": true, "field": "subject", "pattern": "fuck|pussy|erection secret"}
```

**From**

```json
{"name": "known_spam_domains", "enabled": true, "field": "from", "pattern": "@(shady-domain1|shady-domain2)\\.(com|net)"}
{"name": "suspicious_tld", "enabled": true, "field": "from", "pattern": "@.*\\.(xyz|top|click|info)"}
{"name": "deep_subdomain_sender", "enabled": true, "field": "from", "pattern": "@(?:(?:[a-z0-9-]+\\.){4,}[a-z0-9-]+(?<!\\.uk)(?<!\\.au)|(?:[a-z0-9-]+\\.){5,}(?:uk|au))(?![a-z0-9.-])"}
```

`deep_subdomain_sender` flags sender domains with four or more dots (such as `x@6ucmmwrh75.sys3177.sys1400.scoutsidered.nl`), or five or more for domains ending in `.uk` or `.au`, where real addresses like `news@em.mail.example.co.uk` (four dots) already use an extra level. Only the part after the `@` counts, so dots in the sender's name (`john.q.public@...`) don't matter.

**Body**

```json
{"name": "click_here_bait", "enabled": true, "field": "body", "pattern": "click here (now|immediately|to)"}
{"name": "crypto_wallet", "enabled": true, "field": "body", "pattern": "bitcoin.*(wallet|payment|address)"}
{"name": "one_time_offer", "enabled": true, "field": "body", "pattern": "one.?time (offer|deal)"}
{"name": "decoy_filler_text", "enabled": true, "field": "body", "pattern": "Top Stories of the Day:.*-----"}
```

`decoy_filler_text` is worth explaining: some spam includes a word-salad `text/plain` part to defeat text filters, while the real content (a tracking link, the actual pitch) sits in the `text/html` part. The `body` field searches both parts, so a rule aimed at the decoy text still catches these.

Tips for writing your own:

- `\b` (word boundary) stops a term matching inside other words: `\bwin\b` won't match "window".
- `.*` between words allows anything, including nothing: `free.*prize` matches "free prize" and "free trip and prize".
- `|` means "or"; group with parentheses: `(bitcoin|crypto|wallet)`.
- Escape special characters: `.` → `\.`, `$` → `\$`, `?` → `\?`. In JSON, double the backslashes (`\\.`, not `\.`).
- Start narrow. Run `debug_spam.py` now and then to see what's still in Spam and which patterns repeat, then add rules one at a time rather than broad catch-alls that risk catching real mail.

### The Spam Domain check

Before any rule is checked, `sweep.py` looks up the sender's domain in DNS (see `domain_check.py`). If the domain **does not exist** (DNS answers "no such domain", NXDOMAIN), or has no dot in it and so can't be a real domain, the message is deleted, as `Spam Domain`, and no rules are checked for it. It exists because a From address at a domain that doesn't exist is close to certain evidence of spam: no real sender uses one. Testing showed it catches most made-up-domain spam that regex rules struggle with.

**What gets looked up.** The check reduces the sender's domain to the registrable domain: normally the last two labels (`mail.spam.xyz` becomes `spam.xyz`). For common two-part country suffixes (`co.uk`, `org.uk`, `com.au`, `net.au`, `co.nz` and a few others listed in `MULTI_PART_SUFFIXES` in `domain_check.py`) it keeps three, so `mail.example.co.uk` is checked as `example.co.uk`. The list is short and kept by hand. A suffix that isn't on it is harmless: for a sender at `mail.alibaba.com.cn` the check looks up `com.cn`, which exists, so the sender is never flagged; a made-up domain under that suffix just isn't caught. Add the suffix to `MULTI_PART_SUFFIXES` if you want it to be.

**What passes.** A domain only has to exist; it doesn't need a website. A company domain used only for email, or one with only IPv6 addresses, passes. (Up to v1.1.1 the check looked for an IPv4 website address, so these, and senders under unlisted suffixes like `com.cn`, could wrongly be moved to Trash.)

**Garbled addresses.** A sender address with no well-formed domain, such as a garbled From header like `"x" <a@good.com>; b@c`, is **not** treated as a Spam Domain: it's reported as `malformed` in `errors.log`, and the message goes on to your rules. A trailing dot is ignored (`gmail.com.` is checked as `gmail.com`), and international domains are checked in their standard ASCII (punycode) form.

**When DNS isn't working.** The check sends its DNS questions straight to the DNS server your Mac uses, as listed in `/etc/resolv.conf`. Before it believes "this domain doesn't exist", it makes sure DNS is working by looking up domains that always exist (`example.com`, `iana.org`); if those fail too, the answer counts as inconclusive. Any inconclusive lookup is never a reason to delete: the message goes on to your rules, as if the check hadn't run. If no DNS server is listed, or the server stops answering, the check switches itself off for the rest of that run and says so in `errors.log`, and so in the digest: "Spam Domain check is off for the rest of this run". Your rules keep running. If that appears in every digest, check this Mac's network settings: a VPN or DNS filter that blocks direct DNS questions can cause it.

Results are cached for one `sweep.py` run, so a domain shared by many spam messages is looked up only once.

**Trash or permanent.** The check can't be turned off, but `spam_domain_perm_delete` in `config.json` decides what happens to a match:

```json
{
  "spam_domain_perm_delete": false
}
```

- `false` (the default): matches move to **Trash** (recoverable for 30 days), so if the check ever catches a real sender, the message can still be recovered.
- `true`: matches are **permanently deleted** at once, with no recovery.

**History.** The check first used RDAP (the structured replacement for WHOIS), but that needed a slow web request per domain and was rate-limited, so real spam was sometimes missed. Comparing DNS with RDAP across 50 real spam messages showed no disagreements, so it moved to DNS: standard library only, no rate limits, and much faster.

### Checking what it would do

`debug_spam.py` connects to Spam and, for each message, shows the subject and sender, the extracted body, which rule matches (and whether to Trash or permanently), the Spam Domain check's verdict, and what `sweep.py` would actually do. It never deletes anything and doesn't mark messages as read.

```bash
python3 debug_spam.py       # every message in Spam
python3 debug_spam.py 42    # only message 42, in full
```

Giving a message number also shows how that message is built (the content type, size and disposition of every part), which helps when a `body` rule "isn't catching" something.

### The daily digest

The digest email lists, in this order:

- **Errors:** everything written to `errors.log` since the last digest.
- **Remaining:** what's still in Spam (From and Subject). The header gives the true number; at most 200, the newest, are listed, and the header says when the list is cut short.
- **Rule Trashed:** rule matches moved to Trash, each with its rule, From and Subject.
- **Rule Deleted:** rule matches permanently deleted, listed the same way, or as a count per rule if `rule_deleted_summary_only` is `true`.
- **DNS Trashed** or **DNS Deleted:** the number of Spam Domain matches, under the heading that fits `spam_domain_perm_delete`. Both appear only if you changed that setting since the last digest.

Each deletion in `log.jsonl` records `"deletion_type": "trash"` or `"permanent"`.

### When something goes wrong

Problems are written to `errors.log` in plain words, saying what is wrong and what to do, and the next digest lists them under **Errors**. That includes anything that stops a run: a missing or invalid `config.json` or `credentials.json`, Gmail refusing the app password, no internet connection, or a Spam folder that can't be opened. A rule with a mistake in it is skipped and reported, while the other rules keep running.

If no digest arrives at all, look at `errors.log` and `run.log` in the project folder: the last lines say why. If `run.log` hasn't changed either, the Shortcuts didn't run: check that each one's Run Shell Script box has the right folder (see [INSTALL.md](INSTALL.md), step 8).

---

## Upgrading from MySpammy

Version 1.1.0 renamed MySpammy (Gmail Spam Cleaner) to My Spam Sieve.

### What changes

- The folder, the GitHub repository and the paths in your Shortcuts are now `MySpamSieve`.
- The digest's subject now starts "My Spam Sieve Digest".
- Some rule mistakes that used to be accepted are now reported and the rule skipped: a rule with no `pattern`, `enabled` written as `"false"` in quotes, or two rules with the same name.
- Your `config.json`, `credentials.json` and logs move with the folder and need no changes.

### Steps

1. Rename the folder:

   ```bash
   cd ~/Documents/Projects && mv MySpammy MySpamSieve
   ```

2. Point Git at the renamed GitHub repository and get the new version:

   ```bash
   cd ~/Documents/Projects/MySpamSieve && git remote set-url origin https://github.com/CyberAdvisor/MySpamSieve.git && git pull
   ```

3. In **Shortcuts**, open **Spam Sweep** and **Spam Digest** and, in each Run Shell Script box, change `MySpammy` to `MySpamSieve`. Until you do, they fail silently: no `run.log` entry and no digest email.
4. If you have a Gmail filter or search for the digest, change `Spam Cleaner Digest` to `My Spam Sieve Digest`.
5. Check it works without deleting anything:

   ```bash
   cd ~/Documents/Projects/MySpamSieve && python3 debug_spam.py
   ```

   The first lines list your rules and the Spam folder found (normally `"[Gmail]/Spam"`).

### If something looks wrong

- **No digest the next day:** step 3 was missed or has a typo. Open both Shortcuts and check the folder name.
- **Rules missing from the list `debug_spam.py` prints:** look at `errors.log`; it names each skipped rule and why. Fix them in `config.json` (see [Rules](#rules)).
- **"Spam Domain check is off" in `errors.log`:** see [The Spam Domain check](#the-spam-domain-check), "When DNS isn't working".

---

## Development

```bash
PYTHONPYCACHEPREFIX=/tmp/myspamsieve-pycache python3 -m py_compile common.py sweep.py digest.py domain_check.py debug_spam.py
```

Standard library only. Runs on Python 3.9 or later (the Command Line Tools version). There is no automated test suite; `debug_spam.py` is the safe way to see changes against a real Spam folder, since `sweep.py` deletes mail and `digest.py` sends email.

Make changes in the same folder the Shortcuts run from; the next scheduled run picks them up. Every release raises `VERSION`, adds a section to `CHANGELOG.md`, and adds a `Change log:` entry to each changed script, and its git tag (`vX.Y.Z`) matches `VERSION`.

| File | Purpose |
|---|---|
| `sweep.py` | Scans Spam and deletes matches: the Spam Domain check first, then your rules |
| `digest.py` | Sends the daily summary email |
| `debug_spam.py` | Shows what the sweep would do, message by message; deletes nothing |
| `domain_check.py` | The DNS check behind the Spam Domain check |
| `common.py` | Shared code: settings, rule matching, Gmail connections, message parsing, logs |
| `VERSION` | The release version, shown in the digest and logs |
| `config.json` | Your rules and settings (create from `config.json.example`) |
| `credentials.json` | Your Gmail address and app password (create from `credentials.json.example`; never share or commit) |
| `log.jsonl` | Deletions since the last digest (managed automatically) |
| `errors.log` | Problems, and why any run stopped, in plain words (managed automatically). Lines a digest reported are removed after it's sent; anything logged during the digest run is kept for the next one |
| `run.log` | One line per run, written by the Shortcuts' `>> run.log` redirect; emptied at the start of each digest run |
| `images/logo.svg` | The My Spam Sieve logo |

---

## Installation

See [INSTALL.md](INSTALL.md).

## Disclaimer

Provided "as is", without warranty of any kind. My Spam Sieve deletes email: check your rules with `debug_spam.py` before relying on them. See [DISCLAIMER.md](DISCLAIMER.md).

## License

See [LICENSE](LICENSE).
