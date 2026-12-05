from decimal import Decimal
from math import asin, cos, isfinite, radians, sin, sqrt

from fastapi import HTTPException

from app.states import MALAYSIAN_STATES
from app.services.delivery_coverage_service import (
    validate_delivery_destination,
)


def valid_coordinates(latitude, longitude):
    try:
        latitude = float(latitude)
        longitude = float(longitude)
    except (TypeError, ValueError, OverflowError):
        return None

    if (
        not isfinite(latitude)
        or not isfinite(longitude)
        or not -90 <= latitude <= 90
        or not -180 <= longitude <= 180
    ):
        return None

    return latitude, longitude


def straight_line_km(origin, destination):
    lat1, lon1 = map(radians, origin)
    lat2, lon2 = map(radians, destination)

    value = (
        sin((lat2 - lat1) / 2) ** 2
        + cos(lat1) * cos(lat2)
        * sin((lon2 - lon1) / 2) ** 2
    )

    return 6371.0088 * 2 * asin(
        sqrt(max(0.0, min(1.0, value)))
    )


def checked_fee(amount):
    try:
        fee = Decimal(str(amount))
    except Exception:
        raise HTTPException(
            409, "The clinic delivery fee is unavailable."
        ) from None

    if not fee.is_finite() or fee < 0:
        raise HTTPException(
            409, "The clinic delivery fee is unavailable."
        )

    return fee.quantize(Decimal("0.01"))


def calculate_delivery_fee(
    clinic,
    destination_state,
    destination_latitude=None,
    destination_longitude=None,
    delivery_mode=None,
):
    from app.services.delivery_state_service import validate_pin_state
    validate_pin_state(destination_latitude, destination_longitude, destination_state)

    local_enabled = getattr(clinic, 'shop_local_delivery_enabled', False)
    courier_enabled = getattr(clinic, 'shop_courier_enabled', False)

    if delivery_mode == 'courier':
        if not courier_enabled:
            raise HTTPException(409, 'Courier delivery is not enabled for this clinic.')
        from app.services.courier_zone_service import courier_zone
        zone = courier_zone(destination_state)
        fees = clinic.shop_courier_zone_fees or {}
        if zone not in fees:
            raise HTTPException(422, 'This clinic does not offer courier delivery to your destination zone.')
        # Courier pricing deliberately does not use the local radius or map pin.
        return checked_fee(fees[zone])

    if delivery_mode == 'local':
        if not local_enabled:
            raise HTTPException(409, 'Local delivery is not enabled for this clinic.')
    elif delivery_mode is not None:
        raise HTTPException(422, 'Select local or courier delivery.')
    elif local_enabled or courier_enabled:
        raise HTTPException(422, 'Select local or courier delivery and refresh the quotation.')
    else:
        # Old settings remain usable until an administrator saves the new form.
        validate_delivery_destination(clinic, destination_state)

    if delivery_mode == 'local' or clinic.shop_distance_pricing_enabled:
        origin = valid_coordinates(
            clinic.latitude,
            clinic.longitude,
        )
        destination = valid_coordinates(
            destination_latitude,
            destination_longitude,
        )

        if origin is None:
            raise HTTPException(
                409,
                "The clinic delivery location is unavailable.",
            )

        if destination is None:
            raise HTTPException(
                422,
                "Select and confirm your delivery location on the map.",
            )

        nearby = float(clinic.shop_nearby_radius_km)
        maximum = float(clinic.shop_max_delivery_radius_km)

        if (
            not isfinite(nearby)
            or not isfinite(maximum)
            or nearby <= 0
            or maximum < nearby
        ):
            raise HTTPException(
                409, "The clinic delivery distances are unavailable."
            )

        distance = straight_line_km(origin, destination)

        # Compare the unrounded distance against the configured limits.
        if distance > maximum:
            raise HTTPException(
                422,
                f"Your delivery location is approximately "
                f"{distance:.1f} km away in a straight line. "
                f"This clinic delivers within {maximum:g} km. "
                "Choose clinic pickup or another clinic.",
            )

        amount = (
            clinic.shop_delivery_fee
            if distance <= nearby
            else clinic.shop_other_state_delivery_fee
        )
        return checked_fee(amount)

    # Existing state-based configuration remains usable during rollout.
    if clinic.state not in MALAYSIAN_STATES:
        raise HTTPException(
            422,
            "The clinic must save a valid state.",
        )

    amount = clinic.shop_delivery_fee

    if destination_state != clinic.state:
        amount = clinic.shop_other_state_delivery_fee

        if amount is None:
            amount = clinic.shop_delivery_fee

    return checked_fee(amount)