# Dripay

Dripay is a Django/HTMX scholarship-disbursement demo. Sponsors convert simulated Naira deposits to test USDT, lock it in Stellar claimable balances, then release it to beneficiaries on schedule. Naira deposits, FX quotes, bank verification, payouts, and notifications use mock providers by default; the demo does not move real money.

## Architecture

- `apps/accounts`, `organizations`, and `beneficiaries` handle roles, KYB, portals, applications, and evidence.
- `apps/wallets` provisions custodial test wallets and encrypts user signing keys with Fernet.
- `apps/treasury` tracks deposits, conversions, Stellar transactions, and append-only ledger entries.
- `apps/disbursements` plans schedules and drives lock, release, clawback, and reclaim workflows.
- `apps/payouts` handles mock bank payouts and PDF receipts.
- `apps/stellar_gateway` is the only application module that calls the Stellar SDK. Select `FakeGateway` with `DEMO_MODE=true` or Horizon testnet with `DEMO_MODE=false`.
- `apps/integrations` contains mock FX, deposit, payout, KYB, KYC, and notification adapters.
- `apps/audit` records sensitive user and system actions.

All wallet keys are custodial in this testnet demo. Production use requires a KMS/HSM, wallet connection, licensed payment partners, provider credentials, and an independent security review. Do not use mainnet credentials or real customer funds.

## Local setup (Windows PowerShell)

Use Python 3.12. SQLite and demo mode are the local defaults. Create an ignored `.env` only if you need to override local settings. Start the optional PostgreSQL service with `docker compose up -d db` if you want to test against PostgreSQL.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python manage.py migrate
python manage.py seed_demo
```

In separate terminals, run the web app and keeper. The keeper retries wallet setup, pending claimable-balance locks, due releases, payout finalisation, and confirmed mock deposits:

```powershell
python manage.py runserver
python manage.py run_keeper
```

Open `http://127.0.0.1:8000/`. Demo accounts use the password `Dripay123!`:

- Platform admin: `platform@dripay.demo`
- Organisation admin: `org@dripay.demo`
- Beneficiary: `student1@dripay.demo`
- Pending applicant: `pending-student@dripay.demo`

The local demo uses `DEMO_MODE=true` and `FakeGateway`. Keep mock provider settings enabled unless you have deliberately configured and reviewed a real provider adapter.

## Stellar testnet bootstrap

The bootstrap command is opt-in and contacts Stellar testnet/Friendbot. Configure the environment for Horizon and testnet, then run:

```powershell
python scripts/bootstrap_stellar.py
python manage.py bootstrap_stellar
```

Never put key values in `.gitignore`; it contains file patterns, not secrets. Put fresh credentials in the repository-root `.env` (ignored by Git) or a secure environment manager. It prints generated testnet account environment lines to the terminal; copy them directly into a secure local environment store, never into source control, tickets, or logs. Set `DEMO_MODE=false` only after configuring the issuer, fee-source, liquidity, and Fernet keys. A live testnet run has not been performed in this checkout because those credentials are not configured.

With testnet keys configured, the end-to-end rehearsal creates a fresh organisation and two student wallets, simulates a deposit, locks two timed tranches per student, proves an early claim is rejected, waits for both unlocks, and prints explorer links:

```powershell
python scripts/e2e_testnet.py
```

The same flow is available as an opt-in test with `python -m pytest -m testnet`. Normal `pytest` runs skip network-writing tests.

## Demo walkthrough

1. Sign in as the organisation admin, review KYB, and use Fund Vault to simulate a Naira transfer.
2. Open the organisation's student application portal, submit an application and award letter, then approve it.
3. Create a schedule and let the keeper process its claimable balances. In demo mode, Release Now shortens the demo path without changing production unlock semantics.
4. Sign in as the beneficiary, review the released amount, and complete a mock bank payout to generate a receipt.

The persistent banner identifies the Stellar testnet and simulated rails. Mock outputs should remain visibly labelled as simulated.

## Checks

The repository's `make check` target runs Black, Ruff, and pytest. On Windows without GNU Make, run the equivalent commands:

```powershell
python -m black --check .
python -m ruff check .
python -m pytest -q
python manage.py makemigrations --check --dry-run
python manage.py check
```

## Deployment: Render Free demo

`render.yaml` creates a Free web service and Free PostgreSQL database. The web service has an ephemeral filesystem, so SQLite and uploaded files are not durable; the PostgreSQL database is where demo users and application data persist. Render Free Postgres is limited to 1 GB, has no backups, and expires 30 days after creation. Export the database before expiry, or use another managed PostgreSQL provider / paid database if the demo must last longer.

The Blueprint runs these commands:

**Build command**

```sh
pip install -r requirements.txt && python manage.py collectstatic --noinput
```

**Start command**

```sh
python manage.py migrate --noinput && python manage.py seed_demo && (python manage.py run_keeper &) && exec gunicorn config.wsgi:application --bind 0.0.0.0:$PORT
```

Migrations and the idempotent demo seeder run at service startup because Free services don't provide Shell or one-off jobs. The seeder makes sure the showcase logins exist after a restart; keep `KEYVAULT_FERNET_KEY` unchanged so stored demo wallet secrets remain decryptable. If setting it for the first time, generate one with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` and save it in Render's `dripay-shared-secrets` group. If the service already has a key, keep that value. The Blueprint generates `DJANGO_SECRET_KEY` and `WEBHOOK_SECRET`; no Stellar account keys are required in simulated demo mode. `run_keeper` runs beside Gunicorn in the single Free web service.

**Showcase logins** (the password is intentionally public for this demo):

- Platform admin: `platform@dripay.demo`
- Organisation admin: `org@dripay.demo`
- Student: `student1@dripay.demo`
- Password: `Dripay123!`

The Blueprint sets `DEMO_MODE=true`, so Stellar operations and payment integrations are simulated and no real funds move. Treat the platform-admin login as public; don't use this deployment for real users or funds. Free web services sleep after 15 minutes without traffic, so the first request can take about a minute and the keeper won't process scheduled releases while asleep. Uploaded files under `/tmp` can disappear after a restart or spin-down.

## Limitations and roadmap

This checkout uses custodial testnet wallets and simulated Naira, FX, KYB/KYC, bank, and notification integrations. Live Horizon E2E and hosted deployment still require configured testnet credentials and operator verification. Before production, replace mock payment/KYB/KYC adapters with licensed providers, move signing keys to a KMS/HSM, add wallet connection, complete an independent security review, and rehearse monitoring, backup, and recovery procedures.
