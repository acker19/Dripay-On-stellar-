from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import User
from apps.beneficiaries.models import BeneficiaryProfile
from apps.core.models import NotificationLog
from apps.disbursements.models import Schedule, Tranche
from apps.disbursements.planner import calculate_locked_usdt, plan_unlock_times
from apps.disbursements.services import (
    early_release_demo,
    lock_pending_tranches,
    lock_scheduled_tranches,
    release_due_tranches,
    retry_schedule_locks,
)
from apps.integrations.providers import get_fx_provider
from apps.organizations.models import Organization
from apps.stellar_gateway.base import StellarGatewayError
from apps.stellar_gateway.fake_gateway import FakeGateway
from apps.treasury.models import LedgerEntry
from apps.wallets.models import Wallet


class SchedulePlannerTests(SimpleTestCase):
    def setUp(self):
        self.start = datetime(2026, 1, 31, 9, 0, tzinfo=ZoneInfo("Africa/Lagos"))

    def test_monthly_schedule_clamps_to_month_end(self):
        planned = plan_unlock_times(self.start, "RECURRING", "MONTHLY", 3)

        self.assertEqual([date.day for date in planned], [31, 28, 31])
        self.assertEqual([date.month for date in planned], [1, 2, 3])

    def test_weekly_and_quarterly_schedule_counts_and_dates(self):
        weekly = plan_unlock_times(self.start, "RECURRING", "WEEKLY", 3)
        quarterly = plan_unlock_times(self.start, "RECURRING", "QUARTERLY", 3)

        self.assertEqual(len(weekly), 3)
        self.assertEqual((weekly[1] - weekly[0]).days, 7)
        self.assertEqual([(date.year, date.month) for date in quarterly], [(2026, 1), (2026, 4), (2026, 7)])

    @override_settings(DEMO_MODE=True)
    def test_demo_minute_frequency_and_usdt_rounding(self):
        minute_times = plan_unlock_times(self.start, "RECURRING", "DEMO_MINUTE", 2)
        locked, target = calculate_locked_usdt(
            "NGN_EQUIVALENT",
            Decimal(500000),
            Decimal(1600),
            Decimal("2.5"),
        )
        fixed, fixed_target = calculate_locked_usdt(
            "FIXED_USDT",
            Decimal("125.123456789"),
            Decimal(1600),
        )

        self.assertEqual((minute_times[1] - minute_times[0]).seconds, 60)
        self.assertEqual(locked, Decimal("320.3125000"))
        self.assertEqual(target, Decimal(500000))
        self.assertEqual(fixed, Decimal("125.1234567"))
        self.assertIsNone(fixed_target)

    @override_settings(DEMO_MODE=False)
    def test_demo_frequency_is_rejected_outside_demo_mode(self):
        with self.assertRaisesMessage(ValueError, "Minute schedules are available only in demo mode."):
            plan_unlock_times(self.start, "RECURRING", "DEMO_MINUTE", 2)


class ScheduleCreationTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            email="schedule-admin@example.test",
            password="secret",
            full_name="Schedule Admin",
            role="ORG_ADMIN",
        )
        self.student = User.objects.create_user(
            email="schedule-student@example.test",
            password="secret",
            full_name="Schedule Student",
            role="BENEFICIARY",
        )
        treasury_wallet = Wallet.objects.create(
            owner_type="ORG_TREASURY",
            public_key="G" + "B" * 55,
            status="TRUSTLINE_READY",
        )
        self.organization = Organization.objects.create(
            name="Schedule Board",
            slug="schedule-board",
            type="SCHOLARSHIP_BOARD",
            kyb_status="VERIFIED",
            admin=self.admin,
            treasury_wallet=treasury_wallet,
        )
        student_wallet = Wallet.objects.create(
            owner_type="BENEFICIARY",
            public_key="G" + "C" * 55,
            status="TRUSTLINE_READY",
        )
        self.profile = BeneficiaryProfile.objects.create(
            user=self.student,
            organization=self.organization,
            legal_name=self.student.full_name,
            wallet=student_wallet,
            status="APPROVED",
        )
        LedgerEntry.objects.create(
            account_key=f"org:{self.organization.id}:usdt",
            currency="USDT",
            amount=Decimal(1000),
            kind="DEPOSIT",
            ref_type="Deposit",
            ref_id="seed",
        )
        self.client.force_login(self.admin)

    @override_settings(DEMO_MODE=True)
    def test_schedule_creation_locks_tranches_and_duplicate_submit_is_idempotent(self):
        request_key = str(uuid4())
        start = timezone.localtime(timezone.now() + timedelta(minutes=3)).strftime("%Y-%m-%dT%H:%M")
        form_data = {
            "request_key": request_key,
            "profiles": [str(self.profile.id)],
            "mode": "RECURRING",
            "denomination": "NGN_EQUIVALENT",
            "amount": "500000.00",
            "frequency": "DEMO_MINUTE",
            "cycles": "2",
            "start_at": start,
            "note": "Test stipend",
        }

        first = self.client.post("/org/schedules/new/", form_data)
        duplicate = self.client.post("/org/schedules/new/", form_data)

        self.assertEqual(first.status_code, 302)
        self.assertEqual(duplicate.status_code, 302)
        self.assertEqual(Schedule.objects.count(), 1)
        schedule = Schedule.objects.get()
        self.assertEqual(schedule.status, "ACTIVE")
        self.assertEqual(Tranche.objects.filter(schedule=schedule, status="LOCKED").count(), 2)
        self.assertEqual(Tranche.objects.filter(schedule=schedule).count(), 2)
        self.assertEqual(
            LedgerEntry.objects.filter(account_key=f"org:{self.organization.id}:usdt", kind="LOCK").count(),
            2,
        )

    @override_settings(DEMO_MODE=True)
    def test_schedule_refuses_to_lock_when_treasury_funds_are_insufficient(self):
        LedgerEntry.objects.all().delete()
        request_key = str(uuid4())
        start = timezone.localtime(timezone.now() + timedelta(minutes=3)).strftime("%Y-%m-%dT%H:%M")

        response = self.client.post(
            "/org/schedules/new/",
            {
                "request_key": request_key,
                "profiles": [str(self.profile.id)],
                "mode": "ONE_TIME",
                "denomination": "NGN_EQUIVALENT",
                "amount": "500000.00",
                "frequency": "MONTHLY",
                "cycles": "1",
                "start_at": start,
                "note": "Unfunded schedule",
            },
        )

        schedule = Schedule.objects.get(idempotency_key=request_key)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(schedule.status, "FAILED")
        self.assertEqual(Tranche.objects.filter(schedule=schedule, status="PENDING_LOCK").count(), 1)

    @override_settings(DEMO_MODE=True)
    def test_keeper_locks_pending_schedule(self):
        schedule = Schedule.objects.create(
            organization=self.organization,
            mode="ONE_TIME",
            denomination="FIXED_USDT",
            amount_per_tranche=Decimal(10),
            frequency="DEMO_MINUTE",
            start_at=timezone.now() + timedelta(minutes=2),
            cycles=1,
            status="LOCKING",
            created_by=self.admin,
        )
        tranche = Tranche.objects.create(
            schedule=schedule,
            profile=self.profile,
            index=0,
            unlock_at=schedule.start_at,
            usdt_locked=Decimal(10),
            idempotency_key=f"{schedule.id}:{self.profile.id}:0",
        )

        lock_scheduled_tranches()

        schedule.refresh_from_db()
        tranche.refresh_from_db()
        self.assertEqual(schedule.status, "ACTIVE")
        self.assertEqual(tranche.status, "LOCKED")

    @override_settings(DEMO_MODE=True)
    @patch("apps.disbursements.services.get_gateway")
    def test_batch_lock_failure_resumes_only_pending_tranches(self, get_gateway):
        schedule = Schedule.objects.create(
            organization=self.organization,
            mode="ONE_TIME",
            denomination="FIXED_USDT",
            amount_per_tranche=Decimal(1),
            frequency="ONE_TIME",
            start_at=timezone.now() + timedelta(minutes=2),
            cycles=1,
            status="LOCKING",
            created_by=self.admin,
        )
        tranches = [
            Tranche(
                schedule=schedule,
                profile=self.profile,
                index=index,
                unlock_at=schedule.start_at,
                usdt_locked=Decimal(1),
                idempotency_key=f"{schedule.id}:{self.profile.id}:{index}",
            )
            for index in range(51)
        ]
        Tranche.objects.bulk_create(tranches)
        gateway = FakeGateway()
        real_lock = gateway.lock_tranches
        call_count = 0

        def lock_with_mid_batch_failure(treasury_wallet, batch, grace_s):
            nonlocal call_count
            call_count += 1
            if call_count == 2:
                raise StellarGatewayError("Transient batch failure.")
            return real_lock(treasury_wallet, batch, grace_s)

        gateway.lock_tranches = lock_with_mid_batch_failure
        get_gateway.return_value = gateway

        success, _ = lock_pending_tranches(schedule)
        self.assertFalse(success)
        self.assertEqual(Tranche.objects.filter(schedule=schedule, status="LOCKED").count(), 50)
        self.assertEqual(Tranche.objects.filter(schedule=schedule, status="PENDING_LOCK").count(), 1)

        success, _ = retry_schedule_locks(schedule)

        self.assertTrue(success)
        self.assertEqual(call_count, 3)
        self.assertEqual(Tranche.objects.filter(schedule=schedule, status="LOCKED").count(), 51)
        self.assertEqual(LedgerEntry.objects.filter(kind="LOCK", ref_type="Tranche").count(), 51)

    @override_settings(DEMO_MODE=True)
    @patch("apps.disbursements.services.get_gateway")
    def test_pending_lock_recovers_existing_balance_without_relocking(self, get_gateway):
        schedule = Schedule.objects.create(
            organization=self.organization,
            mode="ONE_TIME",
            denomination="FIXED_USDT",
            amount_per_tranche=Decimal(1),
            frequency="ONE_TIME",
            start_at=timezone.now() + timedelta(minutes=2),
            cycles=1,
            status="PARTIAL",
            created_by=self.admin,
        )
        tranche = Tranche.objects.create(
            schedule=schedule,
            profile=self.profile,
            index=0,
            unlock_at=schedule.start_at,
            usdt_locked=Decimal(1),
            idempotency_key=f"{schedule.id}:{self.profile.id}:0",
        )
        gateway = FakeGateway()
        tx, balance_ids = gateway.lock_tranches(self.organization.treasury_wallet, [tranche], 3600)
        tranche.balance_id = balance_ids[str(tranche.id)]
        tranche.save(update_fields=["balance_id"])
        get_gateway.return_value = gateway

        success, _ = lock_pending_tranches(schedule)

        tranche.refresh_from_db()
        self.assertTrue(success)
        self.assertEqual(tranche.status, "LOCKED")
        self.assertEqual(tranche.lock_tx, tx)
        self.assertEqual(
            LedgerEntry.objects.filter(kind="LOCK", ref_id=str(tranche.id)).count(),
            1,
        )


