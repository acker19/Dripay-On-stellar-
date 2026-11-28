import os
import sys
import time
import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django

django.setup()


def run_testnet_flow():
    from django.conf import settings
    from django.core.exceptions import ImproperlyConfigured
    from django.utils import timezone

    from apps.accounts.models import User
    from apps.beneficiaries.models import BeneficiaryProfile
    from apps.disbursements.models import Schedule, ScheduleBeneficiary, Tranche
    from apps.disbursements.planner import calculate_locked_usdt
    from apps.disbursements.services import lock_pending_tranches, release_due_tranches
    from apps.organizations.models import Organization
    from apps.stellar_gateway.base import StellarGatewayError
    from apps.stellar_gateway.factory import get_gateway
    from apps.treasury.models import Conversion
    from apps.treasury.services import process_mock_deposit
    from apps.wallets.services import provision_organization_wallet, provision_wallet

    required_keys = (
        settings.ISSUER_PUBLIC,
        settings.ISSUER_SECRET,
        settings.FEE_SOURCE_PUBLIC,
        settings.FEE_SOURCE_SECRET,
        settings.LIQUIDITY_PUBLIC,
        settings.LIQUIDITY_SECRET,
    )
    if settings.DEMO_MODE or settings.STELLAR_NETWORK != "testnet" or not all(required_keys):
        raise ImproperlyConfigured(
            "Set DEMO_MODE=false and configure all Stellar testnet keys before running this flow."
        )
    if any(
        provider != "mock"
        for provider in (
            settings.FX_PROVIDER,
            settings.DEPOSIT_PROVIDER,
            settings.PAYOUT_PROVIDER,
            settings.KYB_PROVIDER,
            settings.KYC_PROVIDER,
        )
    ):
        raise ImproperlyConfigured("The testnet E2E flow requires mock off-chain providers.")

    gateway = get_gateway()
    run_id = uuid.uuid4().hex[:12]
    admin = User.objects.create_user(
        email=f"e2e-admin-{run_id}@dripay.invalid",
        full_name="Dripay Testnet E2E",
        role="ORG_ADMIN",
    )
    organization = Organization.objects.create(
        name=f"Dripay Testnet E2E {run_id}",
        slug=f"dripay-e2e-{run_id}",
        type="SCHOLARSHIP_BOARD",
        kyb_status="VERIFIED",
        admin=admin,
    )
    provision_organization_wallet(organization)

    profiles = []
    for index in range(2):
        user = User.objects.create_user(
            email=f"e2e-student-{index + 1}-{run_id}@dripay.invalid",
            full_name=f"Testnet Student {index + 1}",
            role="BENEFICIARY",
        )
        wallet = provision_wallet("BENEFICIARY")
        profiles.append(
            BeneficiaryProfile.objects.create(
                user=user,
                organization=organization,
                legal_name=user.full_name,
                wallet=wallet,
                status="APPROVED",
            )
        )

    deposit = process_mock_deposit(
        {
            "organization_id": str(organization.id),
            "reference": f"e2e-deposit-{run_id}",
            "amount_ngn": "1200000.00",
        }
    )
    quote = Conversion.objects.select_related("quote").get(deposit=deposit).quote

    now = timezone.now()
    unlock_times = (now + timedelta(seconds=90), now + timedelta(seconds=180))
    schedule = Schedule.objects.create(
        organization=organization,
        mode="RECURRING",
        denomination="NGN_EQUIVALENT",
        amount_per_tranche=Decimal("100000.00"),
        frequency="DEMO_MINUTE",
        start_at=unlock_times[0],
        cycles=2,
        status="LOCKING",
        created_by=admin,
    )
    ScheduleBeneficiary.objects.bulk_create(
        [ScheduleBeneficiary(schedule=schedule, profile=profile) for profile in profiles]
    )
    for profile in profiles:
        for index, unlock_at in enumerate(unlock_times):
            locked_usdt, ngn_target = calculate_locked_usdt(
                schedule.denomination,
                schedule.amount_per_tranche,
                quote.rate_ngn_per_usdt,
                Decimal(str(settings.FX_BUFFER_PCT)),
            )
            Tranche.objects.create(
                schedule=schedule,
                profile=profile,
                index=index,
                unlock_at=unlock_at,
                ngn_target=ngn_target,
                usdt_locked=locked_usdt,
                idempotency_key=f"{organization.id}:{schedule.id}:{profile.id}:{index}",
                fx_quote=quote,
            )
    locked, reason = lock_pending_tranches(schedule)
    if not locked:
        raise RuntimeError(f"Could not lock the E2E schedule: {reason}")

    first_tranche = Tranche.objects.get(schedule=schedule, index=0, profile=profiles[0])
    try:
        gateway.claim_and_convert(
            first_tranche.profile.wallet,
            first_tranche,
            first_tranche.usdt_locked,
            Decimal(0),
            idempotency_key=f"e2e-early-claim-{run_id}",
        )
    except StellarGatewayError:
        pass
    else:
        raise AssertionError("Stellar unexpectedly accepted a claim before the unlock time.")

    liquidity_before = gateway.get_balances(settings.LIQUIDITY_PUBLIC)["USDT"]
    results = []
    for unlock_at in unlock_times:
        delay = (unlock_at + timedelta(seconds=settings.CLAIM_BUFFER_SECONDS + 2) - timezone.now()).total_seconds()
        if delay > 0:
            time.sleep(delay)
        release_due_tranches()
        tranche_ids = list(Tranche.objects.filter(schedule=schedule, unlock_at=unlock_at).values_list("id", flat=True))
        released = list(
            Tranche.objects.filter(id__in=tranche_ids, status="READY_TO_CLAIM").select_related("release_tx")
        )
        if len(released) != len(profiles):
            raise RuntimeError(f"Expected {len(profiles)} released tranches at {unlock_at.isoformat()}.")
        results.extend(released)

    liquidity_after = gateway.get_balances(settings.LIQUIDITY_PUBLIC)["USDT"]
    amount_released = sum((tranche.usdt_to_platform for tranche in results), Decimal(0))
    if liquidity_after - liquidity_before < amount_released:
        raise RuntimeError("The liquidity account did not receive all released USDT.")

    return [
        {
            "tranche_id": str(tranche.id),
            "lock": gateway.explorer_tx_url(tranche.lock_tx.hash),
            "release": gateway.explorer_tx_url(tranche.release_tx.hash),
        }
        for tranche in results
    ]


if __name__ == "__main__":
    for result in run_testnet_flow():
        print(f"Tranche {result['tranche_id']}: lock {result['lock']} | release {result['release']}")
