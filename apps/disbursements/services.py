import logging
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.audit.services import write_audit, write_system_audit
from apps.core.money import ceil_to_7dp, round_money
from apps.core.states import transition_tranche
from apps.disbursements.models import Schedule, Tranche, TrancheChainEvent
from apps.integrations.providers import get_fx_provider, get_notifier
from apps.stellar_gateway.base import StellarGatewayError
from apps.stellar_gateway.factory import get_gateway
from apps.treasury.models import LedgerEntry

logger = logging.getLogger(__name__)


def _available_usdt(organization):
    account_key = f"org:{organization.id}:usdt"
    entries = LedgerEntry.objects.filter(account_key=account_key, currency="USDT")
    return sum((entry.amount for entry in entries), Decimal(0))


def _post_lock_entries(organization, tranches, tx):
    LedgerEntry.objects.bulk_create(
        [
            LedgerEntry(
                account_key=f"org:{organization.id}:usdt",
                currency="USDT",
                amount=-tranche.usdt_locked,
                kind="LOCK",
                ref_type="Tranche",
                ref_id=str(tranche.id),
                tx_hash=tx.hash,
                memo="USDT locked for beneficiary",
            )
            for tranche in tranches
        ]
    )


def lock_pending_tranches(schedule, request=None):
    organization = schedule.organization
    gateway = get_gateway()
    balance = _available_usdt(organization)
    pending = list(
        Tranche.objects.filter(schedule=schedule, status="PENDING_LOCK", balance_id="")
        .select_related("profile", "profile__wallet")
        .order_by("index", "profile_id")
    )
    has_unverifiable_lock = (
        Tranche.objects.filter(
            schedule=schedule,
            status="PENDING_LOCK",
        )
        .exclude(balance_id="")
        .exists()
    )
    if has_unverifiable_lock:
        schedule.status = "PARTIAL"
        schedule.save(update_fields=["status", "updated_at"])
        return False, "A claimable balance needs manual review and will not be locked twice."
    total_required = sum((tranche.usdt_locked for tranche in pending), Decimal(0))
    if balance < total_required:
        schedule.status = "FAILED"
        schedule.save(update_fields=["status", "updated_at"])
        return False, "Treasury USDT balance is too low to lock this schedule."
    reserve_required = Decimal(len(pending))
    xlm_balance = gateway.get_balances(organization.treasury_wallet.public_key).get("XLM", Decimal(0))
    if xlm_balance < reserve_required:
        schedule.status = "FAILED"
        schedule.save(update_fields=["status", "updated_at"])
        return False, "Treasury XLM balance is too low for the claimable-balance reserve."
    for offset in range(0, len(pending), 50):
        batch = pending[offset : offset + 50]
        try:
            tx, balance_ids = gateway.lock_tranches(
                organization.treasury_wallet,
                batch,
                (settings.RECLAIM_GRACE_MINUTES * 60 if settings.DEMO_MODE else settings.RECLAIM_GRACE_DAYS * 86400),
            )
        except StellarGatewayError:
            logger.exception("Stellar lock batch failed for schedule %s", schedule.id)
            schedule.status = "PARTIAL"
            schedule.save(update_fields=["status", "updated_at"])
            return False, "A lock batch failed. Retry the pending locks from this schedule."
        with transaction.atomic():
            saved = []
            for tranche in batch:
                balance_id = balance_ids.get(str(tranche.id))
                if not balance_id or not gateway.verify_balance(
                    balance_id,
                    {
                        "amount": tranche.usdt_locked,
                        "beneficiary": tranche.profile.wallet.public_key,
                        "organization": organization.treasury_wallet.public_key,
                        "unlock_at": tranche.unlock_at,
                        "grace_s": (
                            settings.RECLAIM_GRACE_MINUTES * 60
                            if settings.DEMO_MODE
                            else settings.RECLAIM_GRACE_DAYS * 86400
                        ),
                    },
                ):
                    tranche.needs_attention = True
                    tranche.last_error = "Claimable balance verification failed."
                    tranche.balance_id = balance_id or ""
                    tranche.lock_tx = tx
                    tranche.save(
                        update_fields=[
                            "needs_attention",
                            "last_error",
                            "balance_id",
                            "lock_tx",
                            "updated_at",
                        ]
                    )
                    schedule.status = "PARTIAL"
                    schedule.save(update_fields=["status", "updated_at"])
                    return False, "A created claimable balance did not match the schedule."
                transition_tranche(tranche, "LOCKED")
                tranche.balance_id = balance_id
                tranche.lock_tx = tx
                tranche.save(update_fields=["status", "balance_id", "lock_tx", "updated_at"])
                write_system_audit(
                    "TRANCHE_LOCKED",
                    tranche,
                    before={"status": "PENDING_LOCK"},
                    after={"status": "LOCKED", "balance_id": balance_id, "tx_hash": tx.hash},
                )
                saved.append(tranche)
            _post_lock_entries(organization, saved, tx)
    schedule.status = "ACTIVE"
    schedule.save(update_fields=["status", "updated_at"])
    if request:
        write_audit(
            request,
            "SCHEDULE_LOCKED",
            schedule,
            after={"status": schedule.status, "tranche_count": len(pending)},
        )
    return True, ""


