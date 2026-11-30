from decimal import Decimal

from fastapi import HTTPException

from app.states import MALAYSIAN_STATES
from app.services.delivery_coverage_service import (
    validate_delivery_destination,
)


def calculate_delivery_fee(clinic, destination_state):
    # Preserve the existing delivery coverage checks.
    validate_delivery_destination(clinic, destination_state)

    if clinic.state not in MALAYSIAN_STATES:
        raise HTTPException(
            422,
            "The clinic must save a valid state before "
            "delivery fees can be calculated.",
        )

    if destination_state == clinic.state:
        amount = clinic.shop_delivery_fee
    else:
        amount = clinic.shop_other_state_delivery_fee

        # Compatibility with existing clinic settings.
        if amount is None:
            amount = clinic.shop_delivery_fee

    fee = Decimal(str(amount))

    if not fee.is_finite() or fee < 0:
        raise HTTPException(
            422,
            "The clinic delivery fee is unavailable.",
        )

    return fee.quantize(Decimal("0.01"))