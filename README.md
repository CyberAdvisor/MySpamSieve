# <img src="images/logo.svg" alt="" width="32" height="32" align="top"> My Spam Sieve

**Current version 3.1.1**

[View changelog](CHANGELOG.md)

**Spend less time looking through spam for mail you want to keep.**

My Spam Sieve runs on your Mac and cleans up **Gmail Spam** and **iCloud Junk**. It moves familiar junk to Trash and sends you a digest of what’s left. If your mail provider put a real message in Spam, you can spot it in the shorter list and move it back to your Inbox in your mail app.

It’s free and works with one Gmail account, one iCloud Mail account or both. It never sweeps your Inbox.

[Install on your Mac](INSTALL.md) · [Update an existing installation](#updating-to-30) · [Get help](#email-support)

> [!IMPORTANT]
> Opening the control panel with its Shortcut starts a real sweep once you have an enabled account. **Try it** tests a rule without moving mail. Leave permanent deletion off while you check the results.

![Home shows monitoring uptime, both accounts in real time, 12 messages moved to Trash, why two messages stayed in Spam and Junk, and the monthly summary.](images/home.png)

*The screenshots show the 3.0 control panel with fictional mail and example statistics.*

## Get started

You’ll need a Mac with Shortcuts, Apple’s Command Line Tools and an app password for each account you connect. The [installation guide](INSTALL.md) includes the commands and walks you through both Shortcuts.

1. **Set up the panel.** Install the files and create the **Spam Sieve Panel** Shortcut. It opens a control panel in your browser on this Mac.
2. **Connect your mail.** In **Settings**, enter the account address and its app password, then choose **Save and test sign-in**. Check the address under **Digest**. It defaults to the first account you save.
3. **Check your first sweep.** Leave permanent deletion off. Choose **Sweep now** on Home and compare what’s left with what went to Trash. The built-in domain check works even before you add a rule.
4. **Try a rule** on the remaining mail using the [example below](#rules). Once you’re happy with the results, save the rule and choose **Sweep now** to apply it to existing mail.
5. **Check delivery.** Choose **Send digest now** and confirm it arrives. Then [schedule Spam Sieve Daily](INSTALL.md#step-6--schedule-the-daily-run) for a time when your Mac is on, awake and logged in.

**Weekly usage reporting is on by default.** You can [turn it off in Settings](#usage-reporting) before the first count.

The daily Shortcut checks all mail in the enabled Spam and Junk folders and sends a digest when due. You can also turn on [automatic sweeping](#automatic-sweeping) to handle new arrivals between daily runs.

## Safety

Each sweep first looks for one clear email address in **From**. If the sender is missing or ambiguous, the message stays in Spam or Junk. Otherwise the app checks that address’s domain, ignoring the display name and the **To** header. A missing or malformed recipient cannot prevent a domain action.

If the domain check leaves the message in place, the app checks the recipient list before applying your rules and exceptions. Repeated or unreadable To headers block rule actions and manual **Trash it** moves. Multiple recipients in one valid To header are fine, and a blind copy may have no To header.

| What the sweep finds | What happens |
| --- | --- |
| A well-formed domain without a dot | The message always goes to Trash. |
| A dotted domain confirmed not to exist | The message goes to Trash by default. This is the only case where the permanent deletion switch can apply. |
| An existing domain, an invalid domain or an inconclusive lookup | Rules run if the headers are clear. A failed lookup alone never removes mail. |
| A matching rule | The first matching rule moves the message to Trash. |
| No match | The message stays in Spam or Junk for you to review. |

**An exception applies only to its own rule.** It can’t override the domain check or prevent another rule from matching.

**Permanent deletion is off by default.** Turning it on in **Settings → Deleting** takes effect at the next sweep. Turning it off stops further permanent deletions immediately, although an instruction already sent to the server can’t be recalled. A permanently deleted message cannot be recovered.

If something went to Trash by mistake, switch off the responsible rule and restore the message in your mail app before your provider empties Trash. For a genuine message still in Spam or Junk, move it to your Inbox in your mail app.

## Reading Home

- **Monitoring uptime** shows elapsed time since the automatic monitor started, including time the Mac spent asleep. It resets when the monitor restarts. Reopening Home or reconnecting to a mail server won’t reset it. **Off** means automatic sweeping is disabled. **Stopped** means it’s enabled but the monitor isn’t running. **Unavailable** means the start time couldn’t be verified.
- **Monitoring** shows each account’s status and last successful check. A check is overdue if it’s more than a minute past its expected time.
- **Deleted since the last digest** includes moves to Trash. Only confirmed actions count. The domain check reports totals without senders or subjects.
- **Still in Spam and Junk** shows why the last sweep left each message there. **Check again** refreshes the list. If there’s no result yet, **Sweep now** checks the messages again. **Trash it** moves one message after verifying the account and message. **Make a rule** starts a rule from that example.
- **Problems since the last digest** lists operational issues such as connection failures and moves the mail server couldn’t confirm. Ordinary skips appear only beside the messages on Home.
- **Monthly summary** shows how much mail the first check handled. In the screenshot, 252 of 280 messages were handled immediately, leaving 28 for review over 14 days. That’s an average of two per day checked. Only two messages are still in the folders now. The 90% figure measures workload saved. It can’t tell whether a real message was caught by mistake.

The current month and the previous 12 months of aggregate statistics stay on your Mac. Home flags incomplete history.

## Rules

Suppose one offer says “free prize” in the subject and another says “claim your reward” in the message. You want to catch either offer while keeping mail from your library.

1. Choose **Rules → Add a rule** and name it **Prize offers**.
2. Select **Any condition matches (OR)** and set **Subject → contains → free prize**.
3. Choose **Add a condition** and set **Message text → contains → claim your reward**.
4. Choose **Add an exception** and set **From → is the address → events@example.org**.
5. Choose **Try it**. Check which messages matched before choosing **Save rule**.

![Prize offers uses OR. Two offers matched and the library exception protected the third message.](images/try-rule.png)

**Try it** checks the newest messages remaining in each enabled folder, up to 200 per account. It reports how many were omitted, matched, excluded or couldn’t be evaluated. It lists up to 50 matches. If the folders are empty, there’s nothing to test. A full sweep has no 200-message limit.

### How rules match

**All conditions match (AND)** is the default. Every condition must be true. Existing rules keep their original behaviour.

**Any condition matches (OR)** needs just one match. A message that matches several conditions still counts once. Switching to OR can catch more mail, so use **Try it** again after switching.

In either mode, any exception skips the whole rule and the next rule can still match. Rules apply to both accounts in the order shown. Use the arrows to change the order.

- **contains** finds text anywhere in a field. **is exactly** compares the whole field. Capitalization doesn’t matter.
- **is the address** compares email addresses from the From or To header, ignoring display names and comments. It works with multiple recipients and in exceptions.
- **matches pattern** uses a regular expression for more complex matches. See the [rule examples](REFERENCE.md#rule-examples).
- **Subject** conditions and exceptions check the original subject and a copy with emoji and invisible characters removed.

Home, **Try it** and the digest hide emoji, invisible characters and decorative symbols such as stars and arrows in subjects and mail display names. Email addresses stay intact. A subject with nothing left to show appears as “(no subject)”. This display cleanup leaves the original email, rule patterns and exceptions unchanged. A rule can still match a symbol hidden on screen.

Turn on **List each message** to include senders and subjects for a rule in Home and the digest. Leave it off for counts only. Each rule shows its last 30 days of catches, total catches and last catch date. Renaming a rule preserves its history.

## Automatic sweeping

In **Settings → Automatic sweeping**, turn on **Sweep as soon as junk arrives**. You can close the panel and leave monitoring running.

| Status | What it means |
| --- | --- |
| **Real-time** | The server signals new mail using IMAP IDLE. The app waits five seconds to group arrivals and checks the folder again about every ten minutes in case it missed a notification. |
| **15-minute fallback** | The server declined IDLE. The app checks that account every 15 minutes and automatically returns to real-time monitoring when available. |
| **Reconnecting** | The app is retrying a dropped connection. Check the network if the last successful check becomes overdue. |
| **Authentication failed** | Check the account and app password in Settings. |
| **Stopped** | Choose **Start again** in Settings. Opening the panel or the next daily run also restarts enabled monitoring. |

Automatic sweeps focus on new mail and retry inconclusive domain checks. Turning monitoring off cancels queued automatic sweeps and lets work already in progress finish. Manual and daily sweeps remain available.

## The digest

The digest starts with each mailbox’s monitoring status and last successful check, followed by the automatic monitor’s uptime. Times are shown in Mountain Time. Unresolved problems and unconfirmed actions come next. A message warning stays visible while the affected message remains in the same folder. Past warnings stay in the local diagnostic log and do not trigger email. If nothing needs attention, the digest says “No issues requiring attention.” It lists up to 200 newly reported messages per account, summarizes previously reported mail, and includes confirmed removals. Messages omitted from the list remain eligible for a later digest.

Under **Settings → Digest**, enter one recipient. Choose a mailbox you trust because the report can contain senders and subjects.

- **Daily** is the default.
- **Only when attention is required** sends a scheduled digest for new mail or problems, plus a confirmation after seven quiet calendar days. Any successful digest restarts that interval.

**Send digest now** works in either mode. A successful send marks the listed messages as reported. If delivery fails, the app keeps unreported activity for the next successful send. Only enabled accounts can send the digest.

## Troubleshooting

| Problem | What to check |
| --- | --- |
| No digest arrived | Check the delivery mode, recipient and enabled accounts. Look at **Settings → Daily run**. If the time is old, check the Shortcuts automation and whether the Mac was awake and logged in. |
| A move is unconfirmed | For iCloud, let the next sweep check Junk and Trash automatically. It reuses a verified new copy and only removes the original once the contents match. If the warning persists, review both folders in your mail app. |
| The panel has stopped | Open **Spam Sieve Panel** again. The local panel closes after a few minutes of inactivity. |
| Settings can’t be read | Use the recovery option in the panel. It restores the last valid copy with permanent deletion off. Check the restored accounts and rules before continuing. |
| A rule didn’t catch a message | Check its position, conditions and exceptions. Look for errors on Home and use **Try it** while the message is still in the folder. |

## Usage reporting

To estimate how many installations are active, My Spam Sieve sends a weekly count to GoatCounter. **Settings → Usage reporting → Share a weekly usage count** turns this off at any time. It’s on by default for new installations and upgrades unless you previously switched it off. Restoring settings turns it off. Mail processing works the same either way.

The first successful sweep starts a waiting period of at least 24 hours. The same delay applies after a version change or switching reporting back on. A later successful sweep can send one count for the whole installation, regardless of how many accounts you use. A failed attempt skips that week.

For 3.1.1 the request goes to `myspamsieve.goatcounter.com` with the path `/active/myspamsieve/3.1.1`. The request identifies the app, version and Mac platform. It includes no email addresses, messages, rules, passwords, statistics or persistent identifier. GoatCounter receives your IP address as part of the connection and may derive your country. See [GoatCounter’s privacy policy](https://www.goatcounter.com/help/privacy).

## Email support

Go to **Settings → Questions, Problems, Suggestions? → Contact support**. For a problem listed on Home, **Report it** fills in a short description.

![Support form with the Message Type set to Question and Create Email as the only action.](images/support.png)

Choose **Create Email** to open a draft addressed to **cyberadvisor@icloud.com**. The subject contains only the app name and message type. Review the draft in your mail app, add any attachments and send it yourself. If no draft opens, check your default mail app or write directly to that address.

The body includes what you enter, the app and macOS versions, monitoring status, the last successful sweep and general error summaries. Automatic diagnostics exclude account addresses, passwords, rules, raw logs and email contents. Keep private information out of your description and screenshots.

## Updating to 3.0

**Coming from 3.0.0?** Follow [Updating](INSTALL.md#updating). The new monitor starts its uptime counter at zero.

**Coming from 2.x?** Pause the daily automation, turn off automatic sweeping and let any current sweep finish. Make a private backup of the entire installation, including settings and state. Closing the panel alone leaves monitoring running.

Check permanent deletion in Settings before updating. Switch it off if you want the first sweep to use Trash only. Follow [Updating](INSTALL.md#updating) to replace the software. Opening the updated panel starts a sweep. The first sweep rechecks existing messages using the new matching rules. Previously untracked mail can appear as new in the digest. Check both accounts, your rules and the digest recipient before resuming automation.

For older installations, follow [Upgrading from 1.x](UPGRADING.md#upgrading-from-1x) or [Upgrading from MySpammy](UPGRADING.md#upgrading-from-myspammy). See [Recovery and rollback](UPGRADING.md#recovery-and-rollback) if you need to return to a previous version.

## Privacy and technical reference

The panel runs locally on your Mac. App passwords are stored in Keychain. The app connects to your mail providers and checks sender domains with your DNS resolver. Keep the installation and backups private. Settings, message records and logs can contain personal information.

[Configuration and rule examples](REFERENCE.md) · [Domain checks](REFERENCE.md#the-spam-domain-check) · [Development and tests](REFERENCE.md#development) · [MIT license](LICENSE) · [Disclaimer](DISCLAIMER.md)

My Spam Sieve is part of the “My” family of free utilities by [Michael Lines](https://michaellines.fyi/tools).
