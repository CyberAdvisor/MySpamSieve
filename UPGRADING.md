# Recovery and older upgrades

Already using 2.x? Start with [Updating to 3.0](README.md#updating-to-30). For earlier versions, follow the section for [1.x](#upgrading-from-1x) or [MySpammy](#upgrading-from-myspammy).

## Recovery and rollback

Before changing versions, pause all scheduled Shortcuts and turn off automatic sweeping if enabled. Wait for any active sweep to finish. **Make a private copy of the entire installation**, including settings, state, logs and any older credentials file. Keep it separate from the working folder. A folder backup does not include passwords stored in Keychain.

On upgrade, 3.0 keeps a private copy of earlier files in `before-3.0/`. A settings save or sweep assigns permanent rule IDs. The first sweep rechecks existing messages. Remaining mail without reporting history can appear as new.

- **Unreadable settings.** If the panel offers recovery, restore the last valid settings. Each valid save refreshes the recovery copy. Recovery switches off permanent deletion and usage reporting and preserves damaged settings separately in dated `config.broken-*.json` files. Check your accounts, recipient and rules before continuing.
- **Unreadable activity history.** The app keeps damaged records in a dated `damaged-state-` folder. You may see previously reported messages again.
- **Returning to an earlier version.** Pause automation, preserve the current installation, then restore the earlier code and its matching settings and state together in a separate folder. Check the paths in both Shortcuts. Compare activity since the backup with the restored logs to avoid repeating reports. Run only one installation against a mailbox. Restoring files cannot undo changes on the mail server.

## Upgrading from 1.x

### Steps to update

1. Follow the [backup precautions](#recovery-and-rollback). Keep a private copy of `credentials.json` if you may need to return to 1.1.6. Check the existing deletion setting before opening the new panel. Opening the panel with an enabled account starts a sweep.
2. For a Git installation in the standard folder, update the code.

   ```bash
   cd ~/Documents/Projects/MySpamSieve && git pull
   ```

3. Create the [control panel Shortcut](INSTALL.md#step-3--make-the-control-panels-shortcut) and run it. In **Settings → Gmail Spam**, leave the app password empty and choose **Save and test sign-in** to move the existing password to Keychain.
4. The panel verifies the original Gmail address using its Keychain password before offering **Delete credentials.json**. Confirm only when you’re ready. If verification fails, keep the file and check the original account.
5. Optionally [add iCloud](INSTALL.md#step-4--add-your-accounts). Review your rules and digest recipient. A rule can only move messages to Trash, even if an older rule specified `perm_delete`. The built-in domain check has its own [deletion setting](README.md#safety).
6. Choose **Sweep now** and **Send digest now** on Home. Check both the folders and the email.
7. Replace the script in your old **Spam Sweep** Shortcut with the daily command below. It now handles the sweep and the digest.

   ```bash
   cd ~/Documents/Projects/MySpamSieve && /Library/Developer/CommandLineTools/usr/bin/python3 daily.py >> run.log 2>&1
   ```

8. Enable the automation for that daily Shortcut. Keep the old **Spam Digest** automation disabled to avoid duplicate mail.

If you return to 1.1.6, restore its original settings, credentials and separate Shortcuts from your backup. That version skips rules saved in the newer control panel.

## Upgrading from MySpammy

MySpammy was the original folder for Gmail Spam Cleaner. Version 1.1.0 changed the name to My Spam Sieve.

1. Follow the [backup precautions](#recovery-and-rollback). Confirm the old folder exists and there is no existing `MySpamSieve` folder at the destination. If both exist, keep them separate until you know which contains your current settings.
2. Rename the old folder.

   ```bash
   cd ~/Documents/Projects && mv MySpammy MySpamSieve
   ```

3. For a Git installation, point the renamed folder at the current repository.

   ```bash
   cd ~/Documents/Projects/MySpamSieve && git remote set-url origin https://github.com/CyberAdvisor/MySpamSieve.git
   ```

4. Replace `MySpammy` with `MySpamSieve` in the old Shortcut paths. Follow [Steps to update](#steps-to-update) to get the code, migrate the account and combine the daily tasks.
5. Update any mail filters or searches that refer to **Spam Cleaner Digest**. The subject now begins with **My Spam Sieve Digest**.

If fewer rules are working than expected, check Home for problems and edit the affected rules. A missing pattern, a quoted boolean such as `"false"` or a duplicate rule name can cause a rule to be skipped.
