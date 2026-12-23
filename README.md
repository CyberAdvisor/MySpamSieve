# <img src="images/logo.svg" alt="" width="32" height="32" align="top"> My Spam Sieve

**Free, automatic Gmail and iCloud spam clean-up for Mac**

My Spam Sieve cleans out your Gmail Spam and iCloud Junk folders and emails you a daily digest, so you only look through them when something real may be there. Rules you write move spam to Trash, and an automatic check catches senders whose domain doesn't exist. The digest tells you what went and what's left.

It is part of the "My" family of free utilities from [Michael Lines](https://michaellines.fyi/tools). Unlike most of the others, it is not a hosted web app: it runs on your Mac, from macOS Shortcuts.

Coming from an earlier version? See [Upgrading from 1.x](#upgrading-from-1x), or [Upgrading from MySpammy](#upgrading-from-myspammy) if you set it up under its old name. [CHANGELOG.md](CHANGELOG.md) lists what has changed in each version.

---

## Overview

- **Platform:** Mac, run once a day by macOS Shortcuts, or whenever you like
- **Mail:** Gmail and iCloud Mail, one account of each, with app passwords kept in the Mac's Keychain
- **Control panel:** a page in your browser, served only to your own Mac, for rules, settings and running it by hand
- **Matching:** your own rules, after an automatic check for sender domains that don't exist
- **Deletion:** rules only ever move mail to Trash; permanent deletion is only for nonexistent sender domains, and only if you switch it on
- **Report:** a digest email of what was deleted and what's still there
- **Dependencies:** none: Python 3.9 standard library
- **Version:** 2.0.7

---

## Why this exists

Gmail's spam filter catches a lot, but it isn't perfect: every few days a legitimate email ends up in Spam. The only way to catch that is to look through the Spam folder, which can mean wading through up to 100 spam messages a day to make sure nothing real got buried there.

My Spam Sieve cuts that job down. Confirmed spam is deleted automatically, so there's far less to look through by hand. The digest goes a step further: it shows what was deleted and what's still in Spam, so on days when there's nothing worth reviewing, you can tell at a glance and skip the Spam folder entirely.

## How it works

`daily.py` runs once a day. For each account that's switched on, it reads every message in Gmail Spam or iCloud Junk:

1. **Spam Domain check.** It looks up the sender's domain in DNS. If DNS answers that the domain does not exist, the message is deleted and no rules are checked. See [The Spam Domain check](#the-spam-domain-check).
2. **Your rules.** Otherwise your rules are checked in order, and the first one that matches moves the message to Trash. See [Rules](#rules).
3. **Recording.** Each deletion is recorded only after the mail server confirms it.

It then emails you the digest. The digest is a step of its own, so it's sent even if the sweep failed, and says what went wrong.

## Safety

- **Rules only move mail to Trash**, so a rule that's too broad can be undone. Gmail and iCloud empty Trash after about 30 days.
- **Permanent deletion** is only for senders whose domain doesn't exist, and is off until you switch it on.
- The Spam Domain check only deletes when DNS explicitly answers "this domain does not exist" while DNS is known to be working. A failed or inconclusive lookup, or a malformed sender address, never causes a deletion by itself.
- **In iCloud**, a message leaves Junk only after its copy in Trash has been read back and compared.
- A rule with any mistake in it is skipped and reported. It never stops the other rules.
- Any true/false setting with an invalid value is treated as off, the safer choice.
- Reading never marks messages as read. iCloud mail is marked as read only when it's moved to Trash. If a move can't be finished, the message stays in Junk, and may be marked as read there.
- **The control panel** answers only on your own Mac. Opening it needs a key that works once, other websites are refused, text from mail is never run as code, and app passwords are never sent to the page. It stops by itself a few minutes after you close it.
- App passwords are kept in the Mac's Keychain. Revoke them from your Google or Apple account if you stop using My Spam Sieve.

---

## Using it

To set it up, see [INSTALL.md](INSTALL.md). Open the control panel with its Shortcut, or with:

```bash
cd ~/Documents/Projects/MySpamSieve && python3 panel.py
```

### Home

- **Opening the control panel** starts a sweep, so what your rules catch is already in Trash when the lists appear. It happens once each time you open it, not when you reload the page. If no account is on, or another sweep or digest is running, it doesn't sweep.
- **Sweep now** cleans your accounts again, whenever you like. **Send digest now** emails the digest. Each digest covers only what's new since the last one, however it was sent.
- While a sweep runs, the lists of messages are hidden. They come back with the final results, once what's left has been read.
- **Deleted since the last digest** counts what each rule caught, and lists the messages of rules whose **List each message** switch is on, as the digest does. What you moved with **Trash it** is always listed. Mail from nonexistent domains is only counted.
- **Still in Spam and Junk** lists what's left. **Trash it** moves one message to Trash. **Make a rule** starts a rule from that message. If a message is real, move it to your Inbox in your mail app.
- **Problems** shows anything that went wrong, and what to do about it.

### Rules

Rules are used in the order shown, on both accounts. The first one that matches moves the message to Trash.

- **Conditions:** a rule needs at least one, and all of them must be true.
- **Exceptions:** if any one is true, the rule leaves the message alone.
- **Where to look:** From, Subject, To or Message text. From and To are the whole header, such as `Some Name <a@domain.com>`.
- **How to match:** capitals never matter.
  - **contains:** the words appear anywhere.
  - **is exactly:** the whole field is exactly that.
  - **is the address:** the email address is exactly that, whatever name comes with it.
  - **matches pattern:** a regular expression (Python's kind), found anywhere in the field.
- **Try it** shows which messages now in Spam and Junk the rule would catch. Nothing is deleted.
- **List each message:** on, Home and the digest show the sender and subject of everything the rule catches. Off, they show only a count. Saving the change updates Home straight away, for mail already caught too.
- **Total caught** and **Last** show how many messages the rule has caught, counted from the first sweep with 2.0, and the date of the latest.

From, To and Subject are checked as you see them as well as in their original form, so a subject split over two lines or padded with odd spaces is still caught. A rule whose pattern takes too long to check is left out for the rest of that run and reported.

Rules are saved in `config.json`, which you can also edit by hand:

```json
{
  "name": "Prize offers",
  "enabled": true,
  "list_in_digest": false,
  "all": [
    {"field": "subject", "match": "regex", "pattern": "free.*prize"},
    {"field": "from", "match": "contains", "pattern": "@shady.example"}
  ],
  "except": [
    {"field": "from", "match": "address", "pattern": "friend@real.example"}
  ]
}
```

- `match` is `contains`, `is`, `address` or `regex`, and is `regex` if left out.
- A rule with a single condition can still be written the 1.x way, with `field` and `pattern` on the rule itself.
- `last_hit` and `total_hits` are kept by the sweep; don't edit them.
- Accounts are kept there too. Add them in the control panel, which also saves their app passwords.
- If `config.json` ever goes missing or can't be read, no mail is deleted, and the control panel offers to put back the last version that worked.

### Rule examples

These are written as they're saved in `config.json`. To use one in the control panel, choose **matches pattern** and paste only the pattern, with each `\\` written as a single `\`. All match case-insensitively and anywhere in the field unless anchored.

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
- Start narrow. Look at what's still in Spam on **Home** and which patterns repeat, then add rules one at a time, using **Try it** before saving, rather than broad catch-alls that risk catching real mail.

### The Spam Domain check

Before any rule is checked, `sweep.py` looks up the sender's domain in DNS (see `domain_check.py`). If the domain **does not exist** (DNS answers "no such domain", NXDOMAIN), or has no dot in it and so can't be a real domain, the message is deleted, as `Spam Domain`, and no rules are checked for it. It exists because a From address at a domain that doesn't exist is close to certain evidence of spam: no real sender uses one. Testing showed it catches most made-up-domain spam that regex rules struggle with.

**What gets looked up.** The check reduces the sender's domain to the registrable domain: normally the last two labels (`mail.spam.xyz` becomes `spam.xyz`). For common two-part country suffixes (`co.uk`, `org.uk`, `com.au`, `net.au`, `co.nz` and a few others listed in `MULTI_PART_SUFFIXES` in `domain_check.py`) it keeps three, so `mail.example.co.uk` is checked as `example.co.uk`. The list is short and kept by hand. A suffix that isn't on it is harmless: for a sender at `mail.alibaba.com.cn` the check looks up `com.cn`, which exists, so the sender is never flagged; a made-up domain under that suffix just isn't caught. Add the suffix to `MULTI_PART_SUFFIXES` if you want it to be.

**What passes.** A domain only has to exist; it doesn't need a website. A company domain used only for email, or one with only IPv6 addresses, passes. (Up to v1.1.1 the check looked for an IPv4 website address, so these, and senders under unlisted suffixes like `com.cn`, could wrongly be moved to Trash.)

**Garbled addresses.** A sender address with no well-formed domain, such as a garbled From header like `"x" <a@good.com>; b@c`, is **not** treated as a Spam Domain: it's reported as `malformed` in `errors.log`, and the message goes on to your rules. A trailing dot is ignored (`gmail.com.` is checked as `gmail.com`), and international domains are checked in their standard ASCII (punycode) form.

**When DNS isn't working.** The check sends its DNS questions straight to the DNS server your Mac uses, as listed in `/etc/resolv.conf`. Before it believes "this domain doesn't exist", it makes sure DNS is working by looking up domains that always exist (`example.com`, `iana.org`); if those fail too, the answer counts as inconclusive. Any inconclusive lookup is never a reason to delete: the message goes on to your rules, as if the check hadn't run. If no DNS server is listed, or the server stops answering, the check switches itself off for the rest of that run and says so in `errors.log`, and so in the digest: "Spam Domain check is off for the rest of this run". Your rules keep running. If that appears in every digest, check this Mac's network settings: a VPN or DNS filter that blocks direct DNS questions can cause it.

Results are cached for one `sweep.py` run, so a domain shared by many spam messages is looked up only once.

**Trash or permanent.** The check can't be turned off, but a switch in **Settings**, under **Deleting** (`spam_domain_perm_delete` in `config.json`), decides what happens to a match:

```json
{
  "spam_domain_perm_delete": false
}
```

- `false` (the default): matches move to **Trash** (recoverable for 30 days), so if the check ever catches a real sender, the message can still be recovered.
- `true`: matches are **permanently deleted** at once, with no recovery.

**History.** The check first used RDAP (the structured replacement for WHOIS), but that needed a slow web request per domain and was rate-limited, so real spam was sometimes missed. Comparing DNS with RDAP across 50 real spam messages showed no disagreements, so it moved to DNS: standard library only, no rate limits, and much faster.

### Settings

- **Gmail Spam** and **iCloud Junk:** the address, the app password and an on/off switch for each. **Save and test sign-in** saves them only if the sign-in works.
- **Deleting:** whether mail from nonexistent domains is deleted permanently or moved to Trash.
- **Digest:** where it's sent. It goes from your Gmail account if you have one, otherwise from iCloud.

### The digest

The email lists, in this order:

- **Errors since last digest:** everything that went wrong, and whether a daily run was missed.
- **Remaining:** what's still in Spam and Junk. At most 200 for each account, the newest, are listed. iCloud messages are marked; the others are Gmail.
- **Rule Trashed:** each message caught by a rule whose **List each message** switch is on.
- **Rule Trashed, count only:** how many each of the other rules caught.
- **Trashed by you:** what you moved with **Trash it**, if anything.
- **DNS Trashed** or **DNS Deleted:** the number of messages from nonexistent domains.

### Checking what it would do

`debug_spam.py` shows, for every message, what the sweep would do with it and why. It never deletes anything and doesn't mark messages as read.

```bash
python3 debug_spam.py       # every message
python3 debug_spam.py 42    # only message 42, with how it's built
```

### When something goes wrong

Problems are shown on **Home** and in the next digest, in plain words, with what to do.

- **No digest arrived:** open the control panel. If **Last daily run** in **Settings** is old, the Shortcut didn't run: the Mac was off, asleep or logged out, or the automation needs checking (see [INSTALL.md](INSTALL.md), step 6).
- **An app password was refused:** make a new one and save it in **Settings**. Changing your main Google or Apple password cancels app passwords.
- **The control panel says it has stopped:** that's normal a few minutes after its page is closed. Open it again with its Shortcut.
- **Terminal says "Operation not permitted":** the Mac isn't letting Terminal open that folder. Keep My Spam Sieve in your Projects folder, not in Downloads.

---

## Upgrading from 1.x

### What's new in 2.0

- **iCloud Junk** is cleaned as well as Gmail Spam, with the same rules.
- **A control panel** in your browser shows what was deleted and what's left, and lets you sweep, send the digest, trash single messages and change rules and settings.
- **Better rules:** several conditions, exceptions and plain matching, and **Try it** to see what a rule would catch before you save it.
- **One daily Shortcut** does the sweep and the digest, and missed runs are reported.
- **App passwords** are kept in the Mac's Keychain instead of a plain text file.

### What changes for you

Your rules, settings and existing Shortcuts keep working. Three things behave differently:

- **Rules never delete permanently.** `perm_delete` on a rule is ignored, and its matches go to Trash. Mail from nonexistent domains still follows `spam_domain_perm_delete`.
- **The digest** covers both accounts, and lists or counts a rule's messages by that rule's own switch. Until you save a rule in the control panel, it keeps doing what 1.x did.
- **Rules may catch a little more,** because a From, To or Subject split over two lines is now matched as you see it.

### Steps to update

1. Get the new version:

   ```bash
   cd ~/Documents/Projects/MySpamSieve && git pull
   ```

2. Make the control panel's Shortcut ([INSTALL.md](INSTALL.md), step 3) and run it.
3. In the control panel, choose **Settings**. Under **Gmail Spam**, leave the app password empty and choose **Save and test sign-in**. This copies the password from `credentials.json` to the Keychain.
4. Choose **Delete credentials.json** when it's offered.
5. If you want iCloud too, add it under **iCloud Junk** ([INSTALL.md](INSTALL.md), step 4).
6. On **Home**, choose **Sweep now**, then **Send digest now**, and check that both are as you expect.
7. In **Shortcuts**, open **Spam Sweep** and replace what's in its Run Shell Script box with:

   ```bash
   cd ~/Documents/Projects/MySpamSieve && /Library/Developer/CommandLineTools/usr/bin/python3 daily.py >> run.log 2>&1
   ```

   Its automation then runs both the sweep and the digest, at the same time as before.
8. Under **Automation**, turn off the one for **Spam Digest**, or you'll get a second, nearly empty digest each day.

Steps 2 to 8 can wait: until you do them, the two old Shortcuts carry on with Gmail as before.

### Going back to 1.1.6

```bash
cd ~/Documents/Projects/MySpamSieve && git checkout v1.1.6
```

1.1.6 needs `credentials.json`, and skips any rule saved in the control panel, so make a copy of `config.json` before step 3 if you might go back. 2.0 also keeps one, `config.before-2.0.json`, the first time it changes your settings. Put your old Shortcuts back as well.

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

3. In **Shortcuts**, open **Spam Sweep** and **Spam Digest** and, in each Run Shell Script box, change `MySpammy` to `MySpamSieve`. Until you do, they fail silently: no `run.log` entry and no digest email. Then see [Upgrading from 1.x](#upgrading-from-1x).
4. If you have a Gmail filter or search for the digest, change `Spam Cleaner Digest` to `My Spam Sieve Digest`.
5. Check it works without deleting anything:

   ```bash
   cd ~/Documents/Projects/MySpamSieve && python3 debug_spam.py
   ```

   The first line says how many of your rules are working.

### If something looks wrong

- **No digest the next day:** step 3 was missed or has a typo. Open both Shortcuts and check the folder name.
- **Fewer working rules than you expect:** `debug_spam.py` names each skipped rule and why. Fix them in the control panel (see [Rules](#rules)).
- **"Spam Domain check is off" in `errors.log`:** see [The Spam Domain check](#the-spam-domain-check), "When DNS isn't working".

---

## Development

```bash
PYTHONPYCACHEPREFIX=/tmp/myspamsieve-pycache python3 -B -m unittest discover -q -s tests -t .
```

Standard library only. Runs on Python 3.9 or later (the Command Line Tools version). The tests use pretend mail servers, a pretend Keychain and pretend DNS, on a copy in a temporary folder, and can't connect to anything outside your Mac. One compares the sweep with the real 1.1.6, and is skipped if that tag isn't in your copy's git history.

Every release raises `VERSION`, adds a section to `CHANGELOG.md`, and adds a `Change log:` entry to each changed script, and its git tag (`vX.Y.Z`) matches `VERSION`.

| File | Purpose |
|---|---|
| `daily.py` | The daily run: the sweep, then the digest |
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
| `log.jsonl`, `state.json` | Deletions since the last digest, and when things last ran (managed automatically) |
| `errors.log`, `run.log` | Problems in plain words, and what the latest runs printed (managed automatically) |

---

## Installation

See [INSTALL.md](INSTALL.md).

## Disclaimer

Provided "as is", without warranty of any kind. My Spam Sieve deletes email: use **Try it** on your rules before relying on them. See [DISCLAIMER.md](DISCLAIMER.md).

## License

See [LICENSE](LICENSE).
