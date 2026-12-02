from fastapi import HTTPException
from app.states import MALAYSIAN_STATES

EAST = {'Sabah', 'Sarawak', 'W.P. Labuan'}
ZONE_STATES = {
    'peninsular': set(MALAYSIAN_STATES) - EAST,
    'sabah_sarawak': {'Sabah', 'Sarawak'},
    'labuan': {'W.P. Labuan'},
}


def courier_zone(state):
    if state not in MALAYSIAN_STATES:
        raise HTTPException(422, 'Select a valid delivery destination state.')
    return next(zone for zone, states in ZONE_STATES.items() if state in states)


def states_for_zones(zones):
    return sorted({state for zone in zones for state in ZONE_STATES.get(zone, set())})
