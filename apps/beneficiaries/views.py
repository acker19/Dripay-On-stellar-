import hashlib
import hmac
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit

from apps.accounts.models import User
from apps.audit.services import write_audit
from apps.beneficiaries.forms import AwardLetterUploadForm, BeneficiaryApplicationForm
from apps.beneficiaries.models import BeneficiaryProfile, EvidenceFile
from apps.core.models import NotificationLog
from apps.disbursements.models import Tranche
from apps.integrations.providers import get_kyc_provider, get_notifier
from apps.organizations.models import Organization, OrganizationKyb, PortalConfig
from apps.payouts.models import Payout
from apps.stellar_gateway.base import StellarGatewayError
from apps.wallets.services import provision_wallet


@require_http_methods(["GET", "POST"])
@ratelimit(key="ip", rate="5/h", block=True)
def apply(request, slug):
    org = get_object_or_404(Organization, slug=slug)
    portal_config = get_object_or_404(PortalConfig, organization=org)
    if not portal_config.is_accepting_applications:
        return render(request, "errors/404.html", status=404)
    form = BeneficiaryApplicationForm(
        request.POST or None,
        request.FILES or None,
        portal_config=portal_config,
    )
    if request.method == "POST" and form.is_valid():
        national_id = form.cleaned_data.get("national_id", "")
        if national_id and not get_kyc_provider().verify_national_id(national_id, form.cleaned_data["legal_name"]):
            form.add_error("national_id", "National ID could not be verified.")
        else:
            try:
                wallet = provision_wallet("BENEFICIARY")
            except StellarGatewayError:
                form.add_error(None, "Wallet setup could not start. Please try again.")
                return render(
                    request, "apply.html", {"org": org, "portal_config": portal_config, "form": form}, status=503
                )
            with transaction.atomic():
                user = User.objects.create_user(
                    email=form.cleaned_data["email"],
                    password=form.cleaned_data["password"],
                    full_name=form.cleaned_data["legal_name"],
                    phone=form.cleaned_data["phone"],
                    role="BENEFICIARY",
                )
                profile = BeneficiaryProfile.objects.create(
                    user=user,
                    organization=org,
                    legal_name=form.cleaned_data["legal_name"],
                    matric_number=form.cleaned_data.get("matric_number", ""),
                    institution=form.cleaned_data.get("institution", ""),
                    course=form.cleaned_data.get("course", ""),
                    level=form.cleaned_data.get("level", ""),
                    national_id_last4=national_id[-4:],
                    national_id_hash=(
                        hmac.new(
                            settings.SECRET_KEY.encode(),
                            national_id.encode(),
                            hashlib.sha256,
                        ).hexdigest()
                        if national_id
                        else ""
                    ),
                    wallet=wallet,
                )
                award_letter = form.cleaned_data["award_letter"]
                digest = hashlib.sha256()
                for chunk in award_letter.chunks():
                    digest.update(chunk)
                award_letter.seek(0)
                EvidenceFile.objects.create(
                    profile=profile,
                    kind="AWARD_LETTER",
                    file=award_letter,
                    content_type=award_letter.content_type,
                    size_bytes=award_letter.size,
                    sha256=digest.hexdigest(),
                )
                write_audit(
                    request,
                    "APPLICATION_SUBMITTED",
                    profile,
                    after={"status": profile.status},
                )
                login(request, user)
            get_notifier().send_email(
                org.admin,
                "A new scholarship application was submitted",
                f"{profile.legal_name} submitted an application for {org.name}.",
            )
            return redirect("me_dashboard")
    return render(request, "public/apply.html", {"org": org, "portal_config": portal_config, "form": form})


@login_required
@require_http_methods(["GET", "POST"])
def reupload_award_letter(request):
    profile = get_object_or_404(
        BeneficiaryProfile.objects.select_related("organization"),
        user=request.user,
        status="NEEDS_REUPLOAD",
    )
    form = AwardLetterUploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        upload = form.cleaned_data["award_letter"]
        digest = hashlib.sha256()
        for chunk in upload.chunks():
            digest.update(chunk)
        upload.seek(0)
        previous_note = profile.review_note
        with transaction.atomic():
            profile = BeneficiaryProfile.objects.select_for_update().get(
                id=profile.id,
                status="NEEDS_REUPLOAD",
            )
            EvidenceFile.objects.filter(
                profile=profile,
                kind="AWARD_LETTER",
                is_current=True,
            ).update(is_current=False)
            EvidenceFile.objects.create(
                profile=profile,
                kind="AWARD_LETTER",
                file=upload,
                content_type=upload.content_type,
                size_bytes=upload.size,
                sha256=digest.hexdigest(),
            )
            profile.status = "APPLIED"
            profile.review_note = ""
            profile.reviewed_by = None
            profile.save(update_fields=["status", "review_note", "reviewed_by", "updated_at"])
            write_audit(
                request,
                "EVIDENCE_RESUBMITTED",
                profile,
                before={"status": "NEEDS_REUPLOAD", "review_note": previous_note},
                after={"status": profile.status, "evidence_kind": "AWARD_LETTER"},
            )
        get_notifier().send_email(
            profile.organization.admin,
            "A scholarship application was resubmitted",
            f"{profile.legal_name} uploaded a replacement award letter.",
        )
        return redirect("me_dashboard")
    return render(request, "me/reupload.html", {"profile": profile, "form": form})


