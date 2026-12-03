import unittest
from decimal import Decimal

from ledgerlite.enums import Currency
from ledgerlite.errors import InvalidAmountError, InvalidMoneyError
from ledgerlite.money import Money


class TestMoneyIsStrict(unittest.TestCase):
    def test_float_amount_is_rejected(self):
        with self.assertRaises(InvalidMoneyError):
            Money(0.1, Currency.USD)

    def test_int_amount_is_rejected(self):
        with self.assertRaises(InvalidMoneyError):
            Money(10, Currency.USD)

    def test_string_amount_is_rejected(self):
        with self.assertRaises(InvalidMoneyError):
            Money("abc", Currency.USD)

    def test_nan_is_rejected(self):
        with self.assertRaises(InvalidMoneyError):
            Money(Decimal("NaN"), Currency.USD)

    def test_string_currency_is_rejected(self):
        with self.assertRaises(InvalidMoneyError):
            Money(Decimal("1"), "usd")

    def test_rounds_half_even_down(self):
        self.assertEqual(
            Money(Decimal("10.005"), Currency.USD).amount, Decimal("10.00")
        )

    def test_rounds_half_even_up(self):
        self.assertEqual(
            Money(Decimal("10.015"), Currency.USD).amount, Decimal("10.02")
        )

    def test_amount_that_rounds_to_zero_is_rejected(self):
        with self.assertRaises(InvalidAmountError):
            Money(Decimal("0.001"), Currency.USD)

    def test_zero_is_rejected(self):
        with self.assertRaises(InvalidAmountError):
            Money(Decimal("0"), Currency.USD)
