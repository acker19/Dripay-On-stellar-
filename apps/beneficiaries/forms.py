import re
from pathlib import Path

from django import forms
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from apps.accounts.models import User

PORTAL_FIELDS = {
    "matric_number": "Matric number",
    "institution": "Institution",
    "national_id": "National ID (11 digits)",
    "course": "Course",
    "level": "Level",
}
ALLOWED_UPLOADS = {
    ".pdf": ("application/pdf", (b"%PDF-",)),
    ".png": ("image/png", (b"\x89PNG\r\n\x1a\n",)),
    ".jpg": ("image/jpeg", (b"\xff\xd8\xff",)),
    ".jpeg": ("image/jpeg", (b"\xff\xd8\xff",)),
}


def validate_award_letter(upload):
    if upload.size > 5 * 1024 * 1024:
        raise ValidationError("The award letter must be no larger than 5 MB.")
    extension = Path(upload.name).suffix.lower()
    allowed = ALLOWED_UPLOADS.get(extension)
    if not allowed or upload.content_type != allowed[0]:
        raise ValidationError("Upload a PDF, PNG, or JPG file.")
    upload.seek(0)
    header = upload.read(16)
    upload.seek(0)
    if not any(header.startswith(magic) for magic in allowed[1]):
        raise ValidationError("The uploaded file contents do not match its file type.")
    return upload


class BeneficiaryApplicationForm(forms.Form):
    legal_name = forms.CharField(max_length=160, label="Full legal name")
    email = forms.EmailField()
    phone = forms.CharField(max_length=32, required=False)
    password = forms.CharField(widget=forms.PasswordInput)
    award_letter = forms.FileField(label="Upload award letter")

    def __init__(self, *args, portal_config, **kwargs):
        super().__init__(*args, **kwargs)
        self.portal_config = portal_config
        for field_name, label in PORTAL_FIELDS.items():
            self.fields[field_name] = forms.CharField(
                label=label,
                required=field_name in portal_config.required_fields,
            )
        self.order_fields(
            [
                "legal_name",
                "email",
                "phone",
                "password",
                *PORTAL_FIELDS,
                "award_letter",
            ]
        )

    def clean_password(self):
        password = self.cleaned_data["password"]
        validate_password(password)
        return password

    def clean_email(self):
        email = User.objects.normalize_email(self.cleaned_data["email"])
        if User.objects.filter(email__iexact=email).exists():
            raise ValidationError("An account already exists for this email.")
        return email

    def clean_national_id(self):
        number = self.cleaned_data.get("national_id", "")
        if not number and "national_id" not in self.portal_config.required_fields:
            return ""
        if not re.fullmatch(r"\d{11}", number):
            raise ValidationError("Enter an 11-digit National ID.")
        return number

    def clean_award_letter(self):
        return validate_award_letter(self.cleaned_data["award_letter"])


class AwardLetterUploadForm(forms.Form):
    award_letter = forms.FileField(label="Upload a replacement award letter")

    def clean_award_letter(self):
        return validate_award_letter(self.cleaned_data["award_letter"])
