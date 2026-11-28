# Dripay Project Summary

## Elevator pitch

Dripay helps scholarship boards send cross-border student support in scheduled installments instead of releasing an entire award at once. It combines a scholarship-management dashboard with Stellar testnet transactions, so each grant tranche can be locked until its scheduled release and verified on-chain.

## How it works

1. A scholarship board creates an organisation, completes KYB review, and configures its student application portal.
2. Students apply and submit supporting documents. Organisation admins review applications and approve beneficiaries.
3. The sponsor funds its vault through a **mock deposit and FX provider**. In the demo, the fiat rails are simulated; the related USDT asset operations use Stellar testnet.
4. The sponsor creates a schedule. A background keeper locks each tranche in a Stellar claimable balance with an unlock condition. An early claim is rejected; when due, the keeper releases the tranche.
5. Students see their award status and countdown, then complete a **simulated bank payout** with a receipt. Stellar transaction links provide public proof of the on-chain steps.

The app also includes role-based dashboards, an organisation ledger, transaction history, audit records, and recovery paths for failed or delayed Stellar operations.

## Technology

- **Backend:** Python 3.12 and Django 5.2, using Django templates and server-rendered views.
- **Frontend:** Tailwind CSS, HTMX, Alpine.js, and Lucide icons for responsive dashboards and interactive forms.
- **Database:** PostgreSQL on Render; SQLite can be used for local development.
- **Blockchain:** `stellar-sdk` with Stellar Horizon on **testnet**. Dripay uses issued USDT and native Stellar claimable balances; it does **not** deploy a Soroban smart contract.
- **Background processing:** A Django management-command worker (`run_keeper`) processes scheduled locks and releases.
- **Hosting:** Render Free runs Gunicorn and the keeper loop in one web service, with Free PostgreSQL for application data. The startup command migrates and idempotently seeds demo users. Postgres survives web-service restarts but the Free database expires after 30 days and has no backups. Uploaded documents use temporary storage and can be lost on restart or spin-down.
- **Key protection:** Custodial wallet secrets are encrypted with Fernet; deployment secrets are supplied through environment settings, not committed to the repository.
- **Integrations:** FX, deposit, payout, KYB, and KYC providers are mocked in demo mode. No real bank transfer or fiat conversion occurs.

## Development and verification tools

- Git and GitHub for source control and collaboration.
- Render for deployment and environment configuration.
- Stellar Horizon and Friendbot for testnet account operations; Stellar Expert for inspecting transaction links.
- Pytest and Django checks for application validation; Black and Ruff for formatting and linting.
- PowerShell for local Windows development and server commands.

## What has been built and checked

The project includes the scholarship application and approval flow, treasury and ledger workflows, scheduled disbursements, beneficiary dashboards, payout receipts, audit logging, and role-aware navigation. Stellar handling includes testnet wallet provisioning, claimable-balance creation and release, early-claim rejection, Horizon pagination, and retry/recovery for interrupted operations.

A live testnet end-to-end rehearsal was completed earlier: test deposits triggered testnet asset operations, tranches were locked, early claims were rejected, and due tranches were released. The rehearsal produced Stellar Explorer transaction links. The current Render Blueprint is intentionally a login showcase with `DEMO_MODE=true` and `gateway: simulated`; it does not produce real Stellar transactions. Render Free services can sleep when idle, so the keeper may not process scheduled releases on time while the web service is asleep.

## Demo and production limits

Testnet assets have no real-world value. Because the project uses native Stellar transactions rather than Soroban, provide successful **Stellar Explorer transaction links** as the on-chain evidence, not a contract ID. Real bank payouts, FX, KYB/KYC, and production custody are outside this demo and require licensed providers, production-grade key management, and a separate security review.
