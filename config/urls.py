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
    return render(request, "landing.html")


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
    path("org/ledger/", org_views.org_ledger, name="org_ledger"),
    path("org/fragments/ledger/", org_views.org_ledger_fragment, name="org_ledger_fragment"),
    path("org/beneficiaries/", org_views.org_beneficiaries, name="org_beneficiaries"),
    path("org/applications/", org_views.applications, name="applications"),
    path("org/schedules/", org_views.org_schedules, name="org_schedules"),
    path("org/kyb/", org_views.org_kyb, name="org_kyb"),
    path("org/portal/", org_views.org_portal, name="org_portal"),
    path("platform/kyb/", org_views.platform_kyb, name="platform_kyb"),
    path("org/schedules/new/", schedule_views.new_schedule, name="new_schedule"),
    path("org/schedules/<uuid:schedule_id>/", schedule_views.schedule_detail, name="schedule_detail"),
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
    path("me/payouts/", payout_views.payout_history, name="payout_history"),
    path("me/payouts/<uuid:payout_id>/receipt/", payout_views.payout_receipt, name="payout_receipt"),
    path("verify/<uuid:tranche_id>/", schedule_views.public_verify, name="public_verify"),
]
