from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from apps.audit.services import write_audit
from apps.core.keeper import run_keeper_iteration
from apps.core.models import KeeperHeartbeat, NotificationLog
from apps.disbursements.models import Tranche
from apps.disbursements.services import early_release_demo
from apps.integrations.models import DemoSettings
from apps.integrations.providers import get_deposit_provider
from apps.organizations.models import Organization
from apps.stellar_gateway.factory import get_gateway
from apps.treasury.models import StellarTx
from apps.treasury.services import handle_deposit_webhook


def _platform_admin(request):
    return request.user.is_authenticated and request.user.role == "PLATFORM_ADMIN"


@login_required
def platform_organizations(request):
    if not _platform_admin(request):
        return render(request, "errors/404.html", status=404)
    return render(
        request,
        "platform/orgs.html",
        {"organizations": Organization.objects.select_related("admin").order_by("-created_at")},
    )


@login_required
def platform_health(request):
    if not _platform_admin(request):
        return render(request, "errors/404.html", status=404)
    gateway_checks = get_gateway().health_check()
    heartbeat = KeeperHeartbeat.objects.filter(name="run_keeper").first()
    heartbeat_status = "No heartbeat"
    if heartbeat:
        age_seconds = (timezone.now() - heartbeat.last_seen_at).total_seconds()
        heartbeat_status = "Healthy" if age_seconds <= settings.KEEPER_INTERVAL_SECONDS * 3 else "Stale"
    return render(
        request,
        "platform/health.html",
        {
            "gateway_checks": gateway_checks,
            "heartbeat": heartbeat,
            "heartbeat_status": heartbeat_status,
            "transactions": StellarTx.objects.order_by("-created_at")[:20],
        },
    )


@login_required
def platform_demo(request):
    if not _platform_admin(request) or not settings.DEMO_MODE:
        return render(request, "errors/404.html", status=404)
    error = ""
    notice = ""
    if request.method == "POST":
        action = request.POST.get("action")
        if action in {"set_fx_rate", "clear_fx_rate", "toggle_kyb", "release_now"} and not settings.DEMO_MODE:
            error = "Demo controls are disabled outside demo mode."
        elif action == "run_keeper":
            run_keeper_iteration()
            notice = "Keeper jobs completed."
        elif action == "simulate_deposit":
            organization = get_object_or_404(
                Organization,
                id=request.POST.get("organization"),
                kyb_status="VERIFIED",
            )
            try:
                amount = Decimal(request.POST.get("amount", ""))
                payload, signature = get_deposit_provider().build_mock_webhook(organization, amount)
                handle_deposit_webhook(payload, signature)
            except (ValueError, InvalidOperation) as exc:
                error = str(exc)
            else:
                notice = "Simulated deposit processed."
        elif action == "gateway_balances":
            organization = get_object_or_404(
                Organization.objects.select_related("treasury_wallet"),
                id=request.POST.get("organization"),
            )
            if not organization.treasury_wallet:
                error = "Organisation treasury wallet is not set up."
            else:
                balances = get_gateway().get_balances(organization.treasury_wallet.public_key)
                notice = f"Simulated wallet balances: {balances}"
        elif action == "set_fx_rate":
            try:
                rate = Decimal(request.POST.get("rate", ""))
                if not rate.is_finite() or rate <= 0 or rate.quantize(Decimal("0.0000001")) != rate:
                    raise ValueError("Enter a positive rate with up to 7 decimal places.")
            except (InvalidOperation, ValueError):
                error = "Enter a positive rate with up to 7 decimal places."
            else:
                demo_settings = DemoSettings.current()
                before_rate = demo_settings.fx_rate_override
                demo_settings.fx_rate_override = rate
                demo_settings.save(update_fields=["fx_rate_override", "updated_at"])
                write_audit(
                    request,
                    "DEMO_FX_RATE_UPDATED",
                    demo_settings,
                    before={"fx_rate_override": str(before_rate) if before_rate is not None else None},
                    after={"fx_rate_override": str(rate)},
                )
                notice = "Demo FX rate override saved."
        elif action == "clear_fx_rate":
            demo_settings = DemoSettings.current()
            before_rate = demo_settings.fx_rate_override
            demo_settings.fx_rate_override = None
            demo_settings.save(update_fields=["fx_rate_override", "updated_at"])
            write_audit(
                request,
                "DEMO_FX_RATE_CLEARED",
                demo_settings,
                before={"fx_rate_override": str(before_rate) if before_rate is not None else None},
                after={"fx_rate_override": None},
            )
            notice = "Demo FX rate override cleared."
        elif action == "toggle_kyb":
            demo_settings = DemoSettings.current()
            current_value = (
                settings.KYB_AUTO_APPROVE
                if demo_settings.kyb_auto_approve_override is None
                else demo_settings.kyb_auto_approve_override
            )
            demo_settings.kyb_auto_approve_override = not current_value
            demo_settings.save(update_fields=["kyb_auto_approve_override", "updated_at"])
            write_audit(
                request,
                "DEMO_KYB_OVERRIDE_UPDATED",
                demo_settings,
                before={"kyb_auto_approve": current_value},
                after={"kyb_auto_approve": not current_value},
            )
            notice = f"Demo KYB auto-approval is now {'on' if not current_value else 'off'}."
        elif action == "release_now":
            tranche = get_object_or_404(
                Tranche.objects.select_related("schedule"),
                id=request.POST.get("tranche"),
                status="LOCKED",
            )
            try:
                early_release_demo(tranche.schedule, tranche.id, request)
            except ValueError as exc:
                error = str(exc)
            else:
                notice = "Demo shortcut used. The tranche will unlock shortly."
        else:
            error = "Choose a supported demo action."
    demo_settings = DemoSettings.objects.filter(pk=1).first()
    effective_kyb_auto_approve = settings.KYB_AUTO_APPROVE
    if demo_settings and demo_settings.kyb_auto_approve_override is not None:
        effective_kyb_auto_approve = demo_settings.kyb_auto_approve_override
    return render(
        request,
        "platform/demo_tools.html",
        {
            "organizations": Organization.objects.filter(kyb_status="VERIFIED"),
            "locked_tranches": (
                Tranche.objects.filter(status="LOCKED").select_related(
                    "schedule__organization",
                    "profile",
                )
                if settings.DEMO_MODE
                else Tranche.objects.none()
            ),
            "demo_settings": demo_settings,
            "kyb_auto_approve": effective_kyb_auto_approve,
            "demo_mode": settings.DEMO_MODE,
            "error": error,
            "notice": notice,
        },
    )


@login_required
def dev_outbox(request):
    if not _platform_admin(request) or (not settings.DEBUG and not settings.DEMO_MODE):
        return render(request, "errors/404.html", status=404)
    return render(
        request,
        "platform/outbox.html",
        {"notifications": NotificationLog.objects.select_related("user").order_by("-created_at")[:200]},
    )
