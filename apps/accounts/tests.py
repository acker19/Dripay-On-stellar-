from tempfile import TemporaryDirectory

from cryptography.fernet import Fernet
from django.core.management import call_command
from django.test import TestCase, override_settings

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.beneficiaries.models import BeneficiaryProfile, EvidenceFile
from apps.organizations.models import Organization
from apps.treasury.models import Deposit, LedgerEntry


class AuthenticationAuditTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="account@example.test",
            password="CorrectPassword123!",
            full_name="Account Holder",
            role="ORG_ADMIN",
        )

    def test_login_and_post_logout_are_audited(self):
        login_response = self.client.post(
            "/login/",
            {"username": self.user.email, "password": "CorrectPassword123!"},
        )

        self.assertEqual(login_response.status_code, 302)
        self.assertTrue(AuditLog.objects.filter(actor=self.user, action="LOGIN").exists())
        self.assertEqual(self.client.get("/logout/").status_code, 405)

        logout_response = self.client.post("/logout/")

        self.assertEqual(logout_response.status_code, 302)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertTrue(AuditLog.objects.filter(actor=self.user, action="LOGOUT").exists())


@override_settings(DEMO_MODE=True, KEYVAULT_FERNET_KEY=Fernet.generate_key().decode())
class SeedDemoCommandTests(TestCase):
    def test_seed_demo_creates_funded_vault_and_review_application_idempotently(self):
        with TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            call_command("seed_demo")
            organization = Organization.objects.get(slug="demo-scholars")
            profile = BeneficiaryProfile.objects.get(user__email="student1@dripay.demo")
            old_treasury_wallet_id = organization.treasury_wallet_id
            old_beneficiary_wallet_id = profile.wallet_id
            organization.treasury_wallet.secret_ciphertext = "invalid-ciphertext"
            organization.treasury_wallet.save(update_fields=["secret_ciphertext"])
            profile.wallet.secret_ciphertext = "invalid-ciphertext"
            profile.wallet.save(update_fields=["secret_ciphertext"])
            call_command("seed_demo")

        organization = Organization.objects.get(slug="demo-scholars")
        pending = BeneficiaryProfile.objects.get(user__email="pending-student@dripay.demo")
        approved_profiles = BeneficiaryProfile.objects.filter(
            organization=organization, status="APPROVED"
        ).select_related("wallet")
        self.assertEqual(BeneficiaryProfile.objects.filter(organization=organization).count(), 6)
        self.assertEqual(
            BeneficiaryProfile.objects.filter(
                organization=organization, status="APPROVED", wallet__secret_ciphertext__gt=""
            ).count(),
            5,
        )
        self.assertEqual(pending.status, "APPLIED")
        self.assertTrue(EvidenceFile.objects.filter(profile=pending, kind="AWARD_LETTER", is_current=True).exists())
        self.assertNotEqual(organization.treasury_wallet_id, old_treasury_wallet_id)
        self.assertNotEqual(
            BeneficiaryProfile.objects.get(user__email="student1@dripay.demo").wallet_id,
            old_beneficiary_wallet_id,
        )
        self.assertTrue(organization.treasury_wallet.get_secret())
        self.assertTrue(all(profile.wallet.get_secret() for profile in approved_profiles))
        self.assertEqual(
            Deposit.objects.filter(reference__startswith="DRIPAY-DEMO-SEED-VAULT:", status="CONVERTED").count(),
            2,
        )
        balance = sum(
            LedgerEntry.objects.filter(
                account_key=f"org:{organization.id}:usdt",
                currency="USDT",
            ).values_list("amount", flat=True)
        )
        self.assertGreater(balance, 0)
