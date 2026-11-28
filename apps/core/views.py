
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render

from apps.core.models import KeeperHeartbeat, NotificationLog
from apps.disbursements.services import release_due_tranches
from apps.integrations.providers import get_deposit_provider
from apps.organizations.models import Organization
from apps.payouts.services import settle_pending_payouts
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
    gateway_status = "SIMULATED (no live Horizon connection)" if settings.DEMO_MODE else "Not configured"
    return render(
        request,
        "platform/health.html",
        {
            "gateway_status": gateway_status,
            "heartbeat": KeeperHeartbeat.objects.filter(name="run_keeper").first(),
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
        if action == "run_keeper":
            release_due_tranches()
            settle_pending_payouts()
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
        else:
            error = "Choose a supported demo action."
    return render(
        request,
        "platform/demo_tools.html",
        {
            "organizations": Organization.objects.filter(kyb_status="VERIFIED"),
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
