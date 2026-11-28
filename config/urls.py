"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.conf import settings
from django.contrib import admin
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import path

from apps.accounts.views import DripayLoginView, DripayLogoutView, signup_org
from apps.beneficiaries import views as ben_views
from apps.core import views as core_views
from apps.disbursements import views as schedule_views
from apps.organizations import views as org_views
from apps.payouts import views as payout_views
from apps.wallets import views as wallet_views


def landing(request):
    from apps.accounts.views import role_dashboard_url
    from apps.organizations.models import Organization

    dashboard_url = role_dashboard_url(request.user) if request.user.is_authenticated else ""
    demo_apply_slug = None
    if settings.DEMO_MODE:
        demo_org = (
            Organization.objects.filter(kyb_status="VERIFIED", portalconfig__is_accepting_applications=True)
            .order_by("created_at")
            .first()
        )
        if demo_org:
            demo_apply_slug = demo_org.slug
    return render(
        request,
        "public/landing.html",
        {"dashboard_url": dashboard_url, "demo_apply_slug": demo_apply_slug},
    )


def health(request):
    return JsonResponse(
        {
            "status": "ok",
            "network": settings.STELLAR_NETWORK,
            "gateway": "simulated" if settings.DEMO_MODE else "testnet",
        }
    )


urlpatterns = [
    path("admin/", admin.site.urls),
    path("", landing, name="landing"),
    path("healthz", health),
    path("platform/orgs/", core_views.platform_organizations, name="platform_organizations"),
    path("platform/health/", core_views.platform_health, name="platform_health"),
    path("platform/demo/", core_views.platform_demo, name="platform_demo"),
    path("dev/outbox/", core_views.dev_outbox, name="dev_outbox"),
    path("webhooks/deposits/mock/", org_views.mock_deposit_webhook, name="mock_deposit_webhook"),
    path("login/", DripayLoginView.as_view(), name="login"),
    path("logout/", DripayLogoutView.as_view(), name="logout"),
    path("signup/org/", signup_org, name="signup_org"),
    path("org/", org_views.org_home, name="org_home"),
    path("org/vault/", org_views.org_vault, name="org_vault"),
    path("org/vault/simulate/", org_views.org_vault_simulate, name="org_vault_simulate"),
    path("org/ledger/", org_views.org_ledger, name="org_ledger"),
    path("org/ledger/export/", org_views.org_ledger_export, name="org_ledger_export"),
    path("org/deposits/<uuid:deposit_id>/receipt/", org_views.org_deposit_receipt, name="org_deposit_receipt"),
    path("org/beneficiaries/", org_views.org_beneficiaries, name="org_beneficiaries"),
    path("org/applications/", org_views.applications, name="applications"),
    path("org/applications/<uuid:profile_id>/drawer/", org_views.org_application_drawer, name="org_application_drawer"),
    path("org/applications/<uuid:profile_id>/approve/", org_views.org_application_approve, name="org_application_approve"),
    path("org/applications/<uuid:profile_id>/request-changes/", org_views.org_application_request_changes, name="org_application_request_changes"),
    path("org/schedules/", org_views.org_schedules, name="org_schedules"),
    path("org/kyb/", org_views.org_kyb, name="org_kyb"),
    path("org/portal/", org_views.org_portal, name="org_portal"),
    path("platform/kyb/", org_views.platform_kyb, name="platform_kyb"),
    path("org/schedules/new/", schedule_views.new_schedule, name="new_schedule"),
    path("org/schedules/<uuid:schedule_id>/", schedule_views.schedule_detail, name="schedule_detail"),
    path("org/schedules/<uuid:schedule_id>/retry/", schedule_views.org_schedule_retry, name="org_schedule_retry"),
    path("org/tranches/<uuid:tranche_id>/clawback/", schedule_views.org_clawback_modal, name="org_clawback_modal"),
    path("org/tranches/<uuid:tranche_id>/clawback/confirm/", schedule_views.org_clawback_confirm, name="org_clawback_confirm"),
    path("org/tranches/<uuid:tranche_id>/release-now/", schedule_views.org_tranche_release_now, name="org_tranche_release_now"),
    path("org/tranches/<uuid:tranche_id>/retry/", schedule_views.org_tranche_retry, name="org_tranche_retry"),
    path("apply/<slug:slug>/", ben_views.apply, name="apply"),
    path("me/reupload/", ben_views.reupload_award_letter, name="reupload_award_letter"),
    path("evidence/<uuid:evidence_id>/", ben_views.evidence_download, name="evidence_download"),
    path("kyb-documents/<uuid:kyb_id>/", ben_views.kyb_document_download, name="kyb_document_download"),
    path("me/", ben_views.dashboard, name="me_dashboard"),
    path("me/tranches/<uuid:tranche_id>/", ben_views.tranche_detail, name="tranche_detail"),
    path("me/notifications/", ben_views.notifications, name="notifications"),
    path("me/wallet/retry/", wallet_views.retry_my_wallet, name="retry_my_wallet"),
    path("me/fragments/tranches/", ben_views.tranche_fragment, name="tranche_fragment"),
    path("me/claim/", payout_views.claim, name="claim"),
    path("me/bank/", payout_views.bank_accounts, name="bank_accounts"),
    path("me/bank/verify/", payout_views.ben_bank_verify, name="ben_bank_verify"),
    path("me/bank/<uuid:account_id>/delete/", payout_views.ben_bank_account_delete, name="ben_bank_account_delete"),
    path("me/tranches/<uuid:tranche_id>/", ben_views.ben_tranche_detail, name="ben_tranche_detail"),
    path("me/notifications/", ben_views.ben_notifications, name="ben_notifications"),
    path("me/notifications/mark-all-read/", ben_views.ben_notifications_mark_all_read, name="ben_notifications_mark_all_read"),
    path("me/payouts/", payout_views.payout_history, name="payout_history"),
    path("me/payouts/<uuid:payout_id>/receipt/", payout_views.payout_receipt, name="payout_receipt"),
    path("verify/<uuid:tranche_id>/", schedule_views.public_verify, name="public_verify"),
]


def custom_404(request, exception):
    return render(request, "errors/404.html", status=404)


def custom_500(request):
    return render(request, "errors/500.html", status=500)


handler404 = "config.urls.custom_404"
handler500 = "config.urls.custom_500"
