from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Clinic, User
from app.schemas.checkout import (
    ShopSettingsResponse,
    ShopSettingsUpdate,
    CheckoutQuoteRequest,
    CheckoutQuoteResponse,
)
from app.services.admin_profile_service import get_admin_record
from decimal import Decimal

from app.services.delivery_coverage_service import (
    validate_delivery_destination,
)

from app.services.cart_service import _build_cart
from app.services.pet_service import get_owner_profile
from app.services.checkout_selection_service import (
    select_checkout_items,
)

from app.services.delivery_fee_service import calculate_delivery_fee

def _settings_response(clinic: Clinic):
    return ShopSettingsResponse(
        local_delivery_enabled=clinic.shop_local_delivery_enabled,
        courier_enabled=clinic.shop_courier_enabled,
        courier_zone_fees=clinic.shop_courier_zone_fees or {},
        clinic_id=clinic.clinic_id,
        clinic_name=clinic.clinic_name,
        pickup_enabled=clinic.shop_pickup_enabled,
        delivery_enabled=clinic.shop_delivery_enabled,
        delivery_fee=clinic.shop_delivery_fee,
                other_state_delivery_fee=(
            clinic.shop_other_state_delivery_fee
            if clinic.shop_other_state_delivery_fee is not None
            else clinic.shop_delivery_fee
        ),
        pickup_address=clinic.address,
        version=clinic.shop_version,
        delivery_states=list(clinic.shop_delivery_states or []),
        distance_pricing_enabled=clinic.shop_distance_pricing_enabled,
        nearby_radius_km=clinic.shop_nearby_radius_km,
        max_delivery_radius_km=clinic.shop_max_delivery_radius_km,
    )


def get_admin_shop_settings(
    db: Session,
    current_user: User,
):
    administrator = get_admin_record(db, current_user)

    clinic = db.scalar(
        select(Clinic)
        .where(
            Clinic.clinic_id == administrator.clinic_id,
            Clinic.status == "active",
        )
    )

    if clinic is None:
        raise HTTPException(404, "Clinic shop unavailable.")

    return _settings_response(clinic)


def update_shop_settings(
    db: Session,
    current_user: User,
    data: ShopSettingsUpdate,
):
    try:
        administrator = get_admin_record(db, current_user)

        clinic = db.scalar(
            select(Clinic)
            .where(
                Clinic.clinic_id == administrator.clinic_id,
                Clinic.status == "active",
            )
            .execution_options(populate_existing=True)
            .with_for_update()
        )

        if clinic is None:
            raise HTTPException(404, "Clinic shop unavailable.")

        if clinic.shop_version != data.expected_version:
            raise HTTPException(
                409,
                "Shop settings changed. Reload before saving.",
            )

        if data.pickup_enabled and not (clinic.address or "").strip():
            raise HTTPException(
                422,
                "Save the clinic address in your profile "
                "before enabling pickup.",
            )

        if data.local_delivery_enabled is not None:
            clinic.shop_local_delivery_enabled = data.local_delivery_enabled
            clinic.shop_courier_enabled = data.courier_enabled
            clinic.shop_courier_zone_fees = {
                zone: format(amount, '.2f')
                for zone, amount in data.courier_zone_fees.items()
            }

        if data.distance_pricing_enabled:
            from math import isfinite

            latitude = clinic.latitude
            longitude = clinic.longitude

            if (
                latitude is None
                or longitude is None
                or not isfinite(float(latitude))
                or not isfinite(float(longitude))
                or not -90 <= float(latitude) <= 90
                or not -180 <= float(longitude) <= 180
            ):
                raise HTTPException(
                    422,
                    "Save valid clinic map coordinates before "
                    "enabling distance-based delivery.",
                )

        clinic.shop_distance_pricing_enabled = (
            data.distance_pricing_enabled
        )
        clinic.shop_nearby_radius_km = data.nearby_radius_km
        clinic.shop_max_delivery_radius_km = (
            data.max_delivery_radius_km
        )

        clinic.shop_pickup_enabled = data.pickup_enabled
        clinic.shop_delivery_enabled = data.delivery_enabled
        clinic.shop_delivery_fee = data.delivery_fee
        if data.other_state_delivery_fee is not None:
            clinic.shop_other_state_delivery_fee = (
                data.other_state_delivery_fee
            )
        elif clinic.shop_other_state_delivery_fee is None:
            clinic.shop_other_state_delivery_fee = data.delivery_fee
        clinic.shop_delivery_states = list(data.delivery_states)
        clinic.shop_version += 1
        clinic.updated_at = datetime.now(
            timezone.utc
        ).replace(tzinfo=None)

        db.flush()
        result = _settings_response(clinic)

        db.commit()
        return result

    except Exception:
        db.rollback()
        raise

