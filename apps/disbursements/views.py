from decimal import Decimal

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render

from apps.audit.services import write_audit
from apps.disbursements.forms import ScheduleCreateForm
from apps.disbursements.models import Schedule, ScheduleBeneficiary, Tranche
from apps.disbursements.planner import calculate_locked_usdt, plan_unlock_times
from apps.disbursements.services import (
    clawback_tranche,
    early_release_demo,
    lock_pending_tranches,
    reclaim_stale_tranche,
    retry_schedule_locks,
)
from apps.integrations.providers import get_fx_provider
from apps.organizations.models import Organization


def org_for(user):
    return Organization.objects.filter(admin=user).first()

@login_required
def new_schedule(request):
    org = org_for(request.user)
    if not org:
        return render(request,"errors/404.html",status=404)
    if org.kyb_status != "VERIFIED" or not org.treasury_wallet:
        return render(
            request,
            "org/schedule_wizard.html",
            {"form": ScheduleCreateForm(organization=org), "error": "Complete organisation verification and wallet setup before creating a schedule."},
            status=400,
        )
    form = ScheduleCreateForm(request.POST or None, organization=org)
    if request.method == "POST" and form.is_valid():
        request_key = str(form.cleaned_data["request_key"])
        existing = Schedule.objects.filter(idempotency_key=request_key).first()
        if existing:
            return redirect("schedule_detail", schedule_id=existing.id)
        quote = get_fx_provider().get_quote()
        buffer = Decimal(str(settings.FX_BUFFER_PCT))
        unlock_times = plan_unlock_times(
            form.cleaned_data["start_at"],
            form.cleaned_data["mode"],
            form.cleaned_data["frequency"],
            form.cleaned_data["cycles"],
        )
        schedule, created = Schedule.objects.get_or_create(
            idempotency_key=request_key,
            defaults={
                "organization": org,
                "mode": form.cleaned_data["mode"],
                "denomination": form.cleaned_data["denomination"],
                "amount_per_tranche": form.cleaned_data["amount"],
                "frequency": form.cleaned_data["frequency"],
                "start_at": form.cleaned_data["start_at"],
                "cycles": len(unlock_times),
                "note": form.cleaned_data["note"],
                "status": "LOCKING",
                "created_by": request.user,
                "fx_buffer_pct": buffer,
            },
        )
        if not created:
            return redirect("schedule_detail", schedule_id=schedule.id)
        selected = list(form.cleaned_data["profiles"])
        ScheduleBeneficiary.objects.bulk_create(
            [ScheduleBeneficiary(schedule=schedule, profile=profile) for profile in selected]
        )
        for profile in selected:
            for index, unlock_at in enumerate(unlock_times):
                usdt, ngn_target = calculate_locked_usdt(
                    schedule.denomination,
                    schedule.amount_per_tranche,
                    quote.rate_ngn_per_usdt,
                    buffer,
                )
                Tranche.objects.create(
                    schedule=schedule,
                    profile=profile,
                    index=index,
                    unlock_at=unlock_at,
                    ngn_target=ngn_target,
                    usdt_locked=usdt,
                    idempotency_key=f"{org.id}:{schedule.id}:{profile.id}:{index}",
                    fx_quote=quote,
                )
        write_audit(
            request,
            "SCHEDULE_CREATED",
            schedule,
            after={"status": schedule.status, "tranche_count": len(selected) * len(unlock_times)},
        )
        success, error = lock_pending_tranches(schedule, request)
        if not success:
            request.session["schedule_error"] = error
        return redirect("schedule_detail",schedule_id=schedule.id)
    return render(request, "org/schedule_wizard.html", {"form": form})

@login_required
def schedule_detail(request, schedule_id):
    org=org_for(request.user)
    schedule=get_object_or_404(Schedule,id=schedule_id,organization=org)
    tranches=Tranche.objects.filter(schedule=schedule).select_related("profile")
    error = request.session.pop("schedule_error", "")
    if request.method == "POST" and request.POST.get("action") == "retry_locks":
        success, error = retry_schedule_locks(schedule, request)
        if not success:
            request.session["schedule_error"] = error
        return redirect("schedule_detail", schedule_id=schedule.id)
    if request.method == "POST":
        action = request.POST.get("action")
        tranche_id = request.POST.get("tranche")
        try:
            if action == "release_now" and settings.DEMO_MODE:
                early_release_demo(schedule, tranche_id, request)
                request.session["schedule_notice"] = (
                    "Demo shortcut used. Stellar enforces unlock times in production."
                )
            elif action == "clawback":
                clawback_tranche(schedule, tranche_id, request.POST.get("reason", ""), request)
                request.session["schedule_notice"] = "Tranche clawed back to the treasury."
            elif action == "reclaim":
                reclaim_stale_tranche(schedule, tranche_id, request)
                request.session["schedule_notice"] = "Stale claimable balance reclaimed."
            elif action == "release_now":
                return render(request, "errors/404.html", status=404)
        except Tranche.DoesNotExist:
            return render(request, "errors/404.html", status=404)
        except ValueError as exc:
            request.session["schedule_error"] = str(exc)
        return redirect("schedule_detail",schedule_id=schedule.id)
    return render(
        request,
        "org/schedule_detail.html",
        {
            "schedule": schedule,
            "tranches": tranches,
            "error": error,
            "demo_mode": settings.DEMO_MODE,
            "notice": request.session.pop("schedule_notice", ""),
        },
    )

def public_verify(request,tranche_id):
    tranche=get_object_or_404(Tranche,id=tranche_id)
    return render(request,"public/verify_tranche.html",{"tranche":tranche})


@login_required
def org_clawback_modal(request, tranche_id):
    org = org_for(request.user)
    if not org:
        return render(request, "errors/404.html", status=404)
    tranche = get_object_or_404(Tranche, id=tranche_id, schedule__organization=org)
    return render(request, "org/modals/clawback.html", {"t": tranche})


@login_required
def org_clawback_confirm(request, tranche_id):
    org = org_for(request.user)
    if not org or request.method != "POST":
        return render(request, "errors/404.html", status=404)
    tranche = get_object_or_404(Tranche, id=tranche_id, schedule__organization=org)
    try:
        clawback_tranche(tranche.schedule, tranche.id, request.POST.get("reason", ""), request)
        request.session["schedule_notice"] = "Tranche clawed back to the treasury."
    except Tranche.DoesNotExist:
        return render(request, "errors/404.html", status=404)
    except ValueError as exc:
        request.session["schedule_error"] = str(exc)
    return redirect("schedule_detail", schedule_id=tranche.schedule_id)


@login_required
def org_tranche_release_now(request, tranche_id):
    org = org_for(request.user)
    if not org or not settings.DEMO_MODE or request.method != "POST":
        return render(request, "errors/404.html", status=404)
    tranche = get_object_or_404(Tranche, id=tranche_id, schedule__organization=org)
    try:
        early_release_demo(tranche.schedule, tranche.id, request)
        request.session["schedule_notice"] = "Demo shortcut used. Stellar enforces unlock times in production."
    except Tranche.DoesNotExist:
        return render(request, "errors/404.html", status=404)
    except ValueError as exc:
        request.session["schedule_error"] = str(exc)
    return redirect("schedule_detail", schedule_id=tranche.schedule_id)


@login_required
def org_tranche_retry(request, tranche_id):
    org = org_for(request.user)
    if not org or request.method != "POST":
        return render(request, "errors/404.html", status=404)
    tranche = get_object_or_404(Tranche, id=tranche_id, schedule__organization=org)
    success, error = retry_schedule_locks(tranche.schedule, request)
    if not success:
        request.session["schedule_error"] = error
    return redirect("schedule_detail", schedule_id=tranche.schedule_id)


@login_required
def org_schedule_retry(request, schedule_id):
    org = org_for(request.user)
    if not org or request.method != "POST":
        return render(request, "errors/404.html", status=404)
    schedule = get_object_or_404(Schedule, id=schedule_id, organization=org)
    try:
        success, error = retry_schedule_locks(schedule, request)
        if not success:
            request.session["schedule_error"] = error
    except ValueError as exc:
        request.session["schedule_error"] = str(exc)
    return redirect("schedule_detail", schedule_id=schedule.id)
