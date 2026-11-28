# Dripay: Deploy to Stellar Testnet

The app uses Stellar's native claimable balances on testnet; it is not a Soroban contract, so submit Stellar Explorer transaction links instead of a contract ID.

## Deploy the web app with Render

1. **Connect the private GitHub repository.** In Render, authorize its GitHub integration to read `acker19/Dripay-On-stellar-`. The latest code is on remote `main`; the local legacy `main` branch is unsafe to push. Continue local work from `dripay-clean-main-todo`.
2. **Create the Blueprint.** In Render choose **New → Blueprint**, select this repository and the `main` branch, then apply `render.yaml`. It creates `dripay-db` (PostgreSQL), `dripay-web` (Django/Gunicorn), and `dripay-worker` (`run_keeper`).
3. **Check the persistent media disk.** The Blueprint mounts a 1 GB disk at `/var/data`; `MEDIA_ROOT` is `/var/data/media` and `USE_S3=false`. Keep one web instance because the disk is attached to that instance, not shared across instances. Uploaded documents are served through authenticated app views.
4. **Set the testnet secrets in Render's `dripay-shared-secrets` group.** Copy the fresh values from the ignored repository-root `.env` for `ISSUER_PUBLIC`, `ISSUER_SECRET`, `FEE_SOURCE_PUBLIC`, `FEE_SOURCE_SECRET`, `LIQUIDITY_PUBLIC`, `LIQUIDITY_SECRET`, and `KEYVAULT_FERNET_KEY`. Render generates `DJANGO_SECRET_KEY` and `WEBHOOK_SECRET`. Do not paste secret values into chat or commit them.
5. **Confirm production settings.** `DEBUG=false`, `DEMO_MODE=false`, `DJANGO_ENV=production`, `USE_S3=false`, `STELLAR_NETWORK=testnet`; `DATABASE_URL`, `ALLOWED_HOSTS`, and `CSRF_TRUSTED_ORIGINS` should be populated by the Blueprint. Off-chain FX, deposit, payout, KYB, and KYC providers stay `mock`.
6. **Deploy and verify.** Render runs migrations and `collectstatic`, starts Gunicorn, and starts the keeper worker. Open `https://dripay-web.onrender.com/healthz` (expect HTTP 200 and `network: testnet`), then check `/platform/health/` for Horizon and a fresh keeper heartbeat.
7. **Create hosted demo users and rehearse.** The hosted database is not seeded, and `seed_demo` is intentionally unavailable with `DEMO_MODE=false`. Open the `dripay-web` Render Shell and run `python manage.py createsuperuser`; use that platform-admin account to approve the scholarship board created through `/signup/org/`, then submit and approve a student application. Run the mock deposit-provider flow (the provider is simulated, but the resulting Stellar asset operations are on testnet), create a near-term one-time schedule, and let the keeper lock and release it. **Release Now is disabled** in live mode; use a scheduled unlock. Save the Stellar Explorer transaction links for the pitch.
8. **Prepare the submission.** Give judges access to the private GitHub repository, share the deployed URL and Explorer links, and verify the student application/dashboard/claim flow on a phone. Never expose the `.env` file.

## Still to verify

- Complete live on-chain clawback and stale-reclaim checks, then rerun the hosted acceptance flow.
- Replace the long README with the required 3–5-line hackathon submission summary and update its outdated statement that live testnet E2E has not been run.
- Confirm with the organizers that the project meets the “built during the 4 hours” rule; the existing development history cannot establish that.
- If entering the X engagement track, post during the allowed window, tag the specified accounts, and use `#BuildBeyondBorders`. Do not buy or bot engagement.
