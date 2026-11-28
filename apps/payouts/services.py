import logging
from datetime import timedelta
from decimal import Decimal
from difflib import SequenceMatcher
from io import BytesIO

from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from apps.audit.services import write_audit, write_system_audit
from apps.beneficiaries.models import BankAccount, BeneficiaryProfile
from apps.core.money import round_money
from apps.core.states import transition_tranche
from apps.disbursements.models import Tranche
from apps.integrations.providers import PayoutProviderError, get_notifier, get_payout_provider
from apps.payouts.models import Payout, PayoutTranche
from apps.treasury.models import LedgerEntry

logger = logging.getLogger(__name__)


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


def add_bank_account(profile, bank_code, account_number):
    if not account_number.isdigit() or len(account_number) != 10:
        raise ValueError("Enter a 10-digit bank account number.")
    provider = get_payout_provider()
    account_name = provider.name_enquiry(bank_code, account_number, profile.legal_name)
    if not account_name:
        raise ValueError("Account name could not be verified.")
    if not names_match(profile.legal_name, account_name):
        raise ValueError("The bank account name does not match your legal name.")
    bank_name = dict(provider.bank_list())[bank_code]
    with transaction.atomic():
        profile = BeneficiaryProfile.objects.select_for_update().get(id=profile.id)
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


def create_payout(profile, bank_account, request_key, request):
    request_key = str(request_key)
    existing = Payout.objects.filter(idempotency_key=request_key).first()
    if existing:
        if existing.profile_id != profile.id:
            raise ValueError("Invalid payout request.")
        if (
            existing.status == "PENDING"
            and existing.submission_attempts < 6
            and (not existing.next_attempt_at or existing.next_attempt_at <= timezone.now())
        ):
            _submit_pending_payout(existing.id)
            existing.refresh_from_db()
        return existing
    account = BankAccount.objects.filter(
        id=bank_account.id,
        profile=profile,
        verified_at__isnull=False,
    ).first()
    if not account:
        raise ValueError("Select a verified bank account belonging to your profile.")
    provider = get_payout_provider()
    verified_name = provider.name_enquiry(account.bank_code, account.account_number, profile.legal_name)
    if not verified_name or not names_match(profile.legal_name, verified_name):
        raise ValueError("The bank account name could not be verified.")

    should_submit = False
    with transaction.atomic():
        profile = BeneficiaryProfile.objects.select_for_update().get(id=profile.id)
        existing = Payout.objects.select_for_update().filter(idempotency_key=request_key).first()
        if existing:
            if existing.profile_id != profile.id:
                raise ValueError("Invalid payout request.")
            payout_id = existing.id
            should_submit = (
                existing.status == "PENDING"
                and existing.submission_attempts < 6
                and (not existing.next_attempt_at or existing.next_attempt_at <= timezone.now())
            )
        else:
            account = (
                BankAccount.objects.select_for_update()
                .filter(
                    id=account.id,
                    profile=profile,
                    verified_at__isnull=False,
                )
                .first()
            )
            if not account:
                raise ValueError("Select a verified bank account belonging to your profile.")
            tranches = list(
                Tranche.objects.select_for_update().filter(profile=profile, status="READY_TO_CLAIM").order_by("id")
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
            payout = Payout.objects.create(
                profile=profile,
                bank_account=account,
                amount_ngn=amount,
                status="PENDING",
                idempotency_key=request_key,
            )
            PayoutTranche.objects.bulk_create([PayoutTranche(payout=payout, tranche=tranche) for tranche in tranches])
            LedgerEntry.objects.create(
                account_key=f"ben:{profile.id}:ngn",
                currency="NGN",
                amount=-amount,
                kind="PAYOUT_HOLD",
                ref_type="Payout",
                ref_id=str(payout.id),
                memo="Bank payout in progress",
            )
            write_audit(
                request,
                "PAYOUT_CREATED",
                payout,
                after={"status": payout.status, "amount_ngn": str(amount)},
            )
            payout_id = payout.id
            should_submit = True

    if should_submit:
        _submit_pending_payout(payout_id)
    return Payout.objects.get(id=payout_id)


def _submit_pending_payout(payout_id):
    payout = Payout.objects.select_related("profile", "bank_account").get(id=payout_id)
    if payout.status != "PENDING" or (payout.next_attempt_at and payout.next_attempt_at > timezone.now()):
        return payout
    provider = get_payout_provider()
    try:
        reference, status = provider.payout(
            payout.bank_account.bank_code,
            payout.bank_account.account_number,
            payout.amount_ngn,
            idempotency_key=payout.idempotency_key,
        )
    except PayoutProviderError:
        with transaction.atomic():
            payout = Payout.objects.select_for_update().get(id=payout_id)
            if payout.status != "PENDING":
                return payout
            payout.submission_attempts += 1
            retry_delays = [10, 30, 120, 600]
            payout.next_attempt_at = (
                timezone.now() + timedelta(seconds=retry_delays[min(payout.submission_attempts - 1, 3)])
                if payout.submission_attempts < 6
                else None
            )
            payout.failure_reason = "Payout submission is awaiting provider confirmation."
            payout.save(
                update_fields=[
                    "submission_attempts",
                    "next_attempt_at",
                    "failure_reason",
                    "updated_at",
                ]
            )
            write_system_audit(
                "PAYOUT_SUBMISSION_RETRY",
                payout,
                after={
                    "attempts": payout.submission_attempts,
                    "retry_at": payout.next_attempt_at.isoformat() if payout.next_attempt_at else None,
                },
            )
        logger.exception("Payout submission for %s needs an idempotent retry.", payout_id)
        return payout

    if status not in {"PROCESSING", "SUCCESS", "FAILED"}:
        raise ValueError(f"Unsupported payout provider status: {status}")
    with transaction.atomic():
        payout = Payout.objects.select_for_update().get(id=payout_id)
        if payout.status != "PENDING":
            return payout
        payout.provider_reference = reference
        payout.status = status
        payout.session_id = f"SIM-{reference}"
        payout.submission_attempts += 1
        payout.next_attempt_at = None
        payout.failure_reason = ""
        if status == "FAILED":
            payout.failure_reason = "The simulated payout provider rejected this account."
            LedgerEntry.objects.create(
                account_key=f"ben:{payout.profile_id}:ngn",
                currency="NGN",
                amount=payout.amount_ngn,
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
                "submission_attempts",
                "next_attempt_at",
                "updated_at",
            ]
        )
        write_system_audit(
            "PAYOUT_SUBMITTED",
            payout,
            before={"status": "PENDING"},
            after={"status": status},
        )
        if status == "FAILED":
            write_system_audit(
                "PAYOUT_FAILED",
                payout,
                before={"status": "PENDING"},
                after={"status": "FAILED", "reason": payout.failure_reason},
            )
    return payout


