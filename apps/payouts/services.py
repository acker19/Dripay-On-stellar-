from datetime import timedelta
from decimal import Decimal
from difflib import SequenceMatcher
from io import BytesIO

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from apps.audit.services import write_audit, write_system_audit
from apps.beneficiaries.models import BankAccount, BeneficiaryProfile
from apps.core.money import round_money
from apps.core.states import transition_tranche
from apps.disbursements.models import Tranche
from apps.integrations.providers import get_notifier, get_payout_provider
from apps.payouts.models import Payout, PayoutTranche
from apps.treasury.models import LedgerEntry


def names_match(expected, actual):
    expected_tokens = sorted(expected.casefold().split())
    actual_tokens = sorted(actual.casefold().split())
    if not expected_tokens or not actual_tokens:
        return False
    if expected_tokens == actual_tokens:
        return True
    if len(expected_tokens) > len(actual_tokens):
        shorter, longer = actual_tokens, expected_tokens
    else:
        shorter, longer = expected_tokens, actual_tokens
    if len(longer) - len(shorter) <= 1 and all(token in longer for token in shorter):
        return True
    return SequenceMatcher(None, " ".join(expected_tokens), " ".join(actual_tokens)).ratio() >= 0.9


@transaction.atomic
def add_bank_account(profile, bank_code, account_number):
    profile = BeneficiaryProfile.objects.select_for_update().get(id=profile.id)
    if not account_number.isdigit() or len(account_number) != 10:
        raise ValueError("Enter a 10-digit bank account number.")
    provider = get_payout_provider()
    account_name = provider.name_enquiry(bank_code, account_number, profile.legal_name)
    if not account_name:
        raise ValueError("Account name could not be verified.")
    if not names_match(profile.legal_name, account_name):
        raise ValueError("The bank account name does not match your legal name.")
    bank_name = dict(
        provider.bank_list()
    )[bank_code]
    account = BankAccount.objects.create(
        profile=profile,
        bank_code=bank_code,
        bank_name=bank_name,
        account_number=account_number,
        account_name=account_name,
        verified_at=timezone.now(),
        is_default=not BankAccount.objects.filter(profile=profile).exists(),
    )
    return account


@transaction.atomic
def create_payout(profile, bank_account, request_key, request):
    existing = Payout.objects.filter(idempotency_key=str(request_key)).first()
    if existing:
        if existing.profile_id != profile.id:
            raise ValueError("Invalid payout request.")
        return existing
    profile = BeneficiaryProfile.objects.select_for_update().get(id=profile.id)
    account = BankAccount.objects.select_for_update().filter(
        id=bank_account.id,
        profile=profile,
        verified_at__isnull=False,
    ).first()
    if not account:
        raise ValueError("Select a verified bank account belonging to your profile.")
    tranches = list(
        Tranche.objects.select_for_update()
        .filter(profile=profile, status="READY_TO_CLAIM")
        .order_by("id")
    )
    if not tranches:
        raise ValueError("There are no released funds ready to claim.")
    active_ids = set(
        PayoutTranche.objects.filter(
            tranche__in=tranches,
            payout__status__in=["PENDING", "PROCESSING"],
        ).values_list("tranche_id", flat=True)
    )
    if active_ids:
        raise ValueError("A payout for these funds is already processing.")
    amount = sum((round_money(tranche.ngn_credited) for tranche in tranches), Decimal(0))
    if amount <= 0:
        raise ValueError("The payout amount must be greater than zero.")
    provider = get_payout_provider()
    verified_name = provider.name_enquiry(account.bank_code, account.account_number, profile.legal_name)
    if not verified_name or not names_match(profile.legal_name, verified_name):
        raise ValueError("The bank account name could not be verified.")
    payout = Payout.objects.create(
        profile=profile,
        bank_account=account,
        amount_ngn=amount,
        status="PENDING",
        idempotency_key=str(request_key),
    )
    PayoutTranche.objects.bulk_create(
        [PayoutTranche(payout=payout, tranche=tranche) for tranche in tranches]
    )
    LedgerEntry.objects.create(
        account_key=f"ben:{profile.id}:ngn",
        currency="NGN",
        amount=-amount,
        kind="PAYOUT_HOLD",
        ref_type="Payout",
        ref_id=str(payout.id),
        memo="Bank payout in progress",
    )
    reference, status = provider.payout(account.bank_code, account.account_number, amount)
    payout.provider_reference = reference
    payout.status = status
    payout.session_id = f"SIM-{reference}"
    if status == "FAILED":
        payout.failure_reason = "The simulated payout provider rejected this account."
        LedgerEntry.objects.create(
            account_key=f"ben:{profile.id}:ngn",
            currency="NGN",
            amount=amount,
            kind="PAYOUT_REVERSED",
            ref_type="Payout",
            ref_id=str(payout.id),
            memo=payout.failure_reason,
        )
    payout.save(
        update_fields=[
            "provider_reference",
            "status",
            "session_id",
            "failure_reason",
            "updated_at",
        ]
    )
    write_audit(
        request,
        "PAYOUT_CREATED",
        payout,
        after={"status": payout.status, "amount_ngn": str(amount)},
    )
    return payout


