from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from app.dependencies import require_roles
from app.models import User
from app.services.delivery_state_service import detect_state

router = APIRouter(prefix='/delivery-location', tags=['Delivery Location'])


class DetectedState(BaseModel):
    state: str | None
    confirmation_required: bool = True
    source: str = 'geoBoundaries / OpenStreetMap'


@router.get('/state', response_model=DetectedState)
def state_for_pin(
    latitude: float = Query(ge=-90, le=90, allow_inf_nan=False),
    longitude: float = Query(ge=-180, le=180, allow_inf_nan=False),
    current_user: User = Depends(require_roles('pet_owner')),
):
    return DetectedState(state=detect_state(latitude,longitude))
