import csv
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db.models import Prefetch
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.audit.services import write_audit
from apps.beneficiaries.models import BeneficiaryProfile, EvidenceFile
from apps.core.money import round_money
from apps.disbursements.models import Schedule, Tranche
from apps.integrations.providers import get_deposit_provider, get_kyb_provider, get_notifier
from apps.organizations.forms import OrganizationKybForm, PortalConfigForm
from apps.organizations.models import Organization, OrganizationKyb, PortalConfig
from apps.stellar_gateway.base import StellarGatewayError
from apps.treasury.models import Deposit, FxQuote, LedgerEntry
from apps.treasury.services import handle_deposit_webhook
from apps.wallets.services import provision_organization_wallet


def get_org(user):
    if not user.is_authenticated or user.role != "ORG_ADMIN":
        return None
    return Organization.objects.filter(admin=user).first()


def _application_profiles(organization):
    return (
        BeneficiaryProfile.objects.filter(organization=organization)
        .order_by("-created_at")
        .prefetch_related(
            Prefetch(
                "evidencefile_set",
                queryset=EvidenceFile.objects.filter(kind="AWARD_LETTER", is_current=True),
                to_attr="current_award_letters",
            )
        )
    )


@login_required
def org_home(request):
    org = get_org(request.user)
    if not org:
        return render(request, "errors/404.html", status=404)
    account_key = f"org:{org.id}:usdt"
    vault_usdt = sum(
        LedgerEntry.objects.filter(account_key=account_key, currency="USDT").values_list("amount", flat=True),
        Decimal(0),
    )
    quote = FxQuote.objects.order_by("-quoted_at").first()
    return render(
        request,
        "org/home.html",
        {
            "org": org,
            "schedules": Schedule.objects.filter(organization=org).order_by("-created_at"),
            "vault_usdt": vault_usdt,
            "approx_ngn": round_money(vault_usdt * quote.rate_ngn_per_usdt) if quote else None,
            "latest_quote": quote,
            "next_release": Tranche.objects.filter(
                schedule__organization=org,
                status="LOCKED",
                unlock_at__gt=timezone.now(),
            )
            .order_by("unlock_at")
            .first(),
            "attention_count": Tranche.objects.filter(
                schedule__organization=org,
                needs_attention=True,
            ).count(),
            "application_count": BeneficiaryProfile.objects.filter(organization=org).count(),
        },
    )


@login_required
def org_vault(request):
    org = get_org(request.user)
    if not org:
        return render(request, "errors/404.html", status=404)
    if request.method == "POST":
        from decimal import Decimal

        try:
            amount = Decimal(request.POST.get("amount", "1000000"))
            payload, signature = get_deposit_provider().build_mock_webhook(org, amount)
            handle_deposit_webhook(payload, signature)
        except ValueError as exc:
            return render(
                request,
                "org/vault.html",
                {
                    "org": org,
                    "deposits": Deposit.objects.filter(organization=org).order_by("-created_at"),
                    "error": str(exc),
                },
                status=400,
            )
    account_number, bank_name = get_deposit_provider().create_virtual_account(org)
    vault_usdt = sum(
        LedgerEntry.objects.filter(
            account_key=f"org:{org.id}:usdt",
            currency="USDT",
        ).values_list("amount", flat=True),
        Decimal(0),
    )
    return render(
        request,
        "org/vault.html",
        {
            "org": org,
            "deposits": Deposit.objects.filter(organization=org).order_by("-created_at"),
            "account_number": account_number,
            "bank_name": bank_name,
            "vault_usdt": vault_usdt,
        },
    )


@login_required
def org_schedules(request):
    org = get_org(request.user)
    if not org:
        return render(request, "errors/404.html", status=404)
    return render(
        request,
        "org/schedules.html",
        {"schedules": Schedule.objects.filter(organization=org).order_by("-created_at")},
    )


@login_required
def org_beneficiaries(request):
    org = get_org(request.user)
    if not org:
        return render(request, "errors/404.html", status=404)
    profiles = BeneficiaryProfile.objects.filter(organization=org).select_related("user", "wallet")
    return render(request, "org/beneficiaries.html", {"profiles": profiles})


@login_required
def org_ledger(request):
    org = get_org(request.user)
    if not org:
        return render(request, "errors/404.html", status=404)
    entries = LedgerEntry.objects.filter(account_key__startswith=f"org:{org.id}:").order_by("-created_at")
    if request.GET.get("format") == "csv":
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="dripay-ledger-{org.id}.csv"'
        writer = csv.writer(response)
        writer.writerow(["timestamp", "account", "currency", "amount", "kind", "reference", "transaction"])
        for entry in entries:
            writer.writerow(
                [
                    timezone.localtime(entry.created_at).isoformat(),
                    entry.account_key,
                    entry.currency,
                    entry.amount,
                    entry.kind,
                    entry.ref_id,
                    entry.tx_hash,
                ]
            )
        return response
    return render(request, "org/ledger.html", {"entries": entries})


@login_required
def org_ledger_fragment(request):
    org = get_org(request.user)
    if not org:
        return render(request, "errors/404.html", status=404)
    entries = LedgerEntry.objects.filter(account_key__startswith=f"org:{org.id}:").order_by("-created_at")
    return render(request, "org/_ledger_entries.html", {"entries": entries})


