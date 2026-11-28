from django import forms
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from apps.accounts.models import User


class SignupOrgForm(forms.ModelForm):
    password = forms.CharField(widget=forms.PasswordInput)
    organization_name = forms.CharField(max_length=160)
    organization_type = forms.ChoiceField(choices=[("SCHOLARSHIP_BOARD","Scholarship board"),("CORPORATE","Corporate"),("FAMILY","Family")])

    class Meta:
        model = User
        fields = ["full_name", "email", "phone", "password"]

    def clean_email(self):
        return User.objects.normalize_email(self.cleaned_data["email"])

    def clean_password(self):
        password = self.cleaned_data["password"]
        validate_password(password, self.instance)
        return password
