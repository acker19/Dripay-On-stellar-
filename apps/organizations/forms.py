from pathlib import Path

from django import forms
from django.core.exceptions import ValidationError

from apps.organizations.models import OrganizationKyb, PortalConfig


class OrganizationKybForm(forms.ModelForm):
    class Meta:
        model = OrganizationKyb
        fields = [
            "registration_number",
            "tax_id",
            "signatory_name",
            "signatory_email",
            "signatory_phone",
            "document",
        ]

    def clean_document(self):
        document = self.cleaned_data["document"]
        allowed_types = {
            ".pdf": ("application/pdf", b"%PDF-"),
            ".png": ("image/png", b"\x89PNG\r\n\x1a\n"),
            ".jpg": ("image/jpeg", b"\xff\xd8\xff"),
            ".jpeg": ("image/jpeg", b"\xff\xd8\xff"),
        }
        file_type = allowed_types.get(Path(document.name).suffix.lower())
        if document.size > 5 * 1024 * 1024 or not file_type or document.content_type != file_type[0]:
            raise ValidationError("Upload a PDF, PNG, or JPG document up to 5 MB.")
        document.seek(0)
        if not document.read(16).startswith(file_type[1]):
            raise ValidationError("The uploaded file contents do not match its file type.")
        document.seek(0)
        return document


class PortalConfigForm(forms.ModelForm):
    required_fields = forms.MultipleChoiceField(
        choices=[
            ("matric_number", "Matric number"),
            ("institution", "Institution"),
            ("national_id", "National ID"),
            ("course", "Course"),
            ("level", "Level"),
        ],
        required=False,
    )

    class Meta:
        model = PortalConfig
        fields = ["required_fields", "welcome_text", "is_accepting_applications"]