def retry_schedule_locks(schedule, request=None):
    if schedule.status not in {"PARTIAL", "FAILED"}:
        raise ValueError("Only schedules with pending locks can be retried.")
    schedule.status = "LOCKING"
    schedule.save(update_fields=["status", "updated_at"])
    return lock_pending_tranches(schedule, request)


def lock_scheduled_tranches():
    schedules = Schedule.objects.filter(status="LOCKING").select_related(
        "organization", "organization__treasury_wallet"
    )
    for schedule in schedules.iterator():
        success, reason = lock_pending_tranches(schedule)
        if not success:
            logger.warning("Locking schedule %s did not complete: %s", schedule.id, reason)


def early_release_demo(schedule, tranche_id, request):
    if not settings.DEMO_MODE:
        raise ValueError("Demo release is disabled.")
    with transaction.atomic():
        tranche = Tranche.objects.select_for_update().get(
            id=tranche_id,
            schedule=schedule,
            status="LOCKED",
        )
        if not tranche.pending_early_release_at:
            tranche.pending_early_release_at = timezone.now() + timedelta(seconds=20)
            tranche.save(update_fields=["pending_early_release_at", "updated_at"])
        new_unlock = tranche.pending_early_release_at
        previous_balance = tranche.balance_id
        previous_unlock = tranche.unlock_at
    gateway = get_gateway()
    tx, new_balance_id = gateway.early_release_demo(
        schedule.organization.treasury_wallet,
        tranche,
        int(new_unlock.timestamp()),
        settings.RECLAIM_GRACE_MINUTES * 60,
    )
    with transaction.atomic():
        tranche = Tranche.objects.select_for_update().get(
            id=tranche_id,
            schedule=schedule,
            status="LOCKED",
        )
        if tranche.balance_id == new_balance_id and not tranche.pending_early_release_at:
            return tranche
        if tranche.pending_early_release_at != new_unlock:
            raise ValueError("The pending demo release changed before it could be recorded.")
        TrancheChainEvent.objects.create(
            tranche=tranche,
            tx=tx,
            previous_balance_id=previous_balance,
            new_balance_id=new_balance_id,
            previous_unlock_at=previous_unlock,
            new_unlock_at=new_unlock,
            action="EARLY_RELEASE_DEMO",
        )
        tranche.balance_id = new_balance_id
        tranche.unlock_at = new_unlock
        tranche.pending_early_release_at = None
        tranche.save(update_fields=["balance_id", "unlock_at", "pending_early_release_at", "updated_at"])
        write_audit(
            request,
            "EARLY_RELEASE_DEMO",
            tranche,
            before={"balance_id": previous_balance, "unlock_at": previous_unlock.isoformat()},
            after={"balance_id": new_balance_id, "unlock_at": new_unlock.isoformat()},
        )
    return tranche


def clawback_tranche(schedule, tranche_id, reason, request):
    reason = reason.strip()
    if not reason:
        raise ValueError("A clawback reason is required.")
    with transaction.atomic():
        tranche = Tranche.objects.select_for_update().get(
            id=tranche_id,
            schedule=schedule,
            status="LOCKED",
        )
        cutoff = timezone.now() + timedelta(seconds=settings.CLAWBACK_CUTOFF_SECONDS)
        if cutoff >= tranche.unlock_at:
            raise ValueError("Clawback is no longer available this close to unlock.")
    tx = get_gateway().clawback(schedule.organization.treasury_wallet, [tranche])
    with transaction.atomic():
        tranche = Tranche.objects.select_for_update().get(id=tranche_id, schedule=schedule)
        if tranche.status == "CLAWED_BACK":
            return tranche
        if tranche.status != "LOCKED":
            raise ValueError("The tranche changed while clawback was being submitted.")
        transition_tranche(tranche, "CLAWED_BACK")
        tranche.clawback_tx = tx
        tranche.save(update_fields=["status", "clawback_tx", "updated_at"])
        LedgerEntry.objects.create(
            account_key=f"org:{schedule.organization_id}:usdt",
            currency="USDT",
            amount=tranche.usdt_locked,
            kind="CLAWBACK",
            ref_type="Tranche",
            ref_id=str(tranche.id),
            tx_hash=tx.hash,
            memo="Clawed back before unlock",
        )
        write_audit(
            request,
            "CLAWBACK",
            tranche,
            before={"status": "LOCKED"},
            after={"status": "CLAWED_BACK", "reason": reason},
        )
    get_notifier().send_email(
        tranche.profile.user,
        "A scholarship tranche was returned to the sponsor",
        f"Your sponsor revoked a future tranche. Reason: {reason}",
    )
    return tranche


