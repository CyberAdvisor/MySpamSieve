# Installation

## Requirements

- A Mac with the **Shortcuts** app (macOS 12 Monterey or later)
- Apple's **Command Line Tools**, which provide Python 3.9 and Git at `/Library/Developer/CommandLineTools/usr/bin/`. If `python3` isn't there, install them with `xcode-select --install` (this needs an administrator's password).
- A **Gmail** account with 2-Step Verification turned on

Nothing else: My Spam Sieve uses only Python's standard library. There is no Google Cloud project and no OAuth consent screen.

---

## Installing on your Mac

### Step 1 — Get the files

Clone the repository into your Projects folder:

```bash
cd ~/Documents/Projects && git clone https://github.com/CyberAdvisor/MySpamSieve.git
```

This creates `~/Documents/Projects/MySpamSieve`. Everything runs from this one folder, including the scheduled Shortcuts, and your settings and logs are kept in it.

### Step 2 — Turn on 2-Step Verification

App passwords need 2-Step Verification on your Google account. Turn it on in your Google Account's security settings.

### Step 3 — Create an app password

1. Open your Google Account's **App Passwords** page.
2. Create a new app password, named something like "My Spam Sieve".
3. Google shows a 16-character password once. Copy it.

The app password only works for mail access (IMAP and SMTP). It can't be used to sign in to your Google account, and you can revoke it from the same page at any time.

### Step 4 — Make sure IMAP is on

In Gmail: **Settings → See all settings → Forwarding and POP/IMAP** → enable IMAP, if it isn't already. On the **Labels** tab, **Spam** must have **Show in IMAP** ticked (it is by default).

### Step 5 — Create credentials.json

Copy the example and put in your Gmail address and the app password:

```bash
cd ~/Documents/Projects/MySpamSieve && cp credentials.json.example credentials.json
```

```json
{
  "email": "you@gmail.com",
  "app_password": "abcd efgh ijkl mnop"
}
```

`credentials.json` gives access to your mail. It is gitignored: never share or commit it, and revoke the app password if it is ever exposed.

### Step 6 — Create config.json

```bash
cd ~/Documents/Projects/MySpamSieve && cp config.json.example config.json
```

Open `config.json` and set `digest_recipient` to your real email address. It starts as the placeholder `you@example.com`, which the digest refuses to send to.

The file also holds six sample rules, all `"enabled": false`, there only to show the format. They never run as they are. See [Rules](README.md#rules) in the README to write your own.

### Step 7 — Test it

Start with the check that deletes nothing:

```bash
cd ~/Documents/Projects/MySpamSieve && python3 debug_spam.py
```

The first lines list your rules and the Spam folder found (normally `"[Gmail]/Spam"`). Each message then shows what the rules and the Spam Domain check would do with it.

When you're happy, run a real sweep and send yourself a digest:

```bash
cd ~/Documents/Projects/MySpamSieve && python3 sweep.py
```

```bash
cd ~/Documents/Projects/MySpamSieve && python3 digest.py
```

`sweep.py` moves matching messages to Trash (or deletes them permanently, where a rule says so) and prints a summary. `digest.py` sends the digest email straight away. If anything looks wrong, read `errors.log` in the project folder.

### Step 8 — Schedule with Shortcuts

The sweep and the digest each run once a day as macOS Shortcuts automations. No other scheduler is needed. (Shortcuts' Time of Day automations repeat daily, weekly or monthly, so more than once a day isn't possible.)

**One-time setup**

1. Open **Shortcuts**.
2. In the menu bar: **Shortcuts → Settings → Advanced** → turn on **Allow Running Scripts**.

**Create the sweep shortcut**

1. Click **+** for a new shortcut.
2. Search the action library for **Run Shell Script** and drag it into the shortcut.
3. Paste this into the script box:

   ```bash
   cd ~/Documents/Projects/MySpamSieve && /Library/Developer/CommandLineTools/usr/bin/python3 sweep.py >> run.log 2>&1
   ```

4. Leave **Shell** set to `/bin/zsh`.
5. Rename the shortcut (top left) to **Spam Sweep**.
6. Close the editor.

**Create the digest shortcut**

Repeat the same steps, naming it **Spam Digest**, with:

```bash
cd ~/Documents/Projects/MySpamSieve && /Library/Developer/CommandLineTools/usr/bin/python3 digest.py >> run.log 2>&1
```

**Schedule them**

1. In Shortcuts, click the **Automation** tab in the sidebar.
2. Click **+ → Create Personal Automation → Time of Day**.
3. Set a time and **Repeat: Daily**.
4. **Next** → add the action **Run Shortcut** → pick **Spam Sweep**.
5. Turn **off** "Ask Before Running" so it runs on its own.
6. Repeat for **Spam Digest**, at a later time on the same day, also daily.

**Checking that it ran:** the automations run in the background without showing anything. After a scheduled time has passed, look at `~/Documents/Projects/MySpamSieve/run.log`: each run adds a line. The digest empties `run.log` at the start of each of its runs, so after a digest it shows just that run's line and the file never grows without limit.

---

## Updating

```bash
cd ~/Documents/Projects/MySpamSieve && git pull
```

The next scheduled run uses the new version, since the Shortcuts run from this same folder. Your `config.json`, `credentials.json` and logs are not touched. Before updating, read [CHANGELOG.md](CHANGELOG.md) for anything you need to do; coming from MySpammy (1.0.x), follow [Upgrading from MySpammy](README.md#upgrading-from-myspammy).
