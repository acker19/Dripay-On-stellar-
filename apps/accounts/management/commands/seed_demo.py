from django.core.management.base import BaseCommand

from apps.accounts.models import User
from apps.beneficiaries.models import BankAccount, BeneficiaryProfile
from apps.organizations.models import Organization, PortalConfig
from apps.wallets.services import provision_organization_wallet, provision_wallet


class Command(BaseCommand):
    help = "Seed demo users and approved students"

    def handle(self, *args, **options):
        admin, _ = User.objects.get_or_create(email="platform@dripay.demo", defaults={"full_name":"Dripay Platform","role":"PLATFORM_ADMIN"})
        admin.set_password("Dripay123!"); admin.is_staff=True; admin.is_superuser=True; admin.save()
        org_admin, _ = User.objects.get_or_create(email="org@dripay.demo", defaults={"full_name":"Scholarship Admin","role":"ORG_ADMIN"})
        org_admin.set_password("Dripay123!"); org_admin.save()
        org, _ = Organization.objects.get_or_create(slug="demo-scholars", defaults={"name":"Demo Scholars Foundation","type":"SCHOLARSHIP_BOARD","kyb_status":"VERIFIED","admin":org_admin})
        if org.admin_id != org_admin.id:
            org.admin=org_admin; org.kyb_status="VERIFIED"; org.save()
        provision_organization_wallet(org)
        PortalConfig.objects.get_or_create(organization=org,defaults={"required_fields":["matric_number","institution","national_id"],"welcome_text":"Welcome to the Demo Scholars Foundation."})
        for i in range(1,6):
            email=f"student{i}@dripay.demo"
            user,_=User.objects.get_or_create(email=email,defaults={"full_name":f"Demo Student {i}","role":"BENEFICIARY"})
            user.set_password("Dripay123!"); user.save()
            wallet=BeneficiaryProfile.objects.filter(user=user).first()
            if not wallet:
                w=provision_wallet("BENEFICIARY")
                p=BeneficiaryProfile.objects.create(user=user,organization=org,legal_name=f"Demo Student {i}",
                    matric_number=f"MAT-{i:04d}",institution="Lagos State University",course="Computer Science",level="400",
                    national_id_last4=f"{i:04d}",wallet=w,status="APPROVED")
                BankAccount.objects.create(profile=p,bank_code="999",bank_name="Mock Bank",
                    account_number=f"12345678{i:02d}"[-10:].zfill(10),account_name=p.legal_name,
                    is_default=True)
        self.stdout.write(self.style.SUCCESS("Seeded demo. Logins: platform@dripay.demo / org@dripay.demo / student1@dripay.demo — password Dripay123!"))
