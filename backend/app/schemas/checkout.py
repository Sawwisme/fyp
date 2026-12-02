from decimal import Decimal
from typing import Literal

from pydantic import field_validator
from app.states import MALAYSIAN_STATES

from app.schemas.cart import CartItemResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from app.schemas.checkout_selection import CheckoutSelection
from app.schemas.delivery_location import DeliveryLocation

class ShopSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    local_delivery_enabled: bool | None = Field(default=None, strict=True)
    courier_enabled: bool | None = Field(default=None, strict=True)
    courier_zone_fees: dict[Literal['peninsular', 'sabah_sarawak', 'labuan'], Decimal] = Field(default_factory=dict)

    @field_validator('courier_zone_fees')
    @classmethod
    def validate_courier_fees(cls, values):
        for amount in values.values():
            if not amount.is_finite() or amount < 0 or amount > Decimal('99999999.99') or amount != amount.quantize(Decimal('0.01')):
                raise ValueError('Enter valid courier fees with at most two decimal places.')
        return values

    @model_validator(mode='before')
    @classmethod
    def normalize_delivery_methods(cls, values):
        if not isinstance(values, dict):
            return values
        if 'local_delivery_enabled' not in values and 'courier_enabled' not in values:
            return values
        values = dict(values)
        local = values.get('local_delivery_enabled')
        courier = values.get('courier_enabled')
        if type(local) is not bool or type(courier) is not bool:
            raise ValueError('Specify both local and courier delivery settings.')
        fees = values.get('courier_zone_fees') or {}
        if courier and not fees:
            raise ValueError('Enable at least one courier zone and enter its fee.')
        from app.services.courier_zone_service import states_for_zones
        values['delivery_enabled'] = local or courier
        values['distance_pricing_enabled'] = local
        values['delivery_states'] = list(MALAYSIAN_STATES) if local else states_for_zones(fees if courier else {})
        return values

    expected_version: int = Field(ge=1, le=2147483647)
    pickup_enabled: bool = Field(strict=True)
    delivery_enabled: bool = Field(strict=True)
    delivery_fee: Decimal = Field(
        ge=0,
        max_digits=10,
        decimal_places=2,
    )

    delivery_states: list[str] = Field(
        default_factory=list,
        max_length=16,
    )

    other_state_delivery_fee: Decimal | None = Field(
        default=None,
        ge=0,
        max_digits=10,
        decimal_places=2,
    )

    distance_pricing_enabled: bool = Field(
        default=False,
        strict=True,
    )
    nearby_radius_km: Decimal = Field(
        default=Decimal("10.00"),
        gt=0,
        le=1000,
        max_digits=7,
        decimal_places=2,
    )
    max_delivery_radius_km: Decimal = Field(
        default=Decimal("30.00"),
        gt=0,
        le=1000,
        max_digits=7,
        decimal_places=2,
    )

    @model_validator(mode="after")
    def validate_distance_settings(self):
        if self.max_delivery_radius_km < self.nearby_radius_km:
            raise ValueError(
                "Maximum delivery distance must be at least "
                "the nearby delivery radius."
            )

        if (
            self.distance_pricing_enabled
            and self.other_state_delivery_fee is None
        ):
            raise ValueError("Enter the outer-zone delivery fee.")

        return self

    @field_validator("delivery_states")
    @classmethod
    def validate_delivery_states(cls, values):
        if any(value not in MALAYSIAN_STATES for value in values):
            raise ValueError("Select valid delivery states.")

        return sorted(set(values))

    @model_validator(mode="after")
    def require_fulfilment_method(self):
        if not self.pickup_enabled and not self.delivery_enabled:
            raise ValueError("Enable pickup, delivery, or both.")

        if self.delivery_enabled and not self.delivery_states:
            raise ValueError(
                "Select at least one delivery destination state."
            )
        
        return self


class ShopSettingsResponse(BaseModel):
    local_delivery_enabled: bool = False
    courier_enabled: bool = False
    courier_zone_fees: dict[str, Decimal] = Field(default_factory=dict)
    clinic_id: int
    clinic_name: str
    pickup_enabled: bool
    delivery_enabled: bool
    delivery_fee: Decimal
    pickup_address: str | None
    version: int
    delivery_states: list[str] = Field(default_factory=list)
    other_state_delivery_fee: Decimal | None = None
    distance_pricing_enabled: bool = False
    nearby_radius_km: Decimal = Decimal("10.00")
    max_delivery_radius_km: Decimal = Decimal("30.00")

class CheckoutQuoteRequest(CheckoutSelection, DeliveryLocation):
    model_config = ConfigDict(extra="forbid")

    expected_cart_version: int = Field(
        ge=0,
        le=2147483647,
        strict=True,
    )
    shipping_method: Literal["pickup", "delivery"]

    delivery_state: str | None = Field(
        default=None,
        max_length=50,
    )


class CheckoutQuoteResponse(BaseModel):
    delivery_mode: str | None = None
    clinic_id: int
    clinic_name: str
    cart_version: int
    settings_version: int
    shipping_method: Literal["pickup", "delivery"]
    pickup_address: str | None
    items: list[CartItemResponse]
    subtotal: Decimal
    shipping_fee: Decimal
    total_amount: Decimal
    delivery_state: str | None = None