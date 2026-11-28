# Dripay: Agent Build Guide

> Hand this whole file to your AI coding agent. It is written to be followed top to bottom.
> Product name: **Dripay**. (Older drafts used "DripPay" and "DeepPay". Use only "Dripay" in code, UI and docs.)

---

## 0. Your role and working rules

You are a **senior software engineer** building Dripay for a live hackathon demo (Build Station, 27 to 28 November 2026). You own the codebase end to end: design, implementation, tests, seed data, deployment config and a short README.

### Non-negotiable rules

1. **Follow this document.** If something is missing, make the smallest reasonable choice, write it in `docs/ASSUMPTIONS.md` (one line each, with the reason), and keep going. If a missing decision would change the architecture or touch money handling, stop and ask the human instead of guessing.
2. **Money is never a float.** Use `decimal.Decimal` everywhere. NGN has 2 decimal places, USDT on Stellar has 7. Round down (`ROUND_DOWN`) whenever you convert.
3. **Every action that moves money or changes a tranche state must be idempotent.** Running it twice must never pay twice.
4. **Only one module may talk to Stellar** (`apps/stellar_gateway`). Only one package may talk to the outside world for Naira rails, FX and KYB (`apps/integrations`). Business code calls interfaces, never vendors.
5. **No secrets in code, logs, templates, the database in plaintext, or git.** Details in section 12.
6. **Never fake success.** If a Stellar call fails, the UI shows a plain-language error and the tranche stays in a recoverable state. Everything simulated is labelled "Simulated" in the UI.
7. **Work in milestones (section 14).** Finish one, run its tests, commit, then start the next. Do not start stretch work before every "Must" item passes.
8. **No placeholder code** (`pass`, `TODO`, `raise NotImplementedError`) in any code path used by the demo.
9. **Ask before assuming** on anything marked **[ASK]** in this document.

### Decisions already made by the founder (do not revisit)

| Topic | Decision |
|---|---|
| On-chain lock | **Stellar claimable balances**, written in Python. No Soroban or Rust in this build. Soroban is roadmap only. |
| Language and framework | Python 3.12, Django 5 |
| Naira deposit, FX rate, bank payout | **Simulated** behind swappable adapter interfaces (section 8) |
| Vault asset on testnet | **Self-issued test USDT** (asset code `USDT`, issuer created by the bootstrap script) |
| Network | Stellar **testnet** only |
| Demo scope | The **Scholarship flow** end to end. Recurring corporate and family allowances use the same engine but are not demoed first. |

---

## 1. Product summary

Dripay is a disbursement platform for Nigeria. A sponsor (scholarship board, SIWES employer, or parent) deposits Naira. Dripay converts it to a stablecoin, locks it on Stellar as time-locked claimable balances, releases each payment at its scheduled time, converts it back to Naira and pays the beneficiary's bank account.

**The problem it solves:** beneficiaries wait months for stipends that are late, partly paid or unexplained, and they cannot see where the money is. Dripay makes funds **visibly locked**, **released on time automatically**, and **independently verifiable** on a public block explorer.

### Actors

| Actor | Role code | What they do |
|---|---|---|
| Platform admin (Dripay staff) | `PLATFORM_ADMIN` | Approves organisation verification (KYB), runs demo tools |
| Organisation admin | `ORG_ADMIN` | Funds the vault, approves students, creates and manages disbursement schedules, claws back unreleased funds |
| Beneficiary (student, intern, dependant) | `BENEFICIARY` | Applies through the organisation's link, sees locked funds and countdowns, claims released money to a bank account |

### Core promise (the thing every design choice protects)

> Once funds are locked, nobody can divert them. Before unlock, only the sponsor can pull them back (clawback). After unlock, only the beneficiary can receive them, until a long grace period passes.

---

## 2. Tech stack

| Layer | Choice |
|---|---|
| Backend | Python 3.12, Django 5.x |
| Database | PostgreSQL 15+ (SQLite is acceptable only for the first scaffold) |
| Frontend | Django templates, **HTMX** for partial refresh, **Tailwind CSS via CDN** (no JS build step), a little Alpine.js for dropdowns and modals |
| Stellar | `stellar-sdk` for Python (version 11 or newer; check the installed version's method names before using the snippets here) |
| Background work | A **management command worker** (`python manage.py run_keeper`) that loops every 10 seconds. No Celery, no Redis. |
| Secrets encryption | `cryptography` (Fernet) behind a `KeyVault` interface |
| PDF receipts | `reportlab` |
| Config | `django-environ` |
| Static files | `whitenoise` |
| Server | `gunicorn` |
| Tests | `pytest`, `pytest-django`, `freezegun`, `responses` |
| Lint and format | `ruff` and `black` |
| Rate limiting | `django-ratelimit` on login, sign-up and payout endpoints |

Deploy target: Render or Railway with three processes: **web**, **worker** (the keeper), and **Postgres**. Provide `render.yaml` or a `Procfile`.

---

## 3. Repository layout

```
dripay/
  manage.py
  pyproject.toml
  .env.example
  README.md
  docs/ASSUMPTIONS.md
  config/
    settings/{base.py,dev.py,prod.py}
    urls.py  wsgi.py
  apps/
    core/            # money utils, time utils, base templates, mixins, error pages
    accounts/        # custom User, roles, auth views, permission mixins
    organizations/   # Organization, KYB, portal config, cohorts, review queue
    beneficiaries/   # Application, profile, evidence files, bank accounts
    wallets/         # Wallet model, KeyVault, provisioning
    treasury/        # Deposit, FxQuote, Conversion, LedgerEntry
    disbursements/   # Schedule, Tranche, planners, services, keeper jobs
    payouts/         # Payout, receipts
    stellar_gateway/ # the ONLY code that imports stellar_sdk
    integrations/    # adapter interfaces + mock implementations
    audit/           # AuditLog
  templates/  static/
  scripts/{bootstrap_stellar.py,e2e_testnet.py}
  tests/
```

Use `apps.<name>` as the Django app path.

---

## 4. Domain model

Use UUID primary keys (`uuid4`) on every model that appears in a URL. Add `created_at` and `updated_at` to every model. Store all datetimes in UTC; display in **Africa/Lagos (WAT, UTC+1)**. Set `TIME_ZONE = "Africa/Lagos"`, `USE_TZ = True`.

### 4.1 accounts

**User** (custom, email as the login identifier)
`email` (unique), `full_name`, `phone`, `role` (`PLATFORM_ADMIN | ORG_ADMIN | BENEFICIARY`), `is_active`, `email_verified_at` (nullable).

### 4.2 organizations

**Organization**
`name`, `slug` (unique, used in the student link), `type` (`SCHOLARSHIP_BOARD | CORPORATE | FAMILY`), `kyb_status` (`DRAFT | SUBMITTED | VERIFIED | REJECTED`), `kyb_reviewed_by`, `kyb_note`, `admin` (FK User), `treasury_wallet` (FK Wallet, nullable until verified), `verified_badge` (computed from `kyb_status`).

**OrganizationKyb** (one to one)
`registration_number` (CAC), `tax_id`, `signatory_name`, `signatory_email`, `signatory_phone`, `document` (file), `submitted_at`. For `FAMILY` type, require only: full name, phone, ID document.

**PortalConfig** (one to one with Organization)
`required_fields` (JSON list from: `matric_number`, `institution`, `national_id`, `course`, `level`), `award_letter_required` (always true, locked), `welcome_text`, `is_accepting_applications`.

**Cohort**
`organization`, `name`. **CohortMembership**: `cohort`, `beneficiary_profile`.

### 4.3 beneficiaries

**BeneficiaryProfile**
`user`, `organization`, `legal_name`, `matric_number`, `institution`, `course`, `level`, `national_id_last4`, `national_id_hash` (salted hash; never store the full number), `wallet` (FK Wallet), `status` (`APPLIED | NEEDS_REUPLOAD | APPROVED | REJECTED | SUSPENDED`), `reviewed_by`, `review_note`.

**EvidenceFile**
`profile`, `kind` (`AWARD_LETTER | ID | OTHER`), `file`, `content_type`, `size_bytes`, `sha256`.

**BankAccount**
`profile`, `bank_code`, `bank_name`, `account_number` (10 digits), `account_name` (from name enquiry), `verified_at`, `is_default`.

### 4.4 wallets

**Wallet**
`owner_type` (`ORG_TREASURY | BENEFICIARY | PLATFORM_FEE | PLATFORM_LIQUIDITY | ISSUER`), `public_key` (unique), `secret_ciphertext` (encrypted; null for platform wallets whose secrets live only in environment variables), `status` (`PENDING | FUNDED | TRUSTLINE_READY | FAILED`), `last_error`, `funded_at`.

### 4.5 treasury

**Deposit** (simulated Naira in)
`organization`, `amount_ngn`, `reference` (unique), `source` (`MOCK_TRANSFER`), `status` (`PENDING | CONFIRMED | CONVERTED | FAILED`), `virtual_account_number`, `confirmed_at`.

**FxQuote**
`pair` (`NGN_USDT`), `rate_ngn_per_usdt`, `provider`, `quoted_at`, `valid_until` (quoted_at + 15 minutes), `provider_quote_id`.

**Conversion**
`kind` (`NGN_TO_USDT | USDT_TO_NGN`), `quote`, `amount_in`, `amount_out`, `stellar_tx` (FK, nullable), `deposit` (FK, nullable), `tranche` (FK, nullable).

**LedgerEntry** (append only, never updated or deleted)
`account_key` (for example `org:<uuid>:usdt`, `ben:<uuid>:ngn`, `platform:ngn_clearing`), `currency` (`NGN | USDT`), `amount` (signed Decimal), `kind` (`DEPOSIT | CONVERSION | LOCK | RELEASE | CLAWBACK | PAYOUT_HOLD | PAYOUT_SETTLED | PAYOUT_REVERSED | ADJUSTMENT`), `ref_type`, `ref_id`, `tx_hash` (nullable), `memo`. Balances are computed by summing entries. Posting a debit that would make an NGN balance negative must fail, protected by `select_for_update` on a per-account lock row.

### 4.6 disbursements

**Schedule**
`organization`, `mode` (`ONE_TIME | RECURRING`), `denomination` (`NGN_EQUIVALENT | FIXED_USDT`), `amount_per_tranche` (NGN or USDT depending on denomination), `frequency` (`WEEKLY | MONTHLY | QUARTERLY | DEMO_MINUTE`), `start_at`, `cycles` (1 to 24), `note` (max 80 chars), `status` (`DRAFT | LOCKING | ACTIVE | PARTIAL | COMPLETED | CANCELLED | FAILED`), `created_by`, `fx_buffer_pct` (copied from settings at creation).

**ScheduleBeneficiary**: `schedule`, `profile`. (Selected students, a cohort, or all approved.)

**Tranche**
`schedule`, `profile`, `index` (0-based), `unlock_at` (UTC), `ngn_target` (nullable for fixed USDT), `usdt_locked`, `balance_id` (Stellar claimable balance ID, nullable until locked), `status` (below), `idempotency_key` (**unique**: `"{org_id}:{schedule_id}:{profile_id}:{index}"`), `lock_tx`, `release_tx`, `clawback_tx` (FKs to StellarTx), `fx_quote` (nullable), `usdt_to_platform`, `usdt_excess_returned`, `ngn_credited`, `needs_attention` (bool), `attempts`, `next_attempt_at`, `last_error`.

**Tranche status machine**

```
PENDING_LOCK ──lock tx ok──▶ LOCKED ──unlock_at + 10s passed──▶ UNLOCKED_CONVERTING
                                │                                      │
                                │ (before unlock, org action)          │ claim + convert tx ok
                                ▼                                      ▼
                           CLAWED_BACK                          READY_TO_CLAIM
                                                                       │ payout confirmed
                                                                       ▼
                                                              CLAIMED_TO_BANK
FAILED_LOCK: lock tx failed after retries (schedule shows PARTIAL)
```

Transitions only happen inside service functions that use `select_for_update()` and write an `AuditLog` row. Direct `tranche.status = ...` assignments elsewhere are a bug.

**StellarTx** (every submitted transaction is recorded)
`purpose` (`BOOTSTRAP | WALLET_SETUP | LOCK_BATCH | CLAIM_CONVERT | CLAWBACK | EARLY_RELEASE_DEMO | RECLAIM | MINT_DEPOSIT`), `hash` (unique, computed **before** submitting), `envelope_xdr`, `status` (`PREPARED | SUBMITTED | SUCCESS | FAILED | EXPIRED`), `result_code`, `ledger`, `submitted_at`, `explorer_url` (property).

### 4.7 payouts

**Payout**
`profile`, `bank_account`, `amount_ngn`, `status` (`PENDING | PROCESSING | SUCCESS | FAILED | REVERSED`), `idempotency_key` (unique), `provider_reference`, `session_id` (mock NIP-style), `failure_reason`, `receipt_pdf` (file, nullable).
**PayoutTranche**: links a payout to the tranches it covers.

### 4.8 audit

**AuditLog** (append only)
`actor` (nullable for system), `actor_role`, `action` (string constant), `object_type`, `object_id`, `before` (JSON), `after` (JSON), `ip`, `user_agent`, `created_at`. Write a row for: login, KYB decisions, application decisions, deposits, schedule creation, every tranche transition, clawbacks, early release, payouts, and admin overrides.

---

## 5. Stellar design (read carefully)

### 5.1 Accounts

| Account | Purpose | Secret kept in |
|---|---|---|
| `ISSUER` | Issues the test `USDT` asset ("mints" when a simulated Naira deposit confirms) | `.env` only |
| `FEE_SOURCE` | Pays network fees for every transaction through **fee-bump** wrapping | `.env` only |
| `LIQUIDITY` | Receives USDT when it is "sold" back to Naira; funds mock FX | `.env` only |
| `ORG_TREASURY` (one per verified organisation) | Holds the organisation's USDT and funds claimable balances | Encrypted in DB (Fernet via `KeyVault`) |
| `BENEFICIARY` (one per student) | Claims released USDT, then converts it | Encrypted in DB |

Wallets are **custodial** in this build. Say so in the UI footer and README. Wallet connection (for example Freighter) is roadmap.

Every account except `ISSUER` needs a trustline to `USDT` (issuer = `ISSUER` public key). New testnet accounts are created with **Friendbot** (`https://friendbot.stellar.org/?addr=<public_key>`), then `change_trust` is submitted. Friendbot funds roughly 10,000 testnet XLM, which covers the account reserve and the reserves described below. Testnet is reset from time to time and Friendbot can be slow or down: build retries and a "Retry wallet setup" action, and make `bootstrap_stellar` safe to run again.

### 5.2 The lock: one claimable balance per tranche

Each tranche becomes **one claimable balance** created by the organisation's treasury account, holding `usdt_locked` of `USDT`, with **two claimants**:

| Claimant | Predicate | Meaning |
|---|---|---|
| Beneficiary wallet | `NOT(BEFORE_ABSOLUTE_TIME(unlock_ts))` | Can claim only when the ledger time is at or after `unlock_at` |
| Organisation treasury | `OR( BEFORE_ABSOLUTE_TIME(unlock_ts), NOT(BEFORE_ABSOLUTE_TIME(unlock_ts + grace)) )` | Can take it back **only before unlock** (clawback) or **after the grace period** (stale reclaim). In between, only the beneficiary can claim. |

`grace` is `RECLAIM_GRACE_DAYS` (default 90) or `RECLAIM_GRACE_MINUTES` (default 10) when `DEMO_MODE=true`.

This gives the core promise on-chain. Show the predicates in a human sentence in the UI ("Locked until 1 Oct 2027, 09:00 WAT").

Reference snippet (check names against your installed `stellar-sdk`):

```python
from stellar_sdk import Claimant, ClaimPredicate

def build_claimants(beneficiary_pk: str, org_pk: str, unlock_ts: int, grace_s: int):
    student_ok = ClaimPredicate.predicate_not(
        ClaimPredicate.predicate_before_absolute_time(unlock_ts)
    )
    org_ok = ClaimPredicate.predicate_or(
        ClaimPredicate.predicate_before_absolute_time(unlock_ts),
        ClaimPredicate.predicate_not(
            ClaimPredicate.predicate_before_absolute_time(unlock_ts + grace_s)
        ),
    )
    return [Claimant(beneficiary_pk, student_ok), Claimant(org_pk, org_ok)]
```

### 5.3 Reserves, fees and limits you must respect

- **Claimable balance reserve:** the creating account (the treasury) locks 0.5 XLM per claimant per balance. With two claimants, each tranche locks 1 XLM of the treasury's XLM until the balance is claimed or reclaimed. The org review screen must check the treasury has enough XLM, and the bootstrap tops it up from Friendbot when low.
- **Operation limit:** at most 100 operations per transaction. Batch tranche creation in groups of **at most 50 operations** per transaction. Atomicity is per batch, so track each batch as its own `StellarTx` and make the schedule resumable (`PARTIAL` status, retry only unlocked `PENDING_LOCK` tranches).
- **Fee bumps:** every transaction is built with the owning account as source and signed by that account, then wrapped in a fee-bump transaction paid and signed by `FEE_SOURCE`. Users never need XLM for fees. Set the fee-bump base fee to at least 2x the inner base fee.

```python
from stellar_sdk import TransactionBuilder, Network

inner = (TransactionBuilder(source_account=acct, network_passphrase=Network.TESTNET_NETWORK_PASSPHRASE, base_fee=100)
         .append_create_claimable_balance_op(asset=USDT, amount="125.0000000", claimants=claimants)
         .add_hash_memo(batch_hash_bytes)   # sha256 of the batch idempotency string
         .set_timeout(180)
         .build())
inner.sign(owner_keypair)
fb = TransactionBuilder.build_fee_bump_transaction(
    fee_source=fee_keypair.public_key, base_fee=200,
    inner_transaction_envelope=inner, network_passphrase=Network.TESTNET_NETWORK_PASSPHRASE)
fb.sign(fee_keypair)
```

- **Amount format:** Stellar amounts are strings with up to 7 decimals. Use one helper `to_stellar_amount(Decimal) -> str` and never format amounts anywhere else.
- **Time:** predicates use Unix seconds in UTC. Example: 1 Oct 2027, 09:00 WAT is `1822377600`. Add a unit test for the WAT to UTC conversion.
- **Never create a predicate with a timestamp in the past.** For immediate release use `now + 20 seconds`.
- **Ledger timing:** the app enables a claim and the keeper processes a tranche only at `unlock_at + 10 seconds`. Treat the clawback window as closed `30 seconds` before `unlock_at`.

### 5.4 Finding the balance ID after a lock transaction

After a successful lock batch, call Horizon effects for that transaction and read the `claimable_balance_created` effects in order (sort by `paging_token`). Match them to the batch's tranches in the same order, then **verify each one** with `GET /claimable_balances/{id}`: asset, amount, both claimants and both predicates must match what you built. Save `balance_id`. If verification fails, mark the tranche `needs_attention` and stop the batch from proceeding. Write a test for this using recorded Horizon JSON.

### 5.5 Submitting safely (no double spends)

1. Build and sign the transaction. Compute its hash. Save a `StellarTx` row as `PREPARED` with hash and XDR **before** submitting.
2. Submit. On success, mark `SUCCESS`.
3. On timeout or connection error, **do not rebuild immediately.** Query `GET /transactions/{hash}`. If it exists and succeeded, continue as success. If it is not found and the transaction's time bounds have expired, mark `EXPIRED` and rebuild. If not found and not yet expired, resubmit the same XDR.
4. On `tx_bad_seq`, reload the account and rebuild.
5. Per-account serialisation: take a Postgres advisory lock (`pg_advisory_xact_lock`) keyed on the wallet when building and submitting, so two requests never use the same sequence number.

### 5.6 Gateway interface

`apps/stellar_gateway/base.py` defines an abstract `StellarGateway` with these methods. Provide `HorizonGateway` (real) and `FakeGateway` (in-memory, deterministic, used by most tests).

```
create_funded_wallet() -> (public_key, secret)            # keypair + Friendbot
ensure_trustline(wallet) -> StellarTx
mint_usdt(to_wallet, amount) -> StellarTx                 # issuer payment, simulates conversion in
lock_tranches(treasury_wallet, tranches, grace_s) -> (StellarTx, {tranche_id: balance_id})
claim_and_convert(beneficiary_wallet, tranche, usdt_to_platform, usdt_excess_to_org) -> StellarTx
clawback(treasury_wallet, tranches) -> StellarTx
early_release_demo(treasury_wallet, tranche, new_unlock_ts, grace_s) -> (StellarTx, new_balance_id)
reclaim_stale(treasury_wallet, tranche) -> StellarTx
get_balances(public_key) -> dict
verify_balance(balance_id, expected) -> bool
explorer_tx_url(hash) -> str       # https://stellar.expert/explorer/testnet/tx/<hash> (setting-driven)
```

`FakeGateway` must enforce the same time rules (reject a claim before `unlock_at`) so unit tests prove the logic without the network.

---

## 6. Money flow, step by step

### 6.1 Organisation deposit (Naira in, USDT in the vault)

1. Org admin opens **Fund Vault**. The page shows a **simulated virtual account number** (10 digits) and a bank name, plus a visible "Simulated" badge.
2. **[Demo] "Simulate transfer"** button posts a signed internal webhook (`HMAC-SHA256` with `WEBHOOK_SECRET`) to `/webhooks/deposits/mock/`. This keeps the code path identical to a real provider webhook.
3. The handler verifies the signature, checks the `reference` is new (idempotent), creates a `Deposit` (`CONFIRMED`), gets an `FxQuote`, and computes `usdt = (amount_ngn / rate)` rounded down to 7 decimals.
4. `StellarGateway.mint_usdt` pays that USDT from `ISSUER` to the org treasury (the testnet stand-in for buying stablecoin). Post ledger entries, mark `Deposit` as `CONVERTED`, store the `Conversion` and the tx hash.
5. Dashboard shows: Naira deposited, rate used, USDT in vault, link to the transaction.

### 6.2 Creating a schedule

A 4-step wizard (each step saved server-side as `DRAFT`):

1. **Who:** select beneficiaries (individual picker, cohort, or all approved). Only `APPROVED` profiles with a `TRUSTLINE_READY` wallet are selectable.
2. **How much and when:**
   - Mode: **One-time lump sum** or **Recurring**.
   - Denomination: **Naira equivalent** (target ₦ per tranche) or **Fixed USDT**.
   - One-time: pick date and time in WAT.
   - Recurring: weekly, monthly (same day of month, clamped to month end), quarterly (every 3 months), number of cycles (1 to 24), start date and time. `DEMO_MINUTE` (every 1 minute) appears only when `DEMO_MODE=true`.
   - Optional note (80 chars).
3. **Review:** table of every tranche per beneficiary (date in WAT, Naira target, USDT to lock), plus totals, the FX rate and buffer used, treasury USDT available versus required, XLM reserve required versus available, and "Network fees: sponsored by Dripay". Block confirmation with a clear message if funds are short.
4. **Confirm:** one button. It disables on click and uses the schedule's UUID so a double click cannot create two schedules.

**Locking maths**

- `FIXED_USDT`: `usdt_locked = amount`.
- `NGN_EQUIVALENT`: `usdt_locked = ceil_to_7dp( ngn_target / rate_now * (1 + FX_BUFFER_PCT/100) )`. Default `FX_BUFFER_PCT = 2.5`. The buffer protects the student from Naira moving before release. Unused buffer is returned to the sponsor at release.

After confirmation the schedule becomes `LOCKING`, tranches are `PENDING_LOCK`, and the keeper locks them in batches (section 5.3). When all are locked: schedule `ACTIVE`. If some batches fail after retries: `PARTIAL`, with a "Retry failed locks" button.

### 6.3 Release at unlock time (automatic)

The keeper loop (every 10 seconds) finds tranches with `status=LOCKED` and `unlock_at + 10s <= now` using `select_for_update(skip_locked=True)`, and for each:

1. Set `UNLOCKED_CONVERTING`.
2. Get or reuse an `FxQuote` (reuse the tranche's stored quote while `valid_until` has not passed, so retries inside the 15-minute window keep the same rate).
3. Compute:
   - `NGN_EQUIVALENT`: `usdt_needed = ceil_to_7dp(ngn_target / rate)`. If `usdt_needed <= usdt_locked`: platform takes `usdt_needed`, the rest (`excess`) returns to the org treasury, student is credited `ngn_target`. If the rate moved more than the buffer (`usdt_needed > usdt_locked`): platform takes all `usdt_locked`, student is credited `floor(usdt_locked * rate, 2dp)`, and the tranche is flagged `needs_attention` with a visible "Shortfall" note for the org admin.
   - `FIXED_USDT`: platform takes the full amount; student is credited `floor(usdt * rate, 2dp)`.
4. Submit **one atomic transaction** sourced from the beneficiary wallet: `claim_claimable_balance` then `payment` to `LIQUIDITY` (`usdt_to_platform`) and, if `excess > 0`, `payment` to the org treasury. Fee-bumped by `FEE_SOURCE`.
5. On success, post ledger entries (student NGN credit, platform clearing, USDT release), save `release_tx`, set `READY_TO_CLAIM`, notify the student (email plus in-app, SMS via the mock adapter).
6. On failure, increment `attempts`, set `next_attempt_at` with exponential backoff (10s, 30s, 2m, 10m), and after 6 attempts set `needs_attention=True`. Never leave a tranche stuck without a visible reason.

### 6.4 Claim to bank

1. Student opens **Claim to Bank** on a `READY_TO_CLAIM` dashboard card.
2. Picks a saved bank account or adds one: bank, 10-digit account number, then **name enquiry** through `PayoutProvider`. The returned name must fuzzy-match the student's legal name (case-insensitive, token-sorted, tolerate a missing middle name). A mismatch blocks the payout with a plain message.
3. The page shows: gross USDT released, FX rate, NGN amount, fee (₦0 for the student in this build), net NGN.
4. Confirm creates a `Payout` with a unique idempotency key, debits the student's NGN ledger (`PAYOUT_HOLD`) inside a locked transaction, and calls the provider. Mock provider returns `PROCESSING` then `SUCCESS` after 3 seconds (the keeper finalises it).
5. On `SUCCESS`: ledger `PAYOUT_SETTLED`, linked tranches become `CLAIMED_TO_BANK`, generate the **PDF receipt** (reference, session ID, date in WAT, bank, masked account, NGN, FX rate, USDT amount, Stellar transaction hash and explorer URL).
6. On `FAILED`: ledger `PAYOUT_REVERSED`, tranches return to `READY_TO_CLAIM`, student sees the reason.

### 6.5 Clawback (sponsor emergency action)

Org admin can revoke **future** tranches of one student or a whole schedule while `now < unlock_at - 30s`.

- Requires a typed reason (stored in `AuditLog`) and a confirmation modal that lists the amounts.
- One atomic transaction sourced from the treasury with a `claim_claimable_balance` for each selected balance (the org claimant's predicate is true before unlock). Funds return to the treasury.
- Tranche becomes `CLAWED_BACK`; ledger `CLAWBACK`; student is notified.
- If a tranche is too close to unlock, refuse with a clear message. Never allow clawback of `UNLOCKED_CONVERTING` or later states.

### 6.6 Stale reclaim

When `now >= unlock_at + grace` and a tranche is still `LOCKED` or `UNLOCKED_CONVERTING` with `needs_attention` (the beneficiary wallet could not claim), the org admin sees **Reclaim**. Implement through `reclaim_stale`. Low priority but must exist in the service layer with a test.

### 6.7 Demo time travel ("Release Now")

Stellar enforces unlock times, so nobody can fast-forward the network. For the live demo only (`DEMO_MODE=true`, checked in the **service layer**, not just the template):

- Org admin or platform admin presses **Release Now** on a `LOCKED` tranche.
- `early_release_demo` runs **one atomic transaction** from the treasury: claim the existing balance back (clawback right) and create a new claimable balance for the same amount with `unlock_at = now + 20s`.
- Save the new `balance_id`, update `unlock_at`, keep the old IDs in a `TrancheChainEvent` history table, write `AuditLog(action="EARLY_RELEASE_DEMO")`.
- The UI shows a banner on the tranche: "Demo shortcut used. In production, unlock times are enforced by Stellar and cannot be moved."
- With `DEMO_MODE=false`, the endpoint returns 404.

---

## 7. Screens and behaviour

### 7.1 Public

| Route | Content |
|---|---|
| `/` | Landing page: headline "Fund once. Release on time. Prove it on-chain.", three steps (Lock, Release, Claim), role buttons, honest footer: "Testnet. Simulated Naira rails." |
| `/login/`, `/logout/` | Email and password |
| `/signup/org/` | Organisation sign-up (admin account + organisation type) |
| `/apply/<org-slug>/` | **Student portal for that organisation**: organisation name, verified badge, welcome text, sign-up and application form built from `PortalConfig.required_fields` |
| `/verify/<tranche-id>/` | Optional public proof page: amount locked, unlock time, status, Stellar links. No personal data. |

### 7.2 Organisation admin (`/org/...`)

| Route | Content |
|---|---|
| `/org/` | Home: KYB status, vault balance (USDT and approx NGN), next release, schedules, attention items |
| `/org/kyb/` | KYB form and status. Locked features until `VERIFIED`. |
| `/org/vault/` | Fund Vault (section 6.1), deposit history, conversion receipts |
| `/org/portal/` | Student link with copy button and QR code, required-field toggles, accept-applications switch |
| `/org/applications/` | Approval queue: filters by status, detail drawer showing profile and the **award letter preview**, buttons Approve, Reject (reason required), Request re-upload (note required) |
| `/org/beneficiaries/` | Approved students, cohort tags, wallet status |
| `/org/schedules/`, `/org/schedules/new/` | List and the 4-step wizard (6.2) |
| `/org/schedules/<id>/` | Tranche table, progress, per-tranche Verify on Stellar link, Clawback and Release Now (demo) actions |
| `/org/ledger/` | Real-time ledger: every deposit, conversion, lock, release, clawback and payout with timestamp, amount, status and explorer link. Filters and **CSV export**. |

### 7.3 Beneficiary (`/me/...`)

| Route | Content |
|---|---|
| `/me/` | Dashboard: total allocated, locked, ready to claim, paid out. Verified sponsor badge. Tranche timeline with live countdowns (HTMX refresh every 10 seconds). |
| `/me/tranches/<id>/` | Detail: sponsor, amount, unlock time (WAT), status, "Verify on Stellar" links |
| `/me/claim/` | Claim to Bank (6.4) |
| `/me/bank/` | Manage bank accounts |
| `/me/payouts/` | History and receipts |
| `/me/notifications/` | In-app notifications |

### 7.4 Platform admin (`/platform/...`)

`/platform/kyb/` (queue, approve or reject with note), `/platform/orgs/`, `/platform/demo/` (demo tools: reset, FX rate override, **KYB override toggle**, Release Now, simulate deposit, force keeper run), `/platform/health/` (Horizon reachable, Friendbot reachable, keeper heartbeat, last 20 `StellarTx`).

### 7.5 Dev-only

`/dev/outbox/` shows every email and SMS the mock notifier "sent", so the demo can show notifications without real providers. Disabled when `DEBUG=false` unless `DEMO_MODE=true`.

### 7.6 Approval flow detail

- **Apply:** user signs up under an organisation link, fills the required fields, uploads the award letter (and ID if required). Profile status `APPLIED`. A wallet is created in the background (Friendbot, then trustline) and shown as `WALLET_PENDING` until ready; failures retry automatically.
- **Decision:** approving sets `APPROVED` and emails the student. Rejecting needs a reason. Request re-upload sets `NEEDS_REUPLOAD` and unlocks the upload form for the student.
- **Only `APPROVED` students can be added to schedules.**

---

## 8. Integrations (adapters) and mocks

All live in `apps/integrations/`. Each has an abstract base class, a `Mock...` implementation (default) and a settings switch (`PAYOUT_PROVIDER=mock`, etc.). Business code imports only `get_<thing>_provider()`.

| Interface | Methods | Mock behaviour |
|---|---|---|
| `FxRateProvider` | `get_quote() -> FxQuote` | Base rate from `MOCK_FX_BASE_NGN_PER_USDT` (default 1600). Applies a small bounded wobble (up to 0.5%) per 60-second bucket, or returns a fixed value when the platform admin sets an override. Always returns `valid_until = now + 15 min`. |
| `DepositProvider` | `create_virtual_account(org)`, `parse_webhook(request)` | Fake 10-digit number and bank name. Webhook is HMAC-signed and handled like a real one. |
| `PayoutProvider` | `name_enquiry(bank_code, account_number)`, `payout(...)`, `get_status(ref)` | Name enquiry returns the student's legal name for any 10-digit number, except numbers ending `9999` (name mismatch) and `0000` (invalid). Payout returns `PROCESSING`, then `SUCCESS` after 3 seconds; account numbers ending `8888` fail for the failure demo. Bank list is a small static list with **mock** codes (replace with the provider's list later). |
| `KybProvider` | `check(org_kyb) -> result` | If `KYB_AUTO_APPROVE=true`, approve instantly. Otherwise run light checks (registration number format, non-empty document) and wait for the platform admin. |
| `KycProvider` | `verify_national_id(number, name) -> bool` | Accepts any 11-digit number. Store only last 4 digits and a salted hash. |
| `Notifier` | `send_email`, `send_sms` | Writes to `NotificationLog` and Django's console email backend; shown at `/dev/outbox/`. |

Every mock shows a small "Simulated" chip wherever its output appears in the UI.

---

## 9. Design system

Dark, calm and trustworthy, with a water-blue accent. Pair every status colour with a label and an icon.

| Role | Hex |
|---|---|
| Background | `#0B1220` |
| Card | `#121B2E` |
| Raised surface and inputs | `#1B2740` |
| Border | `#2A3A58` |
| Text | `#E8EEF8` |
| Muted text | `#93A4C0` |
| Primary accent | `#2EC4F1` (hover `#6FDDF9`, text on it `#0B1220`) |
| Success, ready | `#22C55E` |
| Locked, waiting | `#F5A524` |
| Converting | `#2EC4F1` with a soft pulse |
| Paid out | `#8B7BFF` |
| Error, clawback | `#F0566A` |

Fonts: **Space Grotesk** (headings), **Inter** (body), **JetBrains Mono** (hashes, addresses, amounts). Define colours as CSS variables in `base.html`.

Status pills: `PENDING_LOCK` (muted), `LOCKED` (amber, lock icon), `UNLOCKED_CONVERTING` (blue, spinner), `READY_TO_CLAIM` (green), `CLAIMED_TO_BANK` (violet), `CLAWED_BACK` (coral), `FAILED` (coral).

Rules: 16px base text, 16px card radius, 24px gaps, max content width 1100px, mobile-first (students use phones). Countdown format `12d 04:15:09`. Empty states: one sentence and one button. Toasts for success and errors. Every transaction hash is a mono-font link that opens the explorer in a new tab, with a copy button. A persistent top banner: **"Testnet. No real money. Naira rails simulated."**

---

## 10. Settings and environment

`.env.example` must contain all of these with safe defaults:

```
DJANGO_SECRET_KEY=
DEBUG=true
ALLOWED_HOSTS=localhost,127.0.0.1
DATABASE_URL=postgres://...
DEMO_MODE=true
KYB_AUTO_APPROVE=true
TIME_ZONE=Africa/Lagos

STELLAR_NETWORK=testnet
HORIZON_URL=https://horizon-testnet.stellar.org
FRIENDBOT_URL=https://friendbot.stellar.org
EXPLORER_TX_URL=https://stellar.expert/explorer/testnet/tx/{hash}
ASSET_CODE=USDT
ISSUER_PUBLIC=
ISSUER_SECRET=
FEE_SOURCE_PUBLIC=
FEE_SOURCE_SECRET=
LIQUIDITY_PUBLIC=
LIQUIDITY_SECRET=

KEYVAULT_FERNET_KEY=
WEBHOOK_SECRET=
FX_BUFFER_PCT=2.5
MOCK_FX_BASE_NGN_PER_USDT=1600
RECLAIM_GRACE_DAYS=90
RECLAIM_GRACE_MINUTES=10
CLAIM_BUFFER_SECONDS=10
CLAWBACK_CUTOFF_SECONDS=30
KEEPER_INTERVAL_SECONDS=10

FX_PROVIDER=mock
DEPOSIT_PROVIDER=mock
PAYOUT_PROVIDER=mock
KYB_PROVIDER=mock
KYC_PROVIDER=mock
```

`scripts/bootstrap_stellar.py` (also exposed as `python manage.py bootstrap_stellar`): generate and fund the issuer, fee source and liquidity accounts, add trustlines, mint starting USDT to the liquidity account, and **print** the env lines to paste (never write secrets to disk automatically). Safe to re-run.

`python manage.py seed_demo`: platform admin, one verified organisation ("Demo Scholars Foundation"), a funded vault, five approved students with ready wallets, and one pending application so the approval queue is not empty. Print the demo logins.

`python manage.py run_keeper`: loop with `KEEPER_INTERVAL_SECONDS`, handle SIGTERM, write a heartbeat row each pass (shown on `/platform/health/`), run these jobs in order: wallet setup retries, lock batches, due tranche releases, payout finalisation, mock deposit settlement.

---

## 11. API and URL notes

This is a server-rendered app. Only these JSON or fragment endpoints exist: HTMX fragments (`/me/fragments/tranches/`, `/org/fragments/ledger/`), the mock deposit webhook, and `/healthz`. Use Django forms for all input, `LoginRequiredMixin` plus a `RoleRequiredMixin`, and always scope querysets by the logged-in user's organisation or profile. Return **404, not 403**, when a user requests another user's object.

---

## 12. Security requirements

- **Secrets:** read from environment only. The three platform secrets never touch the database. User wallet secrets are encrypted with Fernet through `KeyVault`; implement `LocalFernetVault` and keep the interface ready for a cloud KMS.
- **Log redaction:** add a logging filter that replaces anything matching the Stellar secret pattern `S[A-Z2-7]{55}`, plus passwords and tokens, with `[REDACTED]`. Add a test.
- **Auth:** Django password validators, session cookie `HttpOnly` and `SameSite=Lax`, `Secure` in production, CSRF on every form, rate limits on login, sign-up, name enquiry and payout.
- **Uploads:** allow only PDF, PNG and JPG up to 5 MB; check extension, MIME type and magic bytes; store a SHA-256; serve only through an authenticated view that checks ownership. Never serve uploads from a public static path.
- **PII:** never store a full national ID or BVN. Mask account numbers everywhere except the payout form (`******1234`).
- **Authorisation tests:** for every role pair, a test that proves one user cannot read or change another user's objects.
- **Concurrency:** all state changes in `transaction.atomic()` with `select_for_update()`.
- **Confidentiality of this project:** treat the product specification as confidential. Do not paste it, the keys, or user data into external services, public repositories, logs or issue trackers. Do not add analytics or third-party scripts beyond Tailwind, HTMX, Alpine and Google Fonts.
- **Production-readiness notes in the README:** custodial keys are a testnet shortcut; mainnet needs KMS or HSM, wallet connection, a licensed payment partner for Naira rails, and a security review.

---

## 13. Testing requirements

**Unit tests (use `FakeGateway`):**
- Money helpers: rounding down, 7-decimal formatting, no floats.
- WAT to UTC conversion; `1822377600` equals 1 Oct 2027 09:00 WAT.
- Schedule planner: weekly, monthly (including 31st clamped to month end), quarterly, tranche count, unlock times.
- Claimant predicate builder produces the exact structure in 5.2.
- Tranche state machine: every allowed transition works, every other one raises.
- Idempotency: creating the same schedule twice, releasing the same tranche twice, and retrying a payout all produce one effect.
- FX maths: surplus returned, shortfall flagged, fixed USDT.
- Fake gateway rejects a claim before `unlock_at` and a clawback after it.
- Permissions: cross-role and cross-organisation access returns 404.
- Log redaction.

**Integration tests:** deposit webhook (valid and invalid signature, duplicate reference), schedule lock in batches of 50 with a mid-batch failure and resume, keeper release run, payout success and failure paths, clawback window.

**Testnet end-to-end** (`@pytest.mark.testnet`, skipped by default, runnable with `pytest -m testnet`): bootstrap, create org and 2 students, deposit, schedule 2 tranches 90 seconds apart with `DEMO_MINUTE`, confirm an early claim is rejected by the network, confirm release after unlock, confirm USDT arrived at the liquidity account.

`scripts/e2e_testnet.py` runs the same flow from the command line and prints explorer links. **This script is the fallback demo if the web app fails on stage.**

---

## 14. Milestones (do them in order)

Each milestone ends with: tests green, `ruff` clean, a git commit, and a short note in the README of how to run it.

| # | Milestone | Acceptance |
|---|---|---|
| M0 | Scaffold: project, settings split, custom User, base template with the design system, Docker or local Postgres, `.env.example`, CI-style `make check` | App boots; `/` renders the landing page |
| M1 | Stellar gateway + bootstrap: `HorizonGateway`, `FakeGateway`, `bootstrap_stellar`, `StellarTx` recording, safe submit (5.5) | Script creates and funds issuer, fee source, liquidity; a test wallet gets Friendbot funds and a USDT trustline through a fee-bumped tx |
| M2 | Accounts, organisations, KYB with override toggle, org portal config, student sign-up link | Org signs up, is verified (auto or by platform admin), copies its link; student signs up under it |
| M3 | Wallets: provisioning in background, retry, status chips | A new student wallet reaches `TRUSTLINE_READY` without manual steps |
| M4 | Approval queue: apply, upload award letter, approve, reject, re-upload | All three decisions work with notifications in `/dev/outbox/` |
| M5 | Treasury: virtual account, simulated transfer webhook, FX quote, USDT mint, ledger | Deposit of ₦1,000,000 shows the right USDT in the vault and an explorer link |
| M6 | Schedule wizard + lock batches + balance ID verification | A 1-student, 2-tranche schedule locks on testnet; balances verify; tranche table shows LOCKED with links |
| M7 | Keeper release: claim and convert, ledger credit, notifications, student dashboard with countdowns | Tranche reaches `READY_TO_CLAIM` automatically after unlock; early claim attempt is rejected by the network |
| M8 | Claim to bank: name enquiry, payout, mock settlement, PDF receipt | Student cashes out; tranche becomes `CLAIMED_TO_BANK`; receipt shows the tx hash |
| M9 | Clawback, stale reclaim, Release Now (demo), shortfall flag, org ledger page with CSV | Clawback returns funds on-chain; Release Now makes the demo run in under a minute |
| M10 | Platform admin tools, health page, seed data, error pages, mobile pass, security tests | `seed_demo` produces a ready demo; all permission tests pass |
| M11 | Deploy (web, worker, Postgres), production settings, README, demo runbook, backup e2e script | Live URL works end to end on a phone |

**Cut order if time runs short:** public verify page, CSV export, QR code, stale reclaim UI, cohorts, then recurring monthly and quarterly (keep one-time and `DEMO_MINUTE`). **Never cut:** M1 to M8, the fake-gateway tests, log redaction, authorisation tests.

---

## 15. The 3-minute demo this build must support

1. **Org admin (KYB already verified):** show the vault after a **simulated** ₦ transfer, rate, USDT balance, explorer link.
2. **Student link:** open the organisation's `/apply/<slug>/` on a phone, sign up, upload the award letter. Switch to the org queue and **approve**.
3. **Schedule:** create a one-time ₦500,000 disbursement for the student in 2 minutes (`DEMO_MINUTE`) or a 4-tranche plan. Show the review screen and the confirm.
4. **Student dashboard:** show **Locked**, the countdown and the explorer link that proves the balance exists on Stellar.
5. **Release:** use **Release Now** (if the timer is too long) or wait for the countdown. The tranche moves to Converting, then **Ready to Claim** with the notification in the outbox.
6. **Claim to bank:** name enquiry succeeds, student confirms, the receipt appears with the Stellar hash.
7. **Close:** "Sponsor could not divert it. Student could not claim early. Anyone can verify it."

Rehearse this path twice. Keep a recorded video and `scripts/e2e_testnet.py` as backups.

---

## 16. [ASK] list: confirm with the human before building these parts

1. **Roles for the demo:** should the platform admin and organisation admin be two different logins on stage? (Assumed yes.)
2. **Single organisation admin:** assumed one admin per organisation in this build; teams and roles are roadmap.
3. **Deployment host:** Render, Railway or other? (Assumed Render.)
4. **File storage:** Render Free has no persistent disk. Use the temporary local media directory for the demo; uploaded files may be lost on restart or redeploy. No AWS/S3 credentials are needed.
5. **Hackathon rules:** deployed link, repository, video or slides required? Any rule about reusing existing code?
6. **Branding:** logo and exact colour tweaks; a placeholder droplet logo is used until provided.

Write the answers you receive, or the assumptions you make, into `docs/ASSUMPTIONS.md`.

---

## 17. Final checklist before you say "done"

- [ ] `make check` (ruff, black, pytest) passes; testnet e2e passes at least once
- [ ] `bootstrap_stellar`, `seed_demo`, `run_keeper` documented and working from a clean clone
- [ ] No secret appears in git history, logs, templates or the database (wallet secrets are ciphertext)
- [ ] Every simulated feature shows a "Simulated" chip; the testnet banner is on every page
- [ ] A user cannot open another user's tranche, schedule, payout, upload or receipt
- [ ] Double submits (schedule, release, payout) have exactly one effect
- [ ] Phone layout verified for the student dashboard and claim flow
- [ ] README includes: architecture diagram (text is fine), how to run, how to demo, known limitations, roadmap (Soroban escrow, wallet connection, real Naira rails, KMS)