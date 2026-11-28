import uuid
from datetime import timedelta
from decimal import Decimal

from django import forms
from django.conf import settings
from django.utils import timezone

from apps.beneficiaries.models import BeneficiaryProfile


class ScheduleCreateForm(forms.Form):
    request_key = forms.UUIDField(widget=forms.HiddenInput)
    profiles = forms.ModelMultipleChoiceField(
        queryset=BeneficiaryProfile.objects.none(),
        widget=forms.CheckboxSelectMultiple,
        label="Approved beneficiaries",
    )
    mode = forms.ChoiceField(choices=[("ONE_TIME", "One-time"), ("RECURRING", "Recurring")])
    denomination = forms.ChoiceField(
        choices=[
            ("NGN_EQUIVALENT", "Naira equivalent"),
            ("FIXED_USDT", "Fixed USDT"),
        ]
    )
    amount = forms.DecimalField(max_digits=18, decimal_places=7, min_value=Decimal("0.0000001"))
    frequency = forms.ChoiceField(choices=[])
    cycles = forms.IntegerField(min_value=1, max_value=24, initial=1)
    start_at = forms.DateTimeField(
        input_formats=["%Y-%m-%dT%H:%M"],
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
    )
    note = forms.CharField(max_length=80, required=False)

    def __init__(self, *args, organization, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        self.fields["profiles"].queryset = BeneficiaryProfile.objects.filter(
            organization=organization,
            status="APPROVED",
            wallet__status="TRUSTLINE_READY",
        ).select_related("user", "wallet")
        frequencies = [
            ("WEEKLY", "Weekly"),
            ("MONTHLY", "Monthly"),
            ("QUARTERLY", "Quarterly"),
        ]
        if settings.DEMO_MODE:
            frequencies.append(("DEMO_MINUTE", "Every minute (demo)"))
        self.fields["frequency"].choices = frequencies
        if not self.is_bound and not self.initial.get("request_key"):
            self.initial["request_key"] = uuid.uuid4()

    def clean_start_at(self):
        start_at = self.cleaned_data["start_at"]
        if start_at < timezone.now() + timedelta(seconds=30):
            raise forms.ValidationError("Choose a start time at least 30 seconds in the future.")
        return start_at

    def clean(self):
        cleaned = super().clean()
        amount = cleaned.get("amount")
        if (
            amount is not None
            and cleaned.get("denomination") == "NGN_EQUIVALENT"
            and amount.quantize(Decimal("0.01")) != amount
        ):
            self.add_error("amount", "Naira amounts must have no more than 2 decimal places.")
        if cleaned.get("mode") == "ONE_TIME":
            cleaned["cycles"] = 1
        elif cleaned.get("frequency") == "DEMO_MINUTE" and not settings.DEMO_MODE:
            self.add_error("frequency", "Minute schedules are available only in demo mode.")
        return cleaned