def retry_pending_payouts():
    pending_ids = list(
        Payout.objects.filter(status="PENDING", submission_attempts__lt=6)
        .filter(Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=timezone.now()))
        .values_list("id", flat=True)
    )
    for payout_id in pending_ids:
        _submit_pending_payout(payout_id)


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
        (
            "FX rate",
            (
                f"{linked[0].tranche.fx_quote.rate_ngn_per_usdt} NGN/USDT"
                if linked and linked[0].tranche.fx_quote
                else "Unavailable"
            ),
        ),
        ("USDT converted", f"{usdt_amount} USDT"),
        ("Stellar transaction(s)", ", ".join(tx_hashes) or "Unavailable"),
        (
            "Explorer",
            ", ".join(item.tranche.release_tx.explorer_url for item in linked if item.tranche.release_tx)
            or "Unavailable",
        ),
    ]
    y = 740
    for label, value in rows:
        receipt.drawString(48, y, f"{label}: {value}")
        y -= 28
    receipt.save()
    return buffer.getvalue()


def settle_pending_payouts():
    pending_ids = list(
        Payout.objects.filter(status="PROCESSING", created_at__lte=timezone.now() - timedelta(seconds=3)).values_list(
            "id", flat=True
        )
    )
    for payout_id in pending_ids:
        payout = Payout.objects.select_related("profile__user", "bank_account").get(id=payout_id)
        if payout.status != "PROCESSING":
            continue
        provider_status = get_payout_provider().get_status(payout.provider_reference)
        if provider_status == "PROCESSING":
            continue
        if provider_status not in {"SUCCESS", "FAILED"}:
            raise ValueError(f"Unsupported payout provider status: {provider_status}")
        with transaction.atomic():
            payout = Payout.objects.select_for_update().select_related("profile__user").get(id=payout_id)
            if payout.status != "PROCESSING":
                continue
            linked = list(PayoutTranche.objects.select_related("tranche").filter(payout=payout))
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
                write_system_audit(
                    "PAYOUT_SETTLED",
                    payout,
                    before={"status": "PROCESSING"},
                    after={"status": "SUCCESS"},
                )
            else:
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
        if provider_status == "SUCCESS":
            payout.refresh_from_db()
            _persist_receipt(payout)
            get_notifier().send_email(
                payout.profile.user,
                "Your Dripay payout is complete",
                f"{payout.amount_ngn} NGN was paid to your bank account.",
            )
        else:
            get_notifier().send_email(
                payout.profile.user,
                "Your Dripay payout could not be completed",
                "The payout was reversed. Your released funds are available to claim again.",
            )
    missing_receipt_ids = Payout.objects.filter(status="SUCCESS", receipt_pdf="").values_list("id", flat=True)
    for payout_id in missing_receipt_ids.iterator():
        payout = Payout.objects.select_related("profile", "bank_account").get(id=payout_id)
        _persist_receipt(payout)


def _persist_receipt(payout):
    if payout.status != "SUCCESS" or payout.receipt_pdf:
        return
    content = ContentFile(_create_receipt(payout), name=f"payout-{payout.id}.pdf")
    payout.receipt_pdf.save(content.name, content, save=False)
    try:
        with transaction.atomic():
            stored = Payout.objects.select_for_update().get(id=payout.id)
            if stored.status != "SUCCESS" or stored.receipt_pdf:
                payout.receipt_pdf.storage.delete(payout.receipt_pdf.name)
                return
            stored.receipt_pdf.name = payout.receipt_pdf.name
            stored.save(update_fields=["receipt_pdf", "updated_at"])
    except Exception:
        payout.receipt_pdf.storage.delete(payout.receipt_pdf.name)
        raise
