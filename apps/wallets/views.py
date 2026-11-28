
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.audit.services import write_audit
from apps.beneficiaries.models import BeneficiaryProfile
from apps.organizations.models import Organization
from apps.wallets.models import Wallet
from apps.wallets.services import retry_wallet_setup


@login_required
@require_POST
def retry_my_wallet(request):
    if request.user.role == "BENEFICIARY":
        profile = BeneficiaryProfile.objects.filter(user=request.user).first()
        if not profile or not profile.wallet_id:
            return render(request, "errors/404.html", status=404)
        wallet = profile.wallet
        destination = "me_dashboard"
    elif request.user.role == "ORG_ADMIN":
        organization = Organization.objects.filter(admin=request.user).first()
        if not organization or not organization.treasury_wallet_id:
            return render(request, "errors/404.html", status=404)
        wallet = organization.treasury_wallet
        destination = "org_vault"
    else:
        return HttpResponseForbidden()

    wallet = get_object_or_404(Wallet, id=wallet.id)
    wallet = retry_wallet_setup(wallet)
    write_audit(
        request,
        "WALLET_SETUP_RETRIED",
        wallet,
        after={"status": wallet.status},
    )
    return redirect(destination)