def get_owner_shop_settings(
    db: Session,
    current_user: User,
    clinic_id: int,
):
    get_owner_profile(db, current_user)

    clinic = db.scalar(
        select(Clinic)
        .where(
            Clinic.clinic_id == clinic_id,
            Clinic.status == "active",
        )
    )

    if clinic is None:
        raise HTTPException(404, "Clinic shop unavailable.")

    return _settings_response(clinic)


def get_checkout_quote(
    db: Session,
    current_user: User,
    clinic_id: int,
    data: CheckoutQuoteRequest,
):
    owner = get_owner_profile(db, current_user)

    clinic = db.scalar(
        select(Clinic)
        .where(
            Clinic.clinic_id == clinic_id,
            Clinic.status == "active",
        )
    )

    if clinic is None:
        raise HTTPException(404, "Clinic shop unavailable.")

    cart = _build_cart(db, owner.pet_owner_id, clinic)

    if cart.version != data.expected_cart_version:
        raise HTTPException(
            409,
            "Your cart changed. Return to the cart and review it.",
        )

    selected_items = select_checkout_items(
        cart.items,
        data.selected_product_ids,
    )

    if not selected_items:
        raise HTTPException(422, "Your cart is empty.")

    problems = []

    for item in selected_items:
        if item.available:
            continue

        if item.stock_quantity < item.quantity:
            problems.append(
                f"{item.product_name}: you selected "
                f"{item.quantity}, but only "
                f"{item.stock_quantity} remain."
            )
        else:
            problems.append(
                f"{item.product_name}: this product "
                "is currently unavailable."
            )

    if problems:
        message = (
            "Return to your cart and update these items:\n"
            + "\n".join(f"• {problem}" for problem in problems[:3])
        )

        if len(problems) > 3:
            message += (
                f"\n• {len(problems) - 3} more item(s) "
                "also need attention."
            )

        raise HTTPException(409, message)

    subtotal = sum(
        (item.line_total for item in selected_items),
        Decimal("0.00"),
    )

    if data.shipping_method == "pickup":
        if not clinic.shop_pickup_enabled:
            raise HTTPException(
                409,
                "This clinic is not accepting pickup orders right now. "
                "Choose delivery if available, or try again later.",
            )

        if not (clinic.address or "").strip():
            raise HTTPException(
                409,
                "The clinic has not configured its pickup address.",
            )

        fee = Decimal("0.00")
        pickup_address = clinic.address
    else:
        if not clinic.shop_delivery_enabled:
            raise HTTPException(
                409,
                "This clinic is not accepting delivery orders right now. "
                "Choose clinic pickup if available.",
            )

        
        fee = calculate_delivery_fee(
            clinic,
            data.delivery_state,
            data.delivery_latitude,
            data.delivery_longitude,
            delivery_mode=data.delivery_mode,
        )
        pickup_address = None

    total = subtotal + fee

    if total > Decimal("99999999.99"):
        raise HTTPException(
            422,
            "Reduce your cart quantity. The total is too large.",
        )

    return CheckoutQuoteResponse(
        delivery_mode=data.delivery_mode if data.shipping_method == "delivery" else None,
        clinic_id=clinic_id,
        clinic_name=clinic.clinic_name,
        cart_version=cart.version,
        settings_version=clinic.shop_version,
        shipping_method=data.shipping_method,
                delivery_state=(
            data.delivery_state
            if data.shipping_method == "delivery"
            else None
        ),
        pickup_address=pickup_address,
        items=selected_items,
        subtotal=subtotal,
        shipping_fee=fee,
        total_amount=total,
    )