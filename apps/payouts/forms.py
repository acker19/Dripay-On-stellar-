import re
import uuid

from django import forms
from django.core.exceptions import ValidationError

from apps.beneficiaries.models import BankAccount

MOCK_BANKS = [
    ("999", "Mock Bank"),
    ("998", "Demo Bank"),
    ("997", "Scholarship Test Bank"),
]


class BankAccountForm(forms.Form):
    bank_code = forms.ChoiceField(choices=[(code, name) for code, name in MOCK_BANKS])
    account_number = forms.CharField(max_length=10, min_length=10)

    def clean_account_number(self):
        account_number = self.cleaned_data["account_number"]
        if not re.fullmatch(r"\d{10}", account_number):
            raise ValidationError("Enter a 10-digit bank account number.")
        return account_number


class ClaimForm(forms.Form):
    bank_account = forms.ModelChoiceField(queryset=BankAccount.objects.none())
    request_key = forms.UUIDField(widget=forms.HiddenInput, initial=uuid.uuid4)

    def __init__(self, *args, profile, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["bank_account"].queryset = BankAccount.objects.filter(profile=profile, verified_at__isnull=False)