def reclaim_stale_tranche(schedule, tranche_id, request):
    with transaction.atomic():
        tranche = Tranche.objects.select_for_update().get(
            id=tranche_id,
            schedule=schedule,
            status__in=["LOCKED", "UNLOCKED_CONVERTING"],
        )
        grace = (
            timedelta(minutes=settings.RECLAIM_GRACE_MINUTES)
            if settings.DEMO_MODE
            else timedelta(days=settings.RECLAIM_GRACE_DAYS)
        )
        if timezone.now() < tranche.unlock_at + grace:
            raise ValueError("The stale reclaim grace period has not elapsed.")
    tx = get_gateway().reclaim_stale(schedule.organization.treasury_wallet, tranche)
    with transaction.atomic():
        tranche = Tranche.objects.select_for_update().get(id=tranche_id, schedule=schedule)
        if tranche.status == "CLAWED_BACK":
            return tranche
        previous_status = tranche.status
        if previous_status not in {"LOCKED", "UNLOCKED_CONVERTING"}:
            raise ValueError("The tranche changed while reclaim was being submitted.")
        tranche.clawback_tx = tx
        transition_tranche(tranche, "CLAWED_BACK")
        tranche.save(update_fields=["clawback_tx", "status", "updated_at"])
        LedgerEntry.objects.create(
            account_key=f"org:{schedule.organization_id}:usdt",
            currency="USDT",
            amount=tranche.usdt_locked,
            kind="CLAWBACK",
            ref_type="Tranche",
            ref_id=str(tranche.id),
            tx_hash=tx.hash,
            memo="Stale claimable balance reclaimed",
        )
        write_audit(
            request,
            "STALE_RECLAIM",
            tranche,
            before={"status": previous_status},
            after={"status": "CLAWED_BACK"},
        )
    get_notifier().send_email(
        tranche.profile.user,
        "An expired scholarship tranche was returned to the sponsor",
        "The sponsor reclaimed a tranche after its claim window expired.",
    )
    return tranche


