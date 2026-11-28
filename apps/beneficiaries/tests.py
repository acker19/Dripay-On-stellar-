import hashlib
from tempfile import TemporaryDirectory

from cryptography.fernet import Fernet
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import User
from apps.beneficiaries.models import BeneficiaryProfile, EvidenceFile
from apps.core.models import NotificationLog
from apps.disbursements.models import Schedule, Tranche
from apps.organizations.models import Organization, PortalConfig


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
