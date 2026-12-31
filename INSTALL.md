# Installation

For the optional [email support feature](README.md#email-support), use your default mail app. No support account or additional software is required.

**Usage reporting** is on by default. You can switch it off in **Settings → Usage reporting**. The first successful sweep starts a 24-hour wait before any count can be sent. See [what GoatCounter receives](README.md#usage-reporting).

## Requirements

- A Mac with the **Shortcuts** app (macOS 12 Monterey or later)
- Apple's **Command Line Tools**, which provide Python 3.9 and Git at `/Library/Developer/CommandLineTools/usr/bin/`. If `python3` isn't there, install them with `xcode-select --install` (this needs an administrator's password).
- A **Gmail** account with 2-Step Verification, an **iCloud Mail** account, or both

Nothing else: My Spam Sieve uses only Python's standard library.

---

## Installing on your Mac

### Step 1 — Get the files

```bash
mkdir -p ~/Documents/Projects && cd ~/Documents/Projects && git clone https://github.com/CyberAdvisor/MySpamSieve.git
```

This creates `~/Documents/Projects/MySpamSieve`. Everything runs from this one folder, and your settings and logs are kept in it.

### Step 2 — Allow scripts in Shortcuts

1. Open **Shortcuts**.
2. In the menu bar: **Shortcuts → Settings → Advanced** → turn on **Allow Running Scripts**.

### Step 3 — Make the control panel's Shortcut

1. Press **Cmd-N** for a new Shortcut and name it **Spam Sieve Panel**.
2. Search the actions for **Run Shell Script** and double-click it.
3. Replace what's in the script box with:

   ```bash
   /Library/Developer/CommandLineTools/usr/bin/python3 "$HOME/Documents/Projects/MySpamSieve/panel.py"
   ```

4. Click **Run**. If the Mac asks for permission to run the script or open your Documents folder, choose **Always Allow** or **Allow**.

The control panel opens in your browser. Once you've added an account, opening it also starts a sweep each time.

### Step 4 — Add your accounts

In the control panel, choose **Settings**. An app password only works for mail, and you can cancel it at any time.

**Gmail**

1. In Gmail: **Settings → See all settings → Labels**. **Spam** must have **Show in IMAP** ticked (it is by default).
2. In the control panel, choose **Make an app password for Gmail**, and make one called My Spam Sieve.
3. Put your address and the app password in **Gmail Spam**, then choose **Save and test sign-in**.

**iCloud**

1. Choose **Make an app password for iCloud**. Under **Sign-In and Security**, choose **App-Specific Passwords** and add one called My Spam Sieve.
2. Put your iCloud Mail address (`@icloud.com`, `@me.com` or `@mac.com`) and the app password in **iCloud Junk**, then choose **Save and test sign-in**.

If the Mac asks about the Keychain, choose **Always Allow**, so the daily run can read the password by itself.

The digest goes to the first address you save. Change it under **Digest**.

### Step 5 — Make your rules and try them

1. On **Home**, choose **Make a rule** beside a message, or **Add a rule** on **Rules**. Choose **Try it** to see what a rule would catch. See [Rules](README.md#rules) in the README.
2. When you're happy, choose **Sweep now** on **Home**. This really moves mail to Trash.
3. Choose **Send digest now** to see the email.

### Step 6 — Schedule the daily run

1. In **Shortcuts**, make another Shortcut, named **Spam Sieve Daily**, with a **Run Shell Script** action holding:

   ```bash
   cd ~/Documents/Projects/MySpamSieve && /Library/Developer/CommandLineTools/usr/bin/python3 daily.py >> run.log 2>&1
   ```

2. Click **Run** once, and allow anything it asks. This does a real sweep and sends a digest.
3. Click **Automation** in the sidebar, then **+ → Create Personal Automation → Time of Day**.
4. Set a time and **Repeat: Daily**.
5. **Next** → add the action **Run Shortcut** → pick **Spam Sieve Daily**.
6. Turn **off** "Ask Before Running" so it runs on its own.

To have your mail swept as soon as junk arrives as well, turn on **Sweep as soon as junk arrives** under **Automatic sweeping** in the control panel's **Settings**. The daily run starts it again after the Mac restarts. See [Automatic sweeping](README.md#automatic-sweeping).

The Mac has to be on, awake and logged in at that time. If a run is missed, the control panel and the next digest say so.

---

## Updating

For 1.x or MySpammy, follow the [older upgrade instructions](UPGRADING.md) first. For 2.x, read [Updating to 3.0](README.md#updating-to-30) before updating an existing installation. Pause automatic activity and make a private backup first. The new runtime requires `activity.py` and `usage.py` along with the other programs and the web folder.

```bash
cd ~/Documents/Projects/MySpamSieve && git pull
```

After updating to 3.0.1, reopen the control panel with its Shortcut. If automatic sweeping is on, the new monitor starts a fresh uptime counter. Home may briefly show **Unavailable** while it starts. The first sweep or settings save adds permanent rule IDs and keeps a private recovery copy. Check your digest recipient and preferred delivery mode. For changes by version, see the [changelog](CHANGELOG.md).
