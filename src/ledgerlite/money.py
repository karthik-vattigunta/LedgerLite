"""Money: an amount and a currency, always valid."""

from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal

from .enums import Currency
from .errors import InvalidAmountError, InvalidMoneyError

CENT = Decimal("0.01")


@dataclass(frozen=True)
class Money:
    amount: Decimal
    currency: Currency

    def __post_init__(self):
        if not isinstance(self.amount, Decimal):
            raise InvalidMoneyError(
                f"amount must be a Decimal, got {type(self.amount).__name__}"
            )
        if not self.amount.is_finite():
            raise InvalidMoneyError(
                f"amount must be a finite number, got {self.amount}"
            )
        if not isinstance(self.currency, Currency):
            raise InvalidMoneyError(
                f"currency must be a Currency, got {self.currency!r}"
            )
        rounded = self.amount.quantize(CENT, rounding=ROUND_HALF_EVEN)
        object.__setattr__(self, "amount", rounded)
        if self.amount <= 0:
            raise InvalidAmountError(self.amount)
