import hashlib
from io import BytesIO

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from reportlab.pdfgen import canvas

from apps.accounts.models import User
from apps.beneficiaries.models import BankAccount, BeneficiaryProfile, EvidenceFile
from apps.organizations.models import Organization, PortalConfig
from apps.treasury.services import process_mock_deposit
from apps.wallets.services import provision_organization_wallet, provision_wallet


def _wallet_secret_is_decryptable(wallet):
    if not wallet or not wallet.secret_ciphertext:
        return False
    try:
        wallet.get_secret()
    except ValueError:
        return False
    return True


class Command(BaseCommand):
    help = "Seed demo users and approved students"

    def handle(self, *args, **options):
        if not settings.DEMO_MODE:
            raise RuntimeError("seed_demo is available only when DEMO_MODE=true.")
        admin, _ = User.objects.get_or_create(
            email="platform@dripay.demo", defaults={"full_name": "Dripay Platform", "role": "PLATFORM_ADMIN"}
        )
        admin.set_password("Dripay123!")
        admin.is_staff = True
        admin.is_superuser = True
        admin.save()
        org_admin, _ = User.objects.get_or_create(
            email="org@dripay.demo", defaults={"full_name": "Scholarship Admin", "role": "ORG_ADMIN"}
        )
        org_admin.set_password("Dripay123!")
        org_admin.save()
        org, _ = Organization.objects.get_or_create(
            slug="demo-scholars",
            defaults={
                "name": "Demo Scholars Foundation",
                "type": "SCHOLARSHIP_BOARD",
                "kyb_status": "VERIFIED",
                "admin": org_admin,
            },
        )
        if org.admin_id != org_admin.id:
            org.admin = org_admin
            org.kyb_status = "VERIFIED"
            org.save()
        if not _wallet_secret_is_decryptable(org.treasury_wallet):
            org.treasury_wallet = None
            org.save(update_fields=["treasury_wallet", "updated_at"])
        provision_organization_wallet(org)
        PortalConfig.objects.get_or_create(
            organization=org,
            defaults={
                "required_fields": ["matric_number", "institution", "national_id"],
                "welcome_text": "Welcome to the Demo Scholars Foundation.",
            },
        )
        for i in range(1, 6):
            email = f"student{i}@dripay.demo"
            user, _ = User.objects.get_or_create(
                email=email, defaults={"full_name": f"Demo Student {i}", "role": "BENEFICIARY"}
            )
            user.set_password("Dripay123!")
            user.save()
            profile = BeneficiaryProfile.objects.filter(user=user).first()
            if not profile:
                profile = BeneficiaryProfile.objects.create(
                    user=user,
                    organization=org,
                    legal_name=f"Demo Student {i}",
                    matric_number=f"MAT-{i:04d}",
                    institution="Lagos State University",
                    course="Computer Science",
                    level="400",
                    national_id_last4=f"{i:04d}",
                    status="APPROVED",
                )
            if not _wallet_secret_is_decryptable(profile.wallet):
                profile.wallet = provision_wallet("BENEFICIARY")
                profile.status = "APPROVED"
                profile.save(update_fields=["wallet", "status", "updated_at"])
            if not BankAccount.objects.filter(profile=profile).exists():
                BankAccount.objects.create(
                    profile=profile,
                    bank_code="999",
                    bank_name="Mock Bank",
                    account_number=f"12345678{i:02d}"[-10:].zfill(10),
                    account_name=profile.legal_name,
                    is_default=True,
                )
        pending_user, _ = User.objects.get_or_create(
            email="pending-student@dripay.demo",
            defaults={"full_name": "Applicant Awaiting Review", "role": "BENEFICIARY"},
        )
        pending_user.set_password("Dripay123!")
        pending_user.save()
        pending_profile, _ = BeneficiaryProfile.objects.get_or_create(
            user=pending_user,
            defaults={
                "organization": org,
                "legal_name": pending_user.full_name,
                "matric_number": "MAT-PENDING",
                "institution": "Lagos State University",
                "course": "Computer Science",
                "level": "300",
                "status": "APPLIED",
            },
        )
        if not EvidenceFile.objects.filter(profile=pending_profile, kind="AWARD_LETTER", is_current=True).exists():
            pdf = BytesIO()
            document = canvas.Canvas(pdf)
            document.drawString(72, 720, "Dripay demo award letter")
            document.drawString(72, 690, "Sample document for the scholarship review queue.")
            document.save()
            contents = pdf.getvalue()
            EvidenceFile.objects.create(
                profile=pending_profile,
                kind="AWARD_LETTER",
                file=ContentFile(contents, name=f"demo-award-{pending_profile.id}.pdf"),
                content_type="application/pdf",
                size_bytes=len(contents),
                sha256=hashlib.sha256(contents).hexdigest(),
            )
        process_mock_deposit(
            {
                "organization_id": str(org.id),
                "reference": f"DRIPAY-DEMO-SEED-VAULT:{org.treasury_wallet_id}",
                "amount_ngn": "1000000.00",
            }
        )
        self.stdout.write(
            self.style.SUCCESS(
                "Seeded demo. Logins: platform@dripay.demo / org@dripay.demo / student1@dripay.demo — password Dripay123!"
            )
        )