def _create_receipt(payout):
    linked = PayoutTranche.objects.filter(payout=payout).select_related(
        "tranche",
        "tranche__release_tx",
        "tranche__fx_quote",
    )
    usdt_amount = sum((item.tranche.usdt_to_platform for item in linked), Decimal(0))
    tx_hashes = [item.tranche.release_tx.hash for item in linked if item.tranche.release_tx]
    account_number = payout.bank_account.account_number
    masked_account = f"******{account_number[-4:]}"
    buffer = BytesIO()
    receipt = canvas.Canvas(buffer, pagesize=letter)
    rows = [
        ("Dripay payout receipt", ""),
        ("Reference", payout.provider_reference),
        ("Session ID", payout.session_id),
        ("Date (WAT)", timezone.localtime(payout.updated_at).strftime("%d %b %Y, %H:%M")),
        ("Bank", payout.bank_account.bank_name),
        ("Account", masked_account),
        ("Amount", f"{payout.amount_ngn} NGN"),
        ("FX rate", f"{linked[0].tranche.fx_quote.rate_ngn_per_usdt} NGN/USDT" if linked and linked[0].tranche.fx_quote else "Unavailable"),
        ("USDT converted", f"{usdt_amount} USDT"),
        ("Stellar transaction(s)", ", ".join(tx_hashes) or "Unavailable"),
        ("Explorer", ", ".join(item.tranche.release_tx.explorer_url for item in linked if item.tranche.release_tx) or "Unavailable"),
    ]
    y = 740
    for label, value in rows:
        receipt.drawString(48, y, f"{label}: {value}")
        y -= 28
    receipt.save()
    return buffer.getvalue()


@transaction.atomic
def settle_pending_payouts():
    pending_ids = list(
        Payout.objects.filter(status="PROCESSING", created_at__lte=timezone.now() - timedelta(seconds=3))
        .values_list("id", flat=True)
    )
    for payout_id in pending_ids:
        payout = (
            Payout.objects.select_for_update()
            .select_related("profile", "bank_account")
            .get(id=payout_id)
        )
        if payout.status != "PROCESSING":
            continue
        provider_status = get_payout_provider().get_status(payout.provider_reference)
        linked = list(
            PayoutTranche.objects.select_related("tranche")
            .filter(payout=payout)
        )
        if provider_status == "SUCCESS":
            payout.status = "SUCCESS"
            payout.save(update_fields=["status", "updated_at"])
            for item in linked:
                tranche = item.tranche
                if tranche.status != "READY_TO_CLAIM":
                    continue
                transition_tranche(tranche, "CLAIMED_TO_BANK")
                tranche.save(update_fields=["status", "updated_at"])
            LedgerEntry.objects.create(
                account_key=f"ben:{payout.profile_id}:ngn",
                currency="NGN",
                amount=Decimal(0),
                kind="PAYOUT_SETTLED",
                ref_type="Payout",
                ref_id=str(payout.id),
                memo="Bank payout settled",
            )
            payout.receipt_pdf.save(
                f"payout-{payout.id}.pdf",
                ContentFile(_create_receipt(payout)),
                save=True,
            )
            write_system_audit(
                "PAYOUT_SETTLED",
                payout,
                before={"status": "PROCESSING"},
                after={"status": "SUCCESS"},
            )
            get_notifier().send_email(
                payout.profile.user,
                "Your Dripay payout is complete",
                f"{payout.amount_ngn} NGN was paid to your bank account.",
            )
        elif provider_status == "FAILED":
            payout.status = "FAILED"
            payout.failure_reason = "The payout provider reported a failure."
            payout.save(update_fields=["status", "failure_reason", "updated_at"])
            LedgerEntry.objects.create(
                account_key=f"ben:{payout.profile_id}:ngn",
                currency="NGN",
                amount=payout.amount_ngn,
                kind="PAYOUT_REVERSED",
                ref_type="Payout",
                ref_id=str(payout.id),
                memo=payout.failure_reason,
            )
            write_system_audit(
                "PAYOUT_FAILED",
                payout,
                before={"status": "PROCESSING"},
                after={"status": "FAILED", "reason": payout.failure_reason},
            )
            get_notifier().send_email(
                payout.profile.user,
                "Your Dripay payout could not be completed",
                "The payout was reversed. Your released funds are available to claim again.",
            )
        else:
            raise ValueError(f"Unsupported payout provider status: {provider_status}")
