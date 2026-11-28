import logging
from decimal import ROUND_DOWN, Decimal, InvalidOperation

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone

from apps.audit.services import write_system_audit
from apps.integrations.providers import get_deposit_provider, get_fx_provider
from apps.organizations.models import Organization
from apps.stellar_gateway.base import StellarGatewayError
from apps.stellar_gateway.factory import get_gateway
from apps.treasury.models import Conversion, Deposit, LedgerEntry

logger = logging.getLogger(__name__)


def process_mock_deposit(payload):
    org_id = payload.get("organization_id")
    organization = get_object_or_404(Organization, id=org_id)
    reference = payload.get("reference")
    if not isinstance(reference, str) or not reference:
        raise ValueError("Deposit reference is required.")
    try:
        amount = Decimal(payload.get("amount_ngn", ""))
    except (InvalidOperation, TypeError) as exc:
        raise ValueError("Enter a valid Naira deposit amount.") from exc
    if not amount.is_finite() or amount <= 0:
        raise ValueError("Deposit amount must be positive.")
    try:
        if amount.quantize(Decimal("0.01")) != amount:
            raise ValueError("Deposit amount must have no more than 2 decimal places.")
    except InvalidOperation as exc:
        raise ValueError("Deposit amount is invalid.") from exc
    with transaction.atomic():
        organization = get_object_or_404(
            Organization.objects.select_for_update(),
            id=org_id,
        )
        if not organization.treasury_wallet or organization.treasury_wallet.status != "TRUSTLINE_READY":
            raise ValueError("The organisation treasury wallet is not ready to receive funds.")
        deposit = Deposit.objects.select_for_update().filter(reference=reference).first()
        if deposit:
            if deposit.organization_id != organization.id or deposit.amount_ngn != amount:
                raise ValueError("Deposit reference was already used with different details.")
            if deposit.status == "CONVERTED":
                return deposit
            conversion = Conversion.objects.filter(deposit=deposit).first()
        else:
            account_number, _bank_name = get_deposit_provider().create_virtual_account(organization)
            deposit = Deposit.objects.create(
                organization=organization,
                amount_ngn=amount,
                reference=reference,
                status="PENDING",
                virtual_account_number=account_number,
                confirmed_at=timezone.now(),
            )
            conversion = None
        if not conversion:
            quote = get_fx_provider().get_quote()
            amount_usdt = (amount / quote.rate_ngn_per_usdt).quantize(
                Decimal("0.0000001"),
                rounding=ROUND_DOWN,
            )
            if amount_usdt <= 0:
                raise ValueError("Deposit is too small to convert to USDT.")
            conversion = Conversion.objects.create(
                kind="NGN_TO_USDT",
                quote=quote,
                amount_in=amount,
                amount_out=amount_usdt,
                deposit=deposit,
            )
    tx = get_gateway().mint_usdt(
        organization.treasury_wallet,
        conversion.amount_out,
        idempotency_key=f"deposit:{deposit.reference}",
    )
    with transaction.atomic():
        deposit = Deposit.objects.select_for_update().get(id=deposit.id)
        if deposit.status != "CONVERTED":
            conversion = Conversion.objects.select_for_update().get(deposit=deposit)
            conversion.stellar_tx = tx
            conversion.save(update_fields=["stellar_tx", "updated_at"])
            LedgerEntry.objects.bulk_create(
                [
                    LedgerEntry(
                        account_key=f"org:{organization.id}:ngn",
                        currency="NGN",
                        amount=amount,
                        kind="DEPOSIT",
                        ref_type="Deposit",
                        ref_id=str(deposit.id),
                        memo="Simulated Naira deposit",
                    ),
                    LedgerEntry(
                        account_key=f"org:{organization.id}:usdt",
                        currency="USDT",
                        amount=conversion.amount_out,
                        kind="CONVERSION",
                        ref_type="Deposit",
                        ref_id=str(deposit.id),
                        tx_hash=tx.hash,
                        memo="Simulated NGN to USDT conversion",
                    ),
                ]
            )
            deposit.status = "CONVERTED"
            deposit.save(update_fields=["status", "updated_at"])
            write_system_audit(
                "DEPOSIT_CONVERTED",
                deposit,
                after={"amount_ngn": str(amount), "amount_usdt": str(conversion.amount_out)},
            )
    return deposit


def handle_deposit_webhook(raw_payload, signature):
    payload = get_deposit_provider().parse_webhook(raw_payload, signature)
    return process_mock_deposit(payload)


def retry_pending_deposits():
    pending = Deposit.objects.filter(status="PENDING", confirmed_at__isnull=False).select_related("organization")
    for deposit in pending.iterator():
        try:
            process_mock_deposit(
                {
                    "organization_id": str(deposit.organization_id),
                    "reference": deposit.reference,
                    "amount_ngn": str(deposit.amount_ngn),
                }
            )
        except StellarGatewayError:
            logger.exception("Could not resume Stellar mint for deposit %s", deposit.reference)