@csrf_exempt
@require_POST
def mock_deposit_webhook(request):
    signature = request.headers.get("X-Dripay-Signature", "")
    try:
        deposit = handle_deposit_webhook(request.body, signature)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except StellarGatewayError as exc:
        return JsonResponse({"error": str(exc)}, status=503)
    return JsonResponse({"deposit_id": str(deposit.id), "status": deposit.status})


@login_required
def applications(request):
    org = get_org(request.user)
    if not org:
        return render(request, "errors/404.html", status=404)
    if request.method == "POST":
        profile = get_object_or_404(BeneficiaryProfile, id=request.POST["profile"], organization=org)
        decision = request.POST["decision"]
        note = request.POST.get("note", "").strip()
        if decision not in {"APPROVED", "REJECTED", "NEEDS_REUPLOAD"}:
            return render(
                request,
                "org/applications.html",
                {
                    "profiles": _application_profiles(org),
                    "error": "Select a valid application decision.",
                },
                status=400,
            )
        if decision in {"REJECTED", "NEEDS_REUPLOAD"} and not note:
            return render(
                request,
                "org/applications.html",
                {
                    "profiles": _application_profiles(org),
                    "error": "A reason or note is required for this decision.",
                },
                status=400,
            )
        previous_status = profile.status
        profile.status = decision
        profile.review_note = note
        profile.reviewed_by = request.user
        profile.save(update_fields=["status", "review_note", "reviewed_by", "updated_at"])
        write_audit(
            request,
            "APPLICATION_DECISION",
            profile,
            before={"status": previous_status},
            after={"status": profile.status, "note": note},
        )
        if previous_status != decision:
            subject = {
                "APPROVED": "Your scholarship application was approved",
                "REJECTED": "Your scholarship application was not approved",
                "NEEDS_REUPLOAD": "Please update your scholarship application",
            }[decision]
            body = {
                "APPROVED": "Your sponsor approved your scholarship application.",
                "REJECTED": f"Your sponsor did not approve your application. Reason: {note}",
                "NEEDS_REUPLOAD": f"Your sponsor requested a document update. Note: {note}",
            }[decision]
            notifier = get_notifier()
            notifier.send_email(profile.user, subject, body)
            if profile.user.phone:
                notifier.send_sms(profile.user, body)
        return redirect("applications")
    return render(request, "org/applications.html", {"profiles": _application_profiles(org)})


@login_required
def org_kyb(request):
    org = get_org(request.user)
    if not org:
        return render(request, "errors/404.html", status=404)
    instance, _ = OrganizationKyb.objects.get_or_create(
        organization=org,
        defaults={
            "signatory_name": request.user.full_name,
            "signatory_email": request.user.email,
            "signatory_phone": request.user.phone,
        },
    )
    form = OrganizationKybForm(request.POST or None, request.FILES or None, instance=instance)
    if request.method == "POST" and form.is_valid():
        kyb = form.save(commit=False)
        kyb.submitted_at = timezone.now()
        kyb.save()
        previous_status = org.kyb_status
        org.kyb_status = get_kyb_provider().check(kyb)
        org.save(update_fields=["kyb_status", "updated_at"])
        if org.kyb_status == "VERIFIED":
            provision_organization_wallet(org)
        write_audit(
            request,
            "KYB_SUBMITTED",
            org,
            before={"kyb_status": previous_status},
            after={"kyb_status": org.kyb_status},
        )
        return redirect("org_kyb")
    return render(request, "org/kyb.html", {"org": org, "form": form})


@login_required
def org_portal(request):
    org = get_org(request.user)
    if not org:
        return render(request, "errors/404.html", status=404)
    portal, _ = PortalConfig.objects.get_or_create(organization=org)
    form = PortalConfigForm(request.POST or None, instance=portal)
    if request.method == "POST" and form.is_valid():
        form.save()
        return redirect("org_portal")
    return render(request, "org/portal.html", {"org": org, "portal": portal, "form": form})


@login_required
def platform_kyb(request):
    if request.user.role != "PLATFORM_ADMIN":
        return render(request, "errors/404.html", status=404)
    if request.method == "POST":
        org = get_object_or_404(Organization, id=request.POST.get("organization"))
        decision = request.POST.get("decision")
        note = request.POST.get("note", "").strip()
        if decision not in {"VERIFIED", "REJECTED"} or (decision == "REJECTED" and not note):
            return render(
                request,
                "platform/kyb.html",
                {
                    "organizations": Organization.objects.filter(kyb_status="SUBMITTED"),
                    "error": "Select a valid decision and provide a rejection note.",
                },
                status=400,
            )
        previous_status = org.kyb_status
        org.kyb_status = decision
        org.kyb_reviewed_by = request.user
        org.kyb_note = note
        org.save(update_fields=["kyb_status", "kyb_reviewed_by", "kyb_note", "updated_at"])
        if org.kyb_status == "VERIFIED":
            provision_organization_wallet(org)
        write_audit(
            request,
            "KYB_DECISION",
            org,
            before={"kyb_status": previous_status},
            after={"kyb_status": decision, "note": note},
        )
        return redirect("platform_kyb")
    return render(
        request,
        "platform/kyb.html",
        {"organizations": Organization.objects.filter(kyb_status="SUBMITTED").order_by("created_at")},
    )
