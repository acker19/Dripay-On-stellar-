from datetime import timedelta
from decimal import Decimal
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import User
from apps.beneficiaries.models import BankAccount, BeneficiaryProfile
from apps.disbursements.models import Schedule, Tranche
from apps.integrations.providers import PayoutProviderError, get_fx_provider
from apps.organizations.models import Organization
from apps.payouts.models import Payout, PayoutTranche
from apps.payouts.services import add_bank_account, names_match, retry_pending_payouts, settle_pending_payouts
from apps.treasury.models import LedgerEntry, StellarTx
from apps.wallets.models import Wallet


class PayoutFlowTests(TestCase):
    def setUp(self):
        self.media_dir = TemporaryDirectory()
        self.settings_override = override_settings(MEDIA_ROOT=self.media_dir.name)
        self.settings_override.enable()
        self.user = User.objects.create_user(
            email="payout-student@example.test",
            password="secret",
            full_name="Taylor Student",
            phone="08000000000",
            role="BENEFICIARY",
        )
        self.admin = User.objects.create_user(
            email="payout-admin@example.test",
            password="secret",
            full_name="Payout Admin",
            role="ORG_ADMIN",
        )
        self.organization = Organization.objects.create(
            name="Payout Board",
            slug="payout-board",
            type="SCHOLARSHIP_BOARD",
            admin=self.admin,
        )
        wallet = Wallet.objects.create(
            owner_type="BENEFICIARY",
            public_key="G" + "F" * 55,
            status="TRUSTLINE_READY",
        )
        self.profile = BeneficiaryProfile.objects.create(
            user=self.user,
            organization=self.organization,
            legal_name=self.user.full_name,
            wallet=wallet,
            status="APPROVED",
        )
        self.account = BankAccount.objects.create(
            profile=self.profile,
            bank_code="999",
            bank_name="Mock Bank",
            account_number="1234567890",
            account_name=self.user.full_name,
            verified_at=timezone.now(),
            is_default=True,
        )
        self.schedule = Schedule.objects.create(
            organization=self.organization,
            mode="ONE_TIME",
            denomination="NGN_EQUIVALENT",
            amount_per_tranche=Decimal(100000),
            frequency="WEEKLY",
            start_at=timezone.now(),
            cycles=1,
            created_by=self.admin,
        )
        tx = StellarTx.objects.create(
            purpose="CLAIM_CONVERT",
            hash=uuid4().hex,
            status="SUCCESS",
        )
        self.tranche = Tranche.objects.create(
            schedule=self.schedule,
            profile=self.profile,
            index=0,
            unlock_at=timezone.now() - timedelta(minutes=1),
            ngn_target=Decimal(100000),
            usdt_locked=Decimal("65.0000000"),
            usdt_to_platform=Decimal("62.5000000"),
            ngn_credited=Decimal(100000),
            status="READY_TO_CLAIM",
            idempotency_key=f"{self.schedule.id}:{self.profile.id}:0",
            fx_quote=get_fx_provider().get_quote(),
            release_tx=tx,
        )
        LedgerEntry.objects.create(
            account_key=f"ben:{self.profile.id}:ngn",
            currency="NGN",
            amount=Decimal(100000),
            kind="RELEASE",
            ref_type="Tranche",
            ref_id=str(self.tranche.id),
        )
        self.client.force_login(self.user)

    def tearDown(self):
        self.settings_override.disable()
        self.media_dir.cleanup()

    def test_payout_is_idempotent_then_settles_and_generates_private_receipt(self):
        request_key = str(uuid4())
        payload = {"bank_account": str(self.account.id), "request_key": request_key}
        first = self.client.post("/me/claim/", payload)
        duplicate = self.client.post("/me/claim/", payload)

        self.assertEqual(first.status_code, 302)
        self.assertEqual(duplicate.status_code, 302)
        payout = Payout.objects.get()
        self.assertEqual(payout.status, "PROCESSING")
        self.assertEqual(PayoutTranche.objects.filter(payout=payout).count(), 1)
        self.assertEqual(
            LedgerEntry.objects.filter(ref_id=str(payout.id), kind="PAYOUT_HOLD").count(),
            1,
        )

        Payout.objects.filter(id=payout.id).update(created_at=timezone.now() - timedelta(seconds=5))
        settle_pending_payouts()
        payout.refresh_from_db()
        self.tranche.refresh_from_db()

        self.assertEqual(payout.status, "SUCCESS")
        self.assertEqual(self.tranche.status, "CLAIMED_TO_BANK")
        self.assertTrue(payout.receipt_pdf)
        receipt = self.client.get(f"/me/payouts/{payout.id}/receipt/")
        self.assertEqual(receipt.status_code, 200)
        self.assertEqual(receipt["Content-Type"], "application/pdf")
        receipt.close()

        other_user = User.objects.create_user(
            email="other-payout-student@example.test",
            password="secret",
            full_name="Other Student",
            role="BENEFICIARY",
        )
        self.client.force_login(other_user)
        self.assertEqual(self.client.get(f"/me/payouts/{payout.id}/receipt/").status_code, 404)

    def test_mock_name_enquiry_rejects_mismatch_and_allows_missing_middle_name(self):
        self.assertTrue(names_match("Taylor Alex Student", "Taylor Student"))
        with self.assertRaisesMessage(ValueError, "The bank account name does not match your legal name."):
            add_bank_account(self.profile, "999", "1234569999")

    @patch("apps.payouts.services.get_payout_provider")
    def test_ambiguous_payout_submission_retries_with_same_idempotency_key(self, get_provider):
        provider = get_provider.return_value
        provider.name_enquiry.return_value = self.user.full_name
        provider.payout.side_effect = [
            PayoutProviderError("Provider timed out."),
            ("MOCK-RETRY", "PROCESSING"),
        ]
        request_key = str(uuid4())

        self.client.post(
            "/me/claim/",
            {"bank_account": str(self.account.id), "request_key": request_key},
        )
        payout = Payout.objects.get(idempotency_key=request_key)
        self.assertEqual(payout.status, "PENDING")
        self.assertEqual(payout.submission_attempts, 1)
        Payout.objects.filter(id=payout.id).update(next_attempt_at=timezone.now() - timedelta(seconds=1))

        retry_pending_payouts()

        payout.refresh_from_db()
        self.assertEqual(payout.status, "PROCESSING")
        self.assertEqual(payout.submission_attempts, 2)
        self.assertEqual(payout.failure_reason, "")
        self.assertEqual(
            [call.kwargs["idempotency_key"] for call in provider.payout.call_args_list],
            [request_key, request_key],
        )

    def test_definitive_payout_failure_reverses_the_hold_and_keeps_tranche_claimable(self):
        failing_account = BankAccount.objects.create(
            profile=self.profile,
            bank_code="999",
            bank_name="Mock Bank",
            account_number="1234568888",
            account_name=self.user.full_name,
            verified_at=timezone.now(),
        )

        self.client.post(
            "/me/claim/",
            {"bank_account": str(failing_account.id), "request_key": str(uuid4())},
        )

        payout = Payout.objects.get()
        self.tranche.refresh_from_db()
        self.assertEqual(payout.status, "FAILED")
        self.assertEqual(self.tranche.status, "READY_TO_CLAIM")
        self.assertEqual(
            LedgerEntry.objects.filter(ref_id=str(payout.id), kind="PAYOUT_HOLD").count(),
            1,
        )
        self.assertEqual(
            LedgerEntry.objects.filter(ref_id=str(payout.id), kind="PAYOUT_REVERSED").count(),
            1,
        )