def release_due_tranches():
    now = timezone.now()
    due_ids = list(
        Tranche.objects.filter(
            status__in=["LOCKED", "UNLOCKED_CONVERTING"],
            unlock_at__lte=now - timedelta(seconds=settings.CLAIM_BUFFER_SECONDS),
        )
        .filter(Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now))
        .values_list("id", flat=True)
    )
    for tranche_id in due_ids:
        with transaction.atomic():
            tranche = (
                Tranche.objects.select_for_update()
                .select_related("profile", "profile__wallet", "schedule", "schedule__organization")
                .get(id=tranche_id)
            )
            if (
                tranche.status not in {"LOCKED", "UNLOCKED_CONVERTING"}
                or tranche.unlock_at > timezone.now() - timedelta(seconds=settings.CLAIM_BUFFER_SECONDS)
                or (tranche.next_attempt_at and tranche.next_attempt_at > timezone.now())
            ):
                continue
            tranche.next_attempt_at = timezone.now() + timedelta(seconds=60)
            if tranche.status == "LOCKED":
                quote = tranche.fx_quote
                if not quote or quote.valid_until <= timezone.now():
                    quote = get_fx_provider().get_quote()
                if tranche.schedule.denomination == "NGN_EQUIVALENT":
                    needed = ceil_to_7dp(Decimal(tranche.ngn_target) / quote.rate_ngn_per_usdt)
                    if needed <= tranche.usdt_locked:
                        platform_amount = needed
                        excess = tranche.usdt_locked - needed
                        ngn_amount = tranche.ngn_target
                    else:
                        platform_amount = tranche.usdt_locked
                        excess = Decimal(0)
                        ngn_amount = round_money(tranche.usdt_locked * quote.rate_ngn_per_usdt)
                        tranche.needs_attention = True
                else:
                    platform_amount = tranche.usdt_locked
                    excess = Decimal(0)
                    ngn_amount = round_money(platform_amount * quote.rate_ngn_per_usdt)
                tranche.usdt_to_platform = platform_amount
                tranche.usdt_excess_returned = excess
                tranche.ngn_credited = ngn_amount
                tranche.fx_quote = quote
                transition_tranche(tranche, "UNLOCKED_CONVERTING")
            tranche.save(
                update_fields=[
                    "status",
                    "usdt_to_platform",
                    "usdt_excess_returned",
                    "ngn_credited",
                    "fx_quote",
                    "next_attempt_at",
                    "needs_attention",
                    "updated_at",
                ]
            )
            platform_amount = tranche.usdt_to_platform
            excess = tranche.usdt_excess_returned
            ngn_amount = tranche.ngn_credited

        try:
            tx = get_gateway().claim_and_convert(
                tranche.profile.wallet,
                tranche,
                platform_amount,
                excess,
            )
        except StellarGatewayError as exc:
            with transaction.atomic():
                tranche = Tranche.objects.select_for_update().get(id=tranche_id)
                if tranche.status != "UNLOCKED_CONVERTING":
                    continue
                tranche.attempts += 1
                retry_delays = [10, 30, 120, 600]
                delay = retry_delays[min(tranche.attempts - 1, len(retry_delays) - 1)]
                tranche.next_attempt_at = timezone.now() + timedelta(seconds=delay)
                tranche.last_error = str(exc)
                if tranche.attempts >= 6:
                    tranche.needs_attention = True
                tranche.save(
                    update_fields=[
                        "attempts",
                        "next_attempt_at",
                        "last_error",
                        "needs_attention",
                        "updated_at",
                    ]
                )
            logger.exception("Release failed for tranche %s", tranche_id)
            continue

        with transaction.atomic():
            tranche = (
                Tranche.objects.select_for_update()
                .select_related("profile", "profile__user", "schedule", "schedule__organization")
                .get(id=tranche_id)
            )
            if tranche.status == "READY_TO_CLAIM":
                continue
            if tranche.status != "UNLOCKED_CONVERTING":
                continue
            tranche.usdt_to_platform = platform_amount
            tranche.usdt_excess_returned = excess
            tranche.ngn_credited = ngn_amount
            tranche.release_tx = tx
            transition_tranche(tranche, "READY_TO_CLAIM")
            tranche.next_attempt_at = None
            tranche.last_error = ""
            tranche.save(
                update_fields=[
                    "status",
                    "usdt_to_platform",
                    "usdt_excess_returned",
                    "ngn_credited",
                    "release_tx",
                    "next_attempt_at",
                    "last_error",
                    "needs_attention",
                    "updated_at",
                ]
            )
            LedgerEntry.objects.bulk_create(
                [
                    LedgerEntry(
                        account_key=f"ben:{tranche.profile_id}:ngn",
                        currency="NGN",
                        amount=ngn_amount,
                        kind="RELEASE",
                        ref_type="Tranche",
                        ref_id=str(tranche.id),
                        memo="Released stipend credit",
                    ),
                    LedgerEntry(
                        account_key="platform:liquidity:usdt",
                        currency="USDT",
                        amount=platform_amount,
                        kind="RELEASE",
                        ref_type="Tranche",
                        ref_id=str(tranche.id),
                        tx_hash=tx.hash,
                        memo="USDT converted for beneficiary payout",
                    ),
                ]
                + (
                    [
                        LedgerEntry(
                            account_key=f"org:{tranche.schedule.organization_id}:usdt",
                            currency="USDT",
                            amount=excess,
                            kind="CONVERSION",
                            ref_type="Tranche",
                            ref_id=str(tranche.id),
                            tx_hash=tx.hash,
                            memo="Unused FX buffer returned",
                        )
                    ]
                    if excess > 0
                    else []
                )
            )
            write_system_audit(
                "TRANCHE_RELEASED",
                tranche,
                before={"status": "UNLOCKED_CONVERTING"},
                after={"status": tranche.status, "ngn_credited": str(ngn_amount)},
            )
        notifier = get_notifier()
        notifier.send_email(
            tranche.profile.user,
            "Your Dripay scholarship funds are ready",
            f"{ngn_amount} NGN is ready to claim to your bank account.",
        )
        if tranche.profile.user.phone:
            notifier.send_sms(
                tranche.profile.user,
                "Your Dripay scholarship funds are ready to claim.",
            )
