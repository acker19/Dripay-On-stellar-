from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django_ratelimit.decorators import ratelimit

from apps.beneficiaries.models import BankAccount, BeneficiaryProfile
from apps.core.money import round_money
from apps.disbursements.models import Tranche
from apps.payouts.forms import BankAccountForm, ClaimForm
from apps.payouts.models import Payout
from apps.payouts.services import add_bank_account, create_payout


@login_required
@ratelimit(key="user_or_ip", rate="10/h", block=True)
def bank_accounts(request):
    profile = BeneficiaryProfile.objects.filter(user=request.user).first()
    if not profile:
        return render(request, "errors/404.html", status=404)
    form = BankAccountForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            add_bank_account(
                profile,
                form.cleaned_data["bank_code"],
                form.cleaned_data["account_number"],
            )
        except ValueError as exc:
            form.add_error(None, str(exc))
        else:
            return redirect("bank_accounts")
    accounts = BankAccount.objects.filter(profile=profile).order_by("-is_default", "-created_at")
    return render(request, "me/bank.html", {"form": form, "accounts": accounts})


@login_required
@ratelimit(key="user_or_ip", rate="10/h", block=True)
def claim(request):
    profile = BeneficiaryProfile.objects.filter(user=request.user).first()
    if not profile:
        return render(request, "errors/404.html", status=404)
    tranches = Tranche.objects.filter(profile=profile, status="READY_TO_CLAIM").select_related(
        "fx_quote",
        "release_tx",
    )
    accounts = BankAccount.objects.filter(profile=profile, verified_at__isnull=False)
    form = ClaimForm(request.POST or None, profile=profile)
    total = sum((round_money(item.ngn_credited) for item in tranches), Decimal(0))
    if request.method == "POST" and form.is_valid():
        try:
            create_payout(
                profile,
                form.cleaned_data["bank_account"],
                form.cleaned_data["request_key"],
                request,
            )
        except ValueError as exc:
            form.add_error(None, str(exc))
        else:
            return redirect("payout_history")
    return render(
        request,
        "me/claim.html",
        {
            "tranches": tranches,
            "accounts": accounts,
            "form": form,
            "total": total,
        },
    )


@login_required
def payout_history(request):
    profile = BeneficiaryProfile.objects.filter(user=request.user).first()
    if not profile:
        return render(request, "errors/404.html", status=404)
    payouts = Payout.objects.filter(profile=profile).select_related("bank_account").order_by("-created_at")
    return render(request, "me/payouts.html", {"payouts": payouts})


@login_required
def payout_receipt(request, payout_id):
    profile = BeneficiaryProfile.objects.filter(user=request.user).first()
    if not profile:
        return render(request, "errors/404.html", status=404)
    payout = get_object_or_404(Payout, id=payout_id, profile=profile)
    if not payout.receipt_pdf:
        return render(request, "errors/404.html", status=404)
    return FileResponse(payout.receipt_pdf.open("rb"), content_type="application/pdf")


@login_required
def ben_bank_account_delete(request, account_id):
    profile = BeneficiaryProfile.objects.filter(user=request.user).first()
    if not profile or request.method != "POST":
        return render(request, "errors/404.html", status=404)
    account = get_object_or_404(BankAccount, id=account_id, profile=profile)
    from django.db.models import ProtectedError

    try:
        account.delete()
    except ProtectedError:
        pass
    return redirect("bank_accounts")


@login_required
def ben_bank_verify(request):
    profile = BeneficiaryProfile.objects.filter(user=request.user).first()
    if not profile or request.method != "POST":
        return render(request, "errors/404.html", status=404)
    from apps.integrations.providers import get_payout_provider

    bank_code = request.POST.get("bank_code", "").strip()
    account_number = request.POST.get("account_number", "").strip()
    account_name = ""
    error = ""
    try:
        account_name = get_payout_provider().name_enquiry(bank_code, account_number, profile.legal_name)
    except (ValueError, RuntimeError) as exc:
        error = str(exc)
    return render(
        request,
        "fragments/bank_verification.html",
        {"account_name": account_name, "error": error},
    )
