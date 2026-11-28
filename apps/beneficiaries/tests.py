import hashlib
import re
from tempfile import TemporaryDirectory

from cryptography.fernet import Fernet
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import User
from apps.beneficiaries.models import BankAccount, BeneficiaryProfile, EvidenceFile
from apps.core.models import NotificationLog
from apps.disbursements.models import Schedule, Tranche
from apps.organizations.models import Organization, PortalConfig
from apps.payouts.models import Payout
from apps.treasury.models import StellarTx


class ApplicationTests(TestCase):
    def setUp(self):
        self.media_dir = TemporaryDirectory()
        self.settings_override = override_settings(MEDIA_ROOT=self.media_dir.name)
        self.settings_override.enable()
        self.key_override = override_settings(
            DEBUG=True,
            KEYVAULT_FERNET_KEY=Fernet.generate_key().decode(),
        )
        self.key_override.enable()
        self.admin = User.objects.create_user(
            email="board@example.test",
            password="secret",
            full_name="Board Admin",
            role="ORG_ADMIN",
        )
        self.org = Organization.objects.create(
            name="Test Board",
            slug="test-board",
            type="SCHOLARSHIP_BOARD",
            admin=self.admin,
        )
        PortalConfig.objects.create(
            organization=self.org,
            required_fields=["matric_number", "institution", "national_id"],
        )

    def tearDown(self):
        self.key_override.disable()
        self.settings_override.disable()
        self.media_dir.cleanup()

    def test_application_upload_hashes_national_id_and_encrypts_wallet_secret(self):
        response = self.client.post(
            f"/apply/{self.org.slug}/",
            {
                "legal_name": "A Student",
                "email": "student@example.test",
                "password": "zQ8$wJ4%bT2x",
                "phone": "08000000000",
                "matric_number": "MAT-1",
                "institution": "Test University",
                "national_id": "12345678901",
                "course": "Computing",
                "level": "400",
                "award_letter": SimpleUploadedFile(
                    "award.pdf",
                    b"%PDF-1.7 scholarship award",
                    content_type="application/pdf",
                ),
            },
        )

        self.assertRedirects(response, "/me/")
        profile = BeneficiaryProfile.objects.get(user__email="student@example.test")
        self.assertEqual(profile.national_id_last4, "8901")
        self.assertNotEqual(profile.national_id_hash, "12345678901")
        evidence = EvidenceFile.objects.get(profile=profile)
        self.assertEqual(evidence.kind, "AWARD_LETTER")
        self.assertEqual(evidence.size_bytes, len(b"%PDF-1.7 scholarship award"))
        self.assertTrue(profile.wallet.secret_ciphertext)
        self.assertNotIn(profile.wallet.get_secret(), profile.wallet.secret_ciphertext)
        self.assertTrue(
            NotificationLog.objects.filter(
                user=self.admin, subject="A new scholarship application was submitted"
            ).exists()
        )

    def test_evidence_is_hidden_from_an_unrelated_user(self):
        profile = BeneficiaryProfile.objects.create(
            user=self.admin,
            organization=self.org,
            legal_name="Applicant",
        )
        evidence = EvidenceFile.objects.create(
            profile=profile,
            kind="AWARD_LETTER",
            file=SimpleUploadedFile("award.pdf", b"%PDF-doc", content_type="application/pdf"),
            content_type="application/pdf",
            size_bytes=8,
            sha256="d" * 64,
        )
        other_user = User.objects.create_user(
            email="other@example.test",
            password="secret",
            full_name="Other",
            role="BENEFICIARY",
        )
        self.client.force_login(other_user)

        response = self.client.get(f"/evidence/{evidence.id}/")

        self.assertEqual(response.status_code, 404)

    def test_requested_reupload_replaces_current_evidence_and_resubmits_application(self):
        user = User.objects.create_user(
            email="reupload@example.test",
            password="secret",
            full_name="Applicant",
            role="BENEFICIARY",
        )
        profile = BeneficiaryProfile.objects.create(
            user=user,
            organization=self.org,
            legal_name="Applicant",
            status="NEEDS_REUPLOAD",
            review_note="Upload a clearer award letter.",
            reviewed_by=self.admin,
        )
        previous = EvidenceFile.objects.create(
            profile=profile,
            kind="AWARD_LETTER",
            file=SimpleUploadedFile("previous.pdf", b"%PDF-1.4 old", content_type="application/pdf"),
            content_type="application/pdf",
            size_bytes=12,
            sha256=hashlib.sha256(b"%PDF-1.4 old").hexdigest(),
        )
        self.client.force_login(user)

        response = self.client.post(
            "/me/reupload/",
            {
                "award_letter": SimpleUploadedFile(
                    "replacement.pdf",
                    b"%PDF-1.7 replacement",
                    content_type="application/pdf",
                )
            },
        )

        self.assertRedirects(response, "/me/")
        profile.refresh_from_db()
        previous.refresh_from_db()
        replacement = EvidenceFile.objects.get(profile=profile, is_current=True)
        self.assertEqual(profile.status, "APPLIED")
        self.assertEqual(profile.review_note, "")
        self.assertFalse(previous.is_current)
        self.assertEqual(replacement.sha256, hashlib.sha256(b"%PDF-1.7 replacement").hexdigest())
        self.assertTrue(
            NotificationLog.objects.filter(
                user=self.admin, subject="A scholarship application was resubmitted"
            ).exists()
        )

    def test_tranche_detail_and_notifications_are_scoped_to_the_student(self):
        owner = User.objects.create_user(
            email="tranche-owner@example.test",
            password="secret",
            full_name="Tranche Owner",
            role="BENEFICIARY",
        )
        profile = BeneficiaryProfile.objects.create(
            user=owner,
            organization=self.org,
            legal_name=owner.full_name,
        )
        schedule = Schedule.objects.create(
            organization=self.org,
            denomination="FIXED_USDT",
            amount_per_tranche=1,
            frequency="ONE_TIME",
            start_at=timezone.now(),
            created_by=self.admin,
        )
        tranche = Tranche.objects.create(
            schedule=schedule,
            profile=profile,
            index=0,
            unlock_at=timezone.now(),
            usdt_locked=1,
            idempotency_key="owner-schedule-tranche",
        )
        NotificationLog.objects.create(user=owner, channel="EMAIL", subject="Private notice", body="Owner only")
        other_user = User.objects.create_user(
            email="other-beneficiary@example.test",
            password="secret",
            full_name="Other Beneficiary",
            role="BENEFICIARY",
        )
        NotificationLog.objects.create(user=other_user, channel="EMAIL", subject="Other notice", body="Other only")
        self.client.force_login(other_user)

        self.assertEqual(self.client.get(f"/me/tranches/{tranche.id}/").status_code, 404)
        notifications_response = self.client.get("/me/notifications/")
        self.assertContains(notifications_response, "Other notice")
        self.assertNotContains(notifications_response, "Private notice")

        self.client.force_login(owner)
        self.assertEqual(self.client.get(f"/me/tranches/{tranche.id}/").status_code, 200)


class DashboardTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            email="dashboard-admin@example.test",
            password="secret",
            full_name="Dashboard Admin",
            role="ORG_ADMIN",
        )
        self.org = Organization.objects.create(
            name="Dashboard Board",
            slug="dashboard-board",
            type="SCHOLARSHIP_BOARD",
            admin=self.admin,
        )
        self.user = User.objects.create_user(
            email="dashboard-student@example.test",
            password="secret",
            full_name="Dashboard Student",
            role="BENEFICIARY",
        )
        self.profile = BeneficiaryProfile.objects.create(
            user=self.user,
            organization=self.org,
            legal_name=self.user.full_name,
        )
        self.schedule = Schedule.objects.create(
            organization=self.org,
            denomination="FIXED_USDT",
            amount_per_tranche=1,
            frequency="ONE_TIME",
            start_at=timezone.now(),
            created_by=self.admin,
        )
        self.client.force_login(self.user)

    def test_dashboard_refresh_and_stat_card_currencies(self):
        now = timezone.now()
        Tranche.objects.create(
            schedule=self.schedule,
            profile=self.profile,
            index=0,
            unlock_at=now,
            usdt_locked="2.50",
            status="LOCKED",
            idempotency_key="dashboard-locked",
        )
        Tranche.objects.create(
            schedule=self.schedule,
            profile=self.profile,
            index=1,
            unlock_at=now,
            usdt_locked="1.50",
            ngn_credited="4500.00",
            status="READY_TO_CLAIM",
            idempotency_key="dashboard-ready",
        )
        release_tx = StellarTx.objects.create(
            purpose="RELEASE",
            hash="a" * 64,
            status="SUBMITTED",
        )
        Tranche.objects.create(
            schedule=self.schedule,
            profile=self.profile,
            index=2,
            unlock_at=now,
            usdt_locked="2.00",
            ngn_credited="10000.00",
            status="CLAIMED_TO_BANK",
            idempotency_key="dashboard-claimed",
            release_tx=release_tx,
        )
        Payout.objects.create(
            profile=self.profile,
            bank_account=BankAccount.objects.create(
                profile=self.profile,
                bank_code="001",
                bank_name="Test Bank",
                account_number="1234567890",
                account_name=self.user.full_name,
            ),
            amount_ngn="10000.00",
            status="SUCCESS",
            idempotency_key="dashboard-payout",
        )

        response = self.client.get("/me/")
        html = response.content.decode()

        self.assertContains(response, 'type="button"')
        self.assertRegex(html, r'<button\b[^>]*hx-get="/me/fragments/tranches/"')
        self.assertContains(response, 'hx-get="/me/fragments/tranches/"')
        self.assertContains(response, 'hx-target="#tranche-list"')
        self.assertContains(response, 'hx-swap="outerHTML"')
        self.assertContains(response, 'hx-indicator="#tranche-refresh-spinner"')
        self.assertNotRegex(html, r'<a\b[^>]*href="/me/fragments/tranches/"')
        self.assertContains(response, 'hx-trigger="every 10s"')
        self.assertEqual(html.count('id="tranche-list"'), 1)
        self.assertContains(response, 'href="https://stellar.expert/explorer/testnet/tx/' + "a" * 64 + '"')
        self.assertContains(response, 'aria-label="Copy hash aaaaaa"')

        expected_cards = (
            ("Total allocated", "6.00", "USDT"),
            ("Locked", "2.50", "USDT"),
            ("Ready to claim", "4500.00", "₦"),
            ("Paid out", "10000.00", "₦"),
        )
        for label, amount, unit in expected_cards:
            card = re.search(
                rf'<p class="mt-4 text-sm text-muted">{re.escape(label)}</p>\s*<p[^>]*>(.*?)</p>',
                html,
                re.DOTALL,
            )
            self.assertIsNotNone(card, label)
            self.assertIn(amount, card.group(1))
            self.assertIn(unit, card.group(1))

    def test_non_htmx_tranche_fragment_redirects_to_dashboard(self):
        response = self.client.get("/me/fragments/tranches/")

        self.assertRedirects(response, "/me/")

    def test_htmx_tranche_fragment_returns_the_polled_container(self):
        response = self.client.get("/me/fragments/tranches/", HTTP_HX_REQUEST="true")

        self.assertContains(response, '<div id="tranche-list"')
        self.assertContains(response, 'hx-trigger="every 10s"')
        self.assertContains(response, 'hx-swap="outerHTML"')
