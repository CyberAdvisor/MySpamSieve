# <img src="images/logo.svg" alt="" width="32" height="32" align="top"> My Spam Sieve

**Free, automatic Gmail and iCloud spam clean-up for Mac**

My Spam Sieve cleans out your Gmail Spam and iCloud Junk folders and by default emails you a daily digest, so you only look through them when something real may be there. Rules you write move spam to Trash, and an automatic check catches senders whose domain doesn't exist. The digest tells you what went and what's left.

It is part of the "My" family of free utilities from [Michael Lines](https://michaellines.fyi/tools). Unlike most of the others, it is not a hosted web app: it runs on your Mac, from macOS Shortcuts.

Coming from 2.x? Read [Updating to 3.0](#updating-to-30). For older installations see [Upgrading from 1.x](#upgrading-from-1x), or [Upgrading from MySpammy](#upgrading-from-myspammy) if you set it up under its old name. [CHANGELOG.md](CHANGELOG.md) lists what has changed in each version.

---

## Overview

- **Platform:** Mac, run once a day by macOS Shortcuts, as soon as junk arrives if you switch that on, or whenever you like
- **Mail:** Gmail and iCloud Mail, one account of each, with app passwords kept in the Mac's Keychain
- **Control panel:** a page in your browser, served only to your own Mac, for rules, settings and running it by hand
- **Matching:** your own rules, after an automatic check for sender domains that don't exist
- **Deletion:** rules only ever move mail to Trash; permanent deletion is only for nonexistent sender domains, and only if you switch it on
- **Report:** a digest email of what was deleted and what's still there
- **Dependencies:** none: Python 3.9 standard library
- **Version:** 3.0.0

## Email support

Open **Settings → Questions, Problems, Suggestions? → Contact support** or choose **Report it** beside a problem on Home. Enter your name, contact email, Message Type and up to 2,000 characters of details. Keep private mail and passwords out of the description. The subject contains only the app name and message type. Details stay in the email body.

Choose **Create Email** to open the draft for cyberadvisor@icloud.com directly in your mail app. Diagnostics include app and macOS versions, automatic sweeping status, Gmail and iCloud monitoring modes, the last successful sweep time in UTC and general issue descriptions. They exclude raw logs, mail, account addresses, passwords and rule contents. The contact information and details you enter are included. Review any attachments for private information too.

Review the draft in your mail app. You decide whether to edit it, attach files and send. If no draft appears, check your default mail app or write to cyberadvisor@icloud.com directly. The panel keeps draft fields in memory until you reload or close the page. Your mail app may save the draft.

The draft shows “Not recorded” until the first successful sweep with this feature.

---

## Why this exists

Gmail's spam filter catches a lot, but it isn't perfect: every few days a legitimate email ends up in Spam. The only way to catch that is to look through the Spam folder, which can mean wading through up to 100 spam messages a day to make sure nothing real got buried there.

My Spam Sieve cuts that job down. Confirmed spam is deleted automatically, so there's far less to look through by hand. The digest goes a step further: it shows what was deleted and what's still in Spam, so on days when there's nothing worth reviewing, you can tell at a glance and skip the Spam folder entirely.

## How it works

`daily.py` runs once a day. For each account that's switched on, it reads every message in Gmail Spam or iCloud Junk:

1. **Spam Domain check.** It looks up the sender's domain in DNS. Mail from a dotless domain goes to Trash. A confirmed nonexistent domain uses your deletion setting. Both checks take precedence over rules. See [The Spam Domain check](#the-spam-domain-check).
2. **Your rules.** Otherwise your rules are checked in order, and the first one that matches moves the message to Trash. See [Rules](#rules).
3. **Recording.** Each deletion is recorded only after the mail server confirms it.

It then checks whether a digest is due. If the sweep failed, it still attempts delivery and reports what went wrong.

## Safety

- **Rules only move mail to Trash**, so a rule that's too broad can be undone. Gmail and iCloud empty Trash after about 30 days.
- **Permanent deletion** is only for senders whose domain doesn't exist, and is off until you switch it on.
- A domain without a dot always goes to Trash. Permanent deletion requires DNS to explicitly answer "this domain does not exist" while DNS is known to be working. A failed or inconclusive lookup, or a malformed sender address, never causes a deletion by itself.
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
- **Monitoring** shows each account’s mode and last successful check. A check more than a minute past its expected time is overdue. Check your connection, then Settings. A quiet mailbox can still be healthy.
- **Monthly summary** shows how many messages were handled on first examination. Later removals appear in the action totals without changing the original workload. The daily average uses days with recorded checks. Incomplete periods are marked. This measures work saved, not classification accuracy. The current month and previous 12 months stay on your Mac. The rate uses confirmed actions on the first check divided by newly examined messages. IDs already checked by 2.2 are excluded from this denominator when their history is available.
- **Problems** shows anything that went wrong, and what to do about it.

### Rules

Rules are used in the order shown, on both accounts. The first one that matches moves the message to Trash.

- **Conditions:** a rule needs at least one, and all of them must be true.
- **Exceptions:** if any one is true, the rule leaves the message alone.
- **Where to look:** From, Subject, To or Message text. From and To are the whole header, such as `Some Name <a@domain.com>`.
- **How to match:** capitals never matter.
  - **contains:** the words appear anywhere.
  - **is exactly:** the whole field is exactly that.
  - **is the address:** on From and To, compare actual addresses, including multiple recipients. Ignore display names and comments. An ambiguous address skips the affected rule.
  - **matches pattern:** a regular expression (Python's kind), found anywhere in the field.
- **Try it** tests the newest 200 remaining messages per account. It shows how many were tested, omitted, matched, excluded by exceptions or could not be evaluated. It never changes mail. Sweeps have no such limit.
- **Subjects** appear without emoji or invisible control characters. Conditions and exceptions also check the original subject. The original message stays intact.
- **Last 30 days** counts confirmed catches alongside the lifetime total and last catch. Incomplete history is labeled. Each rule gets a permanent ID. Renaming keeps its history and creating a new rule starts a fresh count. Leave IDs unchanged when editing settings by hand.
- **List each message:** on, Home and the digest show the sender and subject of everything the rule catches. Off, they show only a count. Saving the change updates Home for outstanding entries linked to that rule. Older entries without a reliable ID stay count-only.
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

Before ordinary rules run, a well-formed domain with no dot sends the message to Trash. For dotted domains, only a confirmed negative DNS answer with a working resolver can trigger the domain action. Ordinary rules still run on an inconclusive result. Automatic sweeping retries unresolved DNS at the next check.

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
- `true` allows irreversible removal only for confirmed nonexistent dotted domains. Turning it off prevents further permanent operations in the current run. Turning it on takes effect next run. A command already sent cannot be recalled.

**History.** The check first used RDAP (the structured replacement for WHOIS), but that needed a slow web request per domain and was rate-limited, so real spam was sometimes missed. Comparing DNS with RDAP across 50 real spam messages showed no disagreements, so it moved to DNS: standard library only, no rate limits, and much faster.

### Settings

- **Gmail Spam** and **iCloud Junk:** the address, the app password and an on/off switch for each. **Save and test sign-in** saves them only if the sign-in works.
- **Deleting:** whether mail from nonexistent domains is deleted permanently or moved to Trash.
- **Automatic sweeping:** whether your mail is swept as soon as junk arrives, and how the connection to each account is. See [Automatic sweeping](#automatic-sweeping).
- **Digest** accepts one recipient. Only enabled accounts send, starting with Gmail and trying iCloud if sign-in or connection fails before sending. If neither is available or the address is invalid, Home warns you and unreported activity is kept.

### Automatic sweeping

Switched on in **Settings**, a small program in the background sweeps your mail as soon as junk arrives, usually within a minute. It's off until you switch it on. The daily run still checks everything. Switching automatic sweeping off cancels waiting work and lets an active sweep finish.

- **How it knows:** it keeps one connection open to Gmail Spam and one to iCloud Junk, and the mail server says when something arrives. These connections can't read or change mail. The sweep that follows does that, as any other sweep does.
- **What it checks:** only mail it hasn't checked before. The daily run, **Sweep now** and opening the control panel check everything again. `seen.json` holds the numbers of the messages already checked, and nothing from the messages themselves.
- **When real-time notifications are unavailable**, only the affected account switches to 15-minute checks. It tries real-time monitoring again at each check. A rejected password needs attention in Settings. No extra Shortcut is needed.
- **Timing** groups arrivals for five seconds and spaces automatic starts by at least 30 seconds. A full sweep on opening covers the initial check. A follow-up handles arrivals missed during that run.
- **If a connection drops,** it's opened again, and anything that arrived meanwhile is swept. Each connection is also renewed about every 10 minutes, which catches anything the server didn't mention. If one can't be opened for about half an hour, the digest and **Problems** say so. **Settings** shows how each connection is.
- **When the Mac is asleep, off or logged out,** nothing is swept. It catches up within a few minutes of the Mac waking. After a restart or logging out, the next daily run or opening the control panel starts it again.
- **If it has stopped,** **Home** says so, and the next digest does too. In **Settings**, choose **Start again**.
- **After an update** it restarts itself with the new version.

In `config.json` the setting is `sweep_automatically`, `true` or `false`. Anything else counts as off, and is reported.

### The digest

Daily delivery is the default. In `config.json`, only the boolean `"attention_only": true` enables reduced delivery. Missing or invalid values retain daily delivery. In Settings, **Only when attention is required** limits scheduled mail to new messages, problems or a confirmation after seven quiet calendar days. Any successful digest, including a manual one, restarts that interval. Manual delivery remains available. Skipping or failing delivery leaves accumulated activity for the next successful send.

The digest puts problems and unconfirmed actions first. It lists up to 200 newly reported messages per account and summarizes previously reported messages by account. Only successful delivery marks listed messages as reported. Items left out remain eligible for a later digest. Home still shows the newest remaining mail.

Next come confirmed automatic removals, manual Trash actions and monitoring status. Empty categories are omitted. The domain check reports counts only. New domain action records omit sender and subject. Existing entries clear after successful delivery as before. Use **List each message** to see details for individual rules.

### Checking what it would do

`debug_spam.py` shows, for every message, what the sweep would do with it and why. It never deletes anything and doesn't mark messages as read.

```bash
python3 debug_spam.py       # every message
python3 debug_spam.py 42    # only message 42, with how it's built
```

### When something goes wrong

Problems are shown on **Home** and in the next digest, in plain words, with what to do.

- **No digest arrived:** open the control panel. If **Last daily run** in **Settings** is old, the Shortcut didn't run: the Mac was off, asleep or logged out, or the automation needs checking (see [INSTALL.md](INSTALL.md), step 6).
- **Automatic sweeping has stopped:** it's normal after the Mac restarts or you log out. Open the control panel, which starts it again, or wait for the daily run. If it stops at other times, report it.
- **New mail isn't being noticed:** the connection to that account can't be opened. The message says why, and it keeps trying. If the app password was refused, save a new one in **Settings**.
- **An app password was refused:** make a new one and save it in **Settings**. Changing your main Google or Apple password cancels app passwords.
- **The control panel says it has stopped:** that's normal a few minutes after its page is closed. Open it again with its Shortcut.
- **Terminal says "Operation not permitted":** the Mac isn't letting Terminal open that folder. Keep My Spam Sieve in your Projects folder, not in Downloads.

---

## Updating to 3.0

The update adds monitoring fallback, safer removal and recovery, digest preferences, subject cleanup and local statistics. Before updating, pause the daily automation, switch off automatic sweeping, wait for work to finish and keep a private copy of your installation and settings. Closing the panel alone does not stop monitoring. Follow [Updating](INSTALL.md#updating) for the code update.

Before processing mail or saving changes, the app keeps an upgrade copy in `before-3.0/`. A sweep or settings save gives rules permanent IDs. Existing mail is rechecked once under the new matching logic. Review the deletion setting before running a sweep. Previously untracked remaining mail is considered new. Review your accounts and restore your preferred automation settings after checking the update.

**Recovery.** An unreadable activity file is preserved in a dated `damaged-state-` folder. Remaining messages can appear again if reporting history is unavailable. A valid settings save refreshes the spare copy. Restore from the panel if needed. Each damaged settings file is kept separately as `config.broken-*.json`. Recovery always disables permanent deletion. Re-enable it only after checking the restored settings. Keep all local copies private.

**Returning to the previous version.** Pause automation and preserve the entire current installation first. Use a separate folder with the matching earlier code and its saved settings and state. Compare the saved logs with activity since upgrading before resuming. Old logs can repeat reports and restoring files cannot undo changes to mail. Never run both copies against the same folders.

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
4. The panel verifies the original address with its Keychain password before offering **Delete credentials.json**. Confirm only when ready. If verification fails, keep the file and verify the original Gmail account.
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

- **No digest the next day:** check attention-only delivery, the recipient and enabled accounts before checking the automation. Open both Shortcuts and check the folder name.
- **Fewer working rules than you expect:** `debug_spam.py` names each skipped rule and why. Fix them in the control panel (see [Rules](#rules)).
- **"Spam Domain check is off" in `errors.log`:** see [The Spam Domain check](#the-spam-domain-check), "When DNS isn't working".

---

## Development

```bash
sandbox=$(mktemp -d) && HOME="$sandbox" TMPDIR="$sandbox" PYTHONPYCACHEPREFIX="$sandbox/cache" python3 -B -m unittest discover -q -s tests -t .
```

Standard library only. Runs on Python 3.9 or later (the Command Line Tools version). The tests use pretend mail servers, a pretend Keychain and pretend DNS, on a copy in a temporary folder, and can't connect to anything outside your Mac. One compares the sweep with the real 1.1.6, and is skipped if that tag isn't in your copy's git history.

Every release raises `VERSION`, adds a section to `CHANGELOG.md`, and adds a `Change log:` entry to each changed script, and its git tag (`vX.Y.Z`) matches `VERSION`.

| File | Purpose |
|---|---|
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
| `log.jsonl`, `state.json`, `seen.json`, `sweeper.json` | Deletions since the last digest, check times, activity counts, reported and checked message IDs, and how automatic sweeping is going (managed automatically) |
| `errors.log`, `run.log` | Problems in plain words, and what the latest runs printed (managed automatically) |

---

## Installation

See [INSTALL.md](INSTALL.md).

## Disclaimer

Provided "as is", without warranty of any kind. My Spam Sieve deletes email: use **Try it** on your rules before relying on them. See [DISCLAIMER.md](DISCLAIMER.md).

## License

See [LICENSE](LICENSE).