@login_required
def dashboard(request):
    profile = BeneficiaryProfile.objects.filter(user=request.user).first()
    context = _dashboard_context(profile)
    return render(request, "me/dashboard.html", context)


@login_required
def tranche_fragment(request):
    if not request.headers.get("HX-Request"):
        return redirect("me_dashboard")
    profile = BeneficiaryProfile.objects.filter(user=request.user).first()
    context = _dashboard_context(profile)
    return render(request, "fragments/tranche_list.html", context)


@login_required
def tranche_detail(request, tranche_id):
    profile = get_object_or_404(BeneficiaryProfile, user=request.user)
    tranche = get_object_or_404(
        Tranche.objects.select_related("schedule__organization", "lock_tx", "release_tx"),
        id=tranche_id,
        profile=profile,
    )
    return render(request, "me/tranche_detail.html", {"tranche": tranche})


@login_required
def notifications(request):
    return render(
        request,
        "me/notifications.html",
        {"notifications": NotificationLog.objects.filter(user=request.user).order_by("-created_at")},
    )


def _dashboard_context(profile):
    if not profile:
        return {
            "profile": None,
            "tranches": [],
            "allocated_total": Decimal(0),
            "locked_total": Decimal(0),
            "ready_total": Decimal(0),
            "paid_out_total": Decimal(0),
        }
    from apps.disbursements.models import Tranche

    tranches = list(
        Tranche.objects.filter(profile=profile).select_related("release_tx", "lock_tx").order_by("unlock_at")
    )
    for tranche in tranches:
        on_chain_tx = tranche.release_tx if tranche.status == "CLAIMED_TO_BANK" else None
        on_chain_tx = on_chain_tx or tranche.lock_tx
        tranche.on_chain_tx = on_chain_tx
        tranche.on_chain_tx_url = settings.EXPLORER_TX_URL.format(hash=on_chain_tx.hash) if on_chain_tx else None
    allocated_total = sum((item.usdt_locked for item in tranches), Decimal(0))
    locked_total = sum(
        (item.usdt_locked for item in tranches if item.status in {"PENDING_LOCK", "LOCKED", "UNLOCKED_CONVERTING"}),
        Decimal(0),
    )
    ready_total = sum(
        (item.ngn_credited for item in tranches if item.status == "READY_TO_CLAIM"),
        Decimal(0),
    )
    paid_out_total = sum(
        (payout.amount_ngn for payout in Payout.objects.filter(profile=profile, status="SUCCESS")),
        Decimal(0),
    )
    return {
        "profile": profile,
        "tranches": tranches,
        "allocated_total": allocated_total,
        "locked_total": locked_total,
        "ready_total": ready_total,
        "paid_out_total": paid_out_total,
    }


@login_required
def evidence_download(request, evidence_id):
    evidence = get_object_or_404(
        EvidenceFile.objects.select_related("profile", "profile__organization"),
        id=evidence_id,
    )
    is_owner = evidence.profile.user_id == request.user.id
    is_org_admin = evidence.profile.organization.admin_id == request.user.id
    if not (is_owner or is_org_admin or request.user.role == "PLATFORM_ADMIN"):
        return render(request, "errors/404.html", status=404)
    return FileResponse(evidence.file.open("rb"), content_type=evidence.content_type)


@login_required
def kyb_document_download(request, kyb_id):
    kyb = get_object_or_404(
        OrganizationKyb.objects.select_related("organization"),
        id=kyb_id,
    )
    if request.user.role != "PLATFORM_ADMIN" and kyb.organization.admin_id != request.user.id:
        return render(request, "errors/404.html", status=404)
    return FileResponse(kyb.document.open("rb"), content_type="application/octet-stream")


@login_required
def ben_tranche_detail(request, tranche_id):
    from apps.disbursements.models import Tranche

    profile = BeneficiaryProfile.objects.filter(user=request.user).first()
    if not profile:
        return render(request, "errors/404.html", status=404)
    tranche = get_object_or_404(Tranche, id=tranche_id, profile=profile)
    return render(request, "me/tranche_detail.html", {"tranche": tranche})


@login_required
def ben_notifications(request):
    from apps.core.models import NotificationLog

    notifications = NotificationLog.objects.filter(user=request.user).order_by("-created_at")[:50]
    return render(request, "me/notifications.html", {"notifications": notifications})


@login_required
def ben_notifications_mark_all_read(request):
    if request.method != "POST":
        return render(request, "errors/404.html", status=404)
    return redirect("ben_notifications")
