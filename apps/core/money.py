from decimal import ROUND_CEILING, ROUND_DOWN, Decimal

ZERO = Decimal(0)


def round_money(value: Decimal) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_DOWN)


def to_stellar_amount(value: Decimal) -> str:
    return format(Decimal(str(value)).quantize(Decimal("0.0000001"), rounding=ROUND_DOWN), "f")


def ceil_to_7dp(value: Decimal) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.0000001"), rounding=ROUND_CEILING)
