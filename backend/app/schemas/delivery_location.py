from typing import Literal
from pydantic import BaseModel, Field, model_validator


class DeliveryLocation(BaseModel):
    delivery_mode: Literal["local", "courier"] | None = None
    delivery_latitude: float | None = Field(
        default=None,
        ge=-90,
        le=90,
        allow_inf_nan=False,
    )
    delivery_longitude: float | None = Field(
        default=None,
        ge=-180,
        le=180,
        allow_inf_nan=False,
    )

    @model_validator(mode="after")
    def validate_coordinate_pair(self):
        latitude_missing = self.delivery_latitude is None
        longitude_missing = self.delivery_longitude is None

        if latitude_missing != longitude_missing:
            raise ValueError(
                "Provide both delivery latitude and longitude."
            )

        if self.delivery_latitude is not None:
            self.delivery_latitude = round(self.delivery_latitude, 6)
            self.delivery_longitude = round(self.delivery_longitude, 6)

        return self