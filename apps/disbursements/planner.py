import calendar
from datetime import timedelta
from decimal import ROUND_DOWN, Decimal

from django.conf import settings

from apps.core.money import ceil_to_7dp, to_stellar_amount


def plan_unlock_times(start_at, mode, frequency, cycles):
    if not 1 <= cycles <= 24:
        raise ValueError("A schedule must contain between 1 and 24 cycles.")
    if mode == "ONE_TIME":
        return [start_at]
    if mode != "RECURRING":
        raise ValueError("Choose a supported schedule mode.")
    if frequency == "DEMO_MINUTE":
        if not settings.DEMO_MODE:
            raise ValueError("Minute schedules are available only in demo mode.")
        return [start_at + timedelta(minutes=index) for index in range(cycles)]
    if frequency == "WEEKLY":
        interval = timedelta(weeks=1)
        return [start_at + index * interval for index in range(cycles)]
    if frequency == "QUARTERLY":
        month_steps = [index * 3 for index in range(cycles)]
    elif frequency == "MONTHLY":
        month_steps = list(range(cycles))
    else:
        raise ValueError("Choose a supported recurring frequency.")
    planned = []
    for offset in month_steps:
        month_index = start_at.year * 12 + start_at.month - 1 + offset
        year, month = divmod(month_index, 12)
        month += 1
        day = min(start_at.day, calendar.monthrange(year, month)[1])
        planned.append(start_at.replace(year=year, month=month, day=day))
    return planned


def calculate_locked_usdt(denomination, amount, rate, fx_buffer_pct=Decimal(0)):
    amount = Decimal(amount)
    if amount <= 0 or rate <= 0:
        raise ValueError("The amount and FX rate must be positive.")
    if denomination == "FIXED_USDT":
        locked = amount.quantize(Decimal("0.0000001"), rounding=ROUND_DOWN)
        return locked, None
    if denomination != "NGN_EQUIVALENT":
        raise ValueError("Choose a supported denomination.")
    target = ceil_to_7dp(
        amount / Decimal(rate) * (Decimal(1) + Decimal(fx_buffer_pct) / Decimal(100))
    )
    return target, amount


def format_amount(amount):
    return to_stellar_amount(Decimal(amount))
