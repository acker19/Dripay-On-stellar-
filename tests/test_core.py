from datetime import datetime
from decimal import Decimal

from django.test import TestCase

from apps.core.logging import SecretRedactionFilter
from apps.core.money import ceil_to_7dp, round_money, to_stellar_amount
from apps.core.states import transition_tranche
from apps.core.time import wat_to_utc
from apps.disbursements.models import Tranche


class CoreTests(TestCase):
    def test_log_redaction_hides_stellar_secrets_and_credentials(self):
        import logging

        record = logging.LogRecord(
            "test",
            logging.INFO,
            __file__,
            1,
            "secret=%s password=abc",
            ("S" + "A" * 55,),
            None,
        )
        SecretRedactionFilter().filter(record)
        self.assertNotIn("S" + "A" * 55, record.args[0])
        self.assertNotIn("password=abc", record.msg)

    def test_money_is_decimal_and_rounded(self):
        self.assertEqual(round_money(Decimal("123.456")), Decimal("123.45"))
        self.assertEqual(to_stellar_amount(Decimal("125.123456789")), "125.1234567")
        self.assertEqual(ceil_to_7dp(Decimal("1.00000001")), Decimal("1.0000001"))

    def test_wat_conversion(self):
        wat = datetime(2027, 10, 1, 9, 0)
        utc = wat_to_utc(wat)
        self.assertEqual(int(utc.timestamp()), 1822377600)

    def test_tranche_state_transition(self):
        t = Tranche(status="PENDING_LOCK")
        transition_tranche(t, "LOCKED")
        self.assertEqual(t.status, "LOCKED")
        with self.assertRaises(ValueError):
            transition_tranche(t, "CLAIMED_TO_BANK")
