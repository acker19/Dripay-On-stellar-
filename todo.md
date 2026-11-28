# Dripay: Remaining Actions

The local build, live testnet rehearsal, and push to the private repository are complete. These are the remaining actions for hosted acceptance.

## Your actions

1. **Configure Render**
   - Deploy the services described in `render.yaml` (web, worker, and Postgres).
   - Configure the persistent disk for uploaded files.
   - Configure `DEBUG=false`, `DATABASE_URL`, `ALLOWED_HOSTS`, and `CSRF_TRUSTED_ORIGINS` for the deployed host.
   - Set a fresh `DJANGO_SECRET_KEY`; copy the fresh Stellar keys, `KEYVAULT_FERNET_KEY`, and `WEBHOOK_SECRET` from the ignored root `.env` into Render's secret settings. Never paste secret values into chat or commit them.
   - Use `DEMO_MODE=false` for live testnet verification. The local demo uses a simulated gateway for its Release Now shortcut.
2. **Share the deployed URL** once Render is running so the hosted health page and keeper can be checked.
3. **Verify the phone experience** on the deployed site: open the student application, review the student dashboard and tranche countdown, then test the claim-to-bank flow.
4. **Use the clean-history branch for future pushes.** The pushed commit is on remote `main`; the local legacy `main` branch still has the old history. Continue from `dripay-clean-main-final`, not the old local branch.

## Agent follow-up

- Complete live clawback and stale-reclaim verification on testnet, then rerun the final checks against the hosted deployment.
