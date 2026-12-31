# Moving Baku to a new Railway account without losing data

Baku keeps balances and settings in `economy.db` on a Railway Volume mounted at `/data`
(`DATA_DIR` or `RAILWAY_VOLUME_MOUNT_PATH`, see `db.py`). The data lives on the volume, not in git.
Never put tokens, passwords or Railway API keys in this file.

Steps marked **Before** must be finished before the old plan ends.

## 1. Back up first (Before)
- [ ] Copy `/data/economy.db` from the running service to your PC.
- [ ] Copy the `backups/` and `autosaves/` folders from the same volume too.
- [ ] Note the date and the service name, so the copy is easy to identify.
- [ ] Open the copy in DB Browser for SQLite or similar and check that the tables and balances look right.
- [ ] Keep the copy until the new account has been checked (step 6).

## 2. Check plan and billing (Before)
- [ ] Confirm the old workspace is on an active Hobby or Pro plan. Transfer is blocked otherwise.
- [ ] On the new account, set up the payment method. Billing moves to the new workspace on transfer.
- [ ] Confirm the new account is an Admin of the workspace the project will go to.

## 3. Check for blockers
- [ ] If the project has a Bucket, save its contents and delete the Bucket first. Buckets block transfers.
- [ ] List every person with project-only access. They must be added again after the move.
- [ ] Note the environment variable names (not their values). Confirm they are still there after the move.

## 4. Transfer the project
- [ ] Option A: Project Settings → Transfer project, choose the new workspace, and accept on the new account.
- [ ] Option B: Add the new account as a project member, then Project Settings → Members → Transfer Ownership.
- [ ] Accept the transfer on the new account within 24 hours of the email.

## 5. Check the move on the new account
- [ ] The volume is still attached at `/data`, and `DATA_DIR=/data` is still set.
- [ ] The bot logs show `Using database` with `economy.db`, and a backup line from startup.
- [ ] In Discord, check a few known balances and the server settings.
- [ ] Re-add anyone who had project-only access.
- [ ] Check the domain and the dashboard still load.

## 6. Keep the copy
- [ ] Keep the local `economy.db` backup for at least two weeks after the move.

## Fallback: rebuild on a new project
Use this only if the transfer fails. The old project stays as it is until the new one works.
1. Create a new project on the new account and add the Baku service from this repo.
2. Attach a Volume and mount it at `/data`.
3. Set `DATA_DIR=/data` and the other variables from step 3.
4. Upload the backed-up `economy.db` into `/data` (use the Railway CLI or the service shell).
5. Redeploy. The bot takes its own backup on start and restores missing server settings from the autosaves.
6. Run the checks in step 5.

## Notes
- Check the menu names against Railway's official docs before you start, because they may have changed.
- Do not delete the old project until the new one has run for a few days with correct balances.
