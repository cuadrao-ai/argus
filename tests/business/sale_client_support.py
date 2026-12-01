"""Synthetic fiscal parties for the sale-client tests: valid check-digit RNCs."""

from __future__ import annotations

from argus.domain.business.fiscal_identity import rnc_check_digit_ok

SUPPLIER_RNC = "500000017"
OTHER_SUPPLIER_RNC = "500000025"
CLIENT_RNC = "500000068"
OTHER_CLIENT_RNC = "500000076"


def rnc_from(first_eight: str) -> str:
    """The 9-digit RNC whose check digit is valid for these 8 digits."""

    return next(
        first_eight + str(digit)
        for digit in range(10)
        if rnc_check_digit_ok(first_eight + str(digit))
    )


BUSINESS_RNC = rnc_from("50000030")