class KeeperReleaseTests(TestCase):
    def setUp(self):
        admin = User.objects.create_user(
            email="release-admin@example.test",
            password="secret",
            full_name="Release Admin",
            role="ORG_ADMIN",
        )
        self.student = User.objects.create_user(
            email="release-student@example.test",
            password="secret",
            full_name="Release Student",
            phone="08000000000",
            role="BENEFICIARY",
        )
        treasury_wallet = Wallet.objects.create(
            owner_type="ORG_TREASURY",
            public_key="G" + "D" * 55,
            status="TRUSTLINE_READY",
        )
        self.organization = Organization.objects.create(
            name="Release Board",
            slug="release-board",
            type="SCHOLARSHIP_BOARD",
            kyb_status="VERIFIED",
            admin=admin,
            treasury_wallet=treasury_wallet,
        )
        student_wallet = Wallet.objects.create(
            owner_type="BENEFICIARY",
            public_key="G" + "E" * 55,
            status="TRUSTLINE_READY",
        )
        self.profile = BeneficiaryProfile.objects.create(
            user=self.student,
            organization=self.organization,
            legal_name=self.student.full_name,
            wallet=student_wallet,
            status="APPROVED",
        )
        self.schedule = Schedule.objects.create(
            organization=self.organization,
            mode="ONE_TIME",
            denomination="NGN_EQUIVALENT",
            amount_per_tranche=Decimal(500000),
            frequency="WEEKLY",
            start_at=timezone.now() - timedelta(minutes=1),
            cycles=1,
            status="ACTIVE",
            created_by=admin,
            idempotency_key=str(uuid4()),
        )
        self.tranche = Tranche.objects.create(
            schedule=self.schedule,
            profile=self.profile,
            index=0,
            unlock_at=timezone.now() - timedelta(seconds=20),
            ngn_target=Decimal(500000),
            usdt_locked=Decimal("320.3125000"),
            status="LOCKED",
            idempotency_key=f"{self.schedule.id}:{self.profile.id}:0",
            fx_quote=get_fx_provider().get_quote(),
        )

    def test_due_release_credits_once_and_notifies_beneficiary(self):
        release_due_tranches()
        release_due_tranches()

        self.tranche.refresh_from_db()
        self.assertEqual(self.tranche.status, "READY_TO_CLAIM")
        self.assertEqual(self.tranche.ngn_credited, Decimal(500000))
        self.assertEqual(
            LedgerEntry.objects.filter(ref_id=str(self.tranche.id), kind="RELEASE").count(),
            2,
        )
        self.assertEqual(NotificationLog.objects.filter(user=self.student).count(), 2)

    @patch("apps.disbursements.services.get_gateway")
    def test_release_failure_keeps_conversion_inputs_for_safe_retry(self, get_gateway):
        first_gateway = get_gateway.return_value
        first_gateway.claim_and_convert.side_effect = StellarGatewayError("Horizon unavailable.")
        get_gateway.side_effect = [first_gateway, FakeGateway()]

        release_due_tranches()

        self.tranche.refresh_from_db()
        self.assertEqual(self.tranche.status, "UNLOCKED_CONVERTING")
        self.assertGreater(self.tranche.usdt_to_platform, 0)
        self.assertIsNotNone(self.tranche.fx_quote_id)

        self.tranche.next_attempt_at = timezone.now() - timedelta(seconds=1)
        self.tranche.save(update_fields=["next_attempt_at"])
        release_due_tranches()

        self.tranche.refresh_from_db()
        self.assertEqual(self.tranche.status, "READY_TO_CLAIM")
        self.assertEqual(LedgerEntry.objects.filter(ref_id=str(self.tranche.id), kind="RELEASE").count(), 2)

    @override_settings(DEMO_MODE=True)
    @patch("apps.disbursements.services.get_gateway")
    def test_early_release_retry_reuses_persisted_unlock_target(self, get_gateway):
        self.tranche.balance_id = "original-balance"
        self.tranche.save(update_fields=["balance_id"])
        first_gateway = get_gateway.return_value
        first_gateway.early_release_demo.side_effect = StellarGatewayError("Horizon unavailable.")
        get_gateway.side_effect = [first_gateway, FakeGateway()]
        request = SimpleNamespace(user=self.student, META={})

        with self.assertRaisesMessage(StellarGatewayError, "Horizon unavailable."):
            early_release_demo(self.schedule, self.tranche.id, request)
        self.tranche.refresh_from_db()
        saved_target = self.tranche.pending_early_release_at
        self.assertIsNotNone(saved_target)

        early_release_demo(self.schedule, self.tranche.id, request)

        self.tranche.refresh_from_db()
        self.assertEqual(self.tranche.unlock_at, saved_target)
        self.assertIsNone(self.tranche.pending_early_release_at)
        self.assertEqual(self.tranche.chain_events.count(), 1)
