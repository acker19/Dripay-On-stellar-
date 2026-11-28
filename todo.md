# Dripay: Free Render Demo and Testnet Proof

The app uses Stellar's native claimable balances on testnet; it is not a Soroban contract, so submit Stellar Explorer transaction links instead of a contract ID.

## Deploy the web app with Render

1. **Connect the repository.** In Render, authorize GitHub access to `acker19/Dripay-On-stellar-` and select the `main` branch.
2. **Create the Blueprint.** Choose **New → Blueprint** and apply `render.yaml`. It creates a Free web service and Free PostgreSQL database; it does not need a worker or persistent disk.
3. **Use these service commands.** Build: `pip install -r requirements.txt && python manage.py collectstatic --noinput`. Start: `python manage.py migrate --noinput && python manage.py seed_demo && (python manage.py run_keeper &) && exec gunicorn config.wsgi:application --bind 0.0.0.0:$PORT`. The start command runs migrations and the idempotent demo seeder before serving the app, since Free services have no Shell or one-off jobs.
4. **Keep the database and key stable.** Demo users/application records live in Render Postgres and survive web-service sleep/redeploy. Set `KEYVAULT_FERNET_KEY` once and never rotate it after wallet data exists. The Free database is limited to 1 GB, has no backups, and expires 30 days after creation; export the database before expiry or use another managed/paid Postgres for longer retention. Uploaded files are on temporary storage and can be lost.
5. **Show these demo credentials.** `platform@dripay.demo`, `org@dripay.demo`, and `student1@dripay.demo` all use `Dripay123!`. The platform-admin credentials are public; use only for this simulated demo.
6. **Keep the deployment in demo mode.** The Blueprint sets `DEMO_MODE=true`; the FakeGateway and mock integrations do not send real funds or create real Stellar transactions. The free web service sleeps after 15 minutes without traffic, so the first request can take about a minute and the keeper pauses while it sleeps.
7. **Prepare the submission.** Share the deployed URL and demo credentials, and verify login as the platform admin, organisation admin, and student. Never expose the repository-root `.env` file.

## Produce the required Stellar testnet proof

The Free Render demo uses `DEMO_MODE=true` and `FakeGateway`, so it cannot produce real Stellar transactions. Render Free also does not provide Shell or one-off jobs. For live testnet evidence, use a separate secured environment with `DEMO_MODE=false` and fresh testnet credentials; run `python scripts/e2e_testnet.py` there and share only successful Stellar Explorer transaction links. Never use the public demo password or demo database for live funds.

## Still to verify

- Complete live on-chain clawback and stale-reclaim checks, then rerun the hosted acceptance flow and save its Explorer links.
- Replace the long README with the required 3–5-line hackathon submission summary and update its outdated statement that live testnet E2E has not been run.
- Confirm with the organizers that the project meets the “built during the 4 hours” rule; the existing development history cannot establish that.
- If entering the X engagement track, post during the allowed window, tag the specified accounts, and use `#BuildBeyondBorders`. Do not buy or bot engagement.
