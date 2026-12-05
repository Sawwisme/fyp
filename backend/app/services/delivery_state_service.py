"""Offline state suggestions from licensed Malaysia ADM1 boundaries."""
import json
from functools import lru_cache
from math import isfinite
from pathlib import Path
from fastapi import HTTPException

DATA = Path(__file__).resolve().parents[1] / 'data' / 'malaysia_states.geojson'
ISO_STATES = {
    'MY-01':'Johor', 'MY-02':'Kedah', 'MY-03':'Kelantan', 'MY-04':'Melaka',
    'MY-05':'Negeri Sembilan', 'MY-06':'Pahang', 'MY-07':'Pulau Pinang',
    'MY-08':'Perak', 'MY-09':'Perlis', 'MY-10':'Selangor', 'MY-11':'Terengganu',
    'MY-12':'Sabah', 'MY-13':'Sarawak', 'MY-14':'W.P. Kuala Lumpur',
    'MY-15':'W.P. Labuan', 'MY-16':'W.P. Putrajaya',
}


@lru_cache(maxsize=1)
def boundaries():
    try:
        document = json.loads(DATA.read_text(encoding='utf-8'))
        result = []
        seen = set()
        for feature in document['features']:
            iso = feature['properties']['shapeISO']
            state = ISO_STATES[iso]
            seen.add(iso)
            geometry = feature['geometry']
            if geometry['type'] == 'Polygon':
                polygons = [geometry['coordinates']]
            elif geometry['type'] == 'MultiPolygon':
                polygons = geometry['coordinates']
            else:
                raise ValueError('Unsupported boundary geometry')
            for rings in polygons:
                outer = rings[0]
                bounds = (min(p[0] for p in outer), min(p[1] for p in outer),
                          max(p[0] for p in outer), max(p[1] for p in outer))
                result.append((state, bounds, rings))
        if seen != set(ISO_STATES):
            raise ValueError('Incomplete Malaysia boundary data')
        return result
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        raise HTTPException(503, 'State detection is unavailable. Select the destination state manually.') from None


def ring_position(x, y, ring):
    """True inside, False outside, None on an uncertain boundary."""
    inside = False
    tolerance = 1e-7
    for i in range(len(ring)):
        ax, ay = ring[i-1][:2]
        bx, by = ring[i][:2]
        dx, dy = bx-ax, by-ay
        if min(ax,bx)-tolerance <= x <= max(ax,bx)+tolerance and min(ay,by)-tolerance <= y <= max(ay,by)+tolerance:
            cross = abs((x-ax)*dy-(y-ay)*dx)
            if cross <= tolerance * max(abs(dx),abs(dy),tolerance):
                return None
        if (ay > y) != (by > y) and x < (bx-ax)*(y-ay)/(by-ay)+ax:
            inside = not inside
    return inside


def detect_state(latitude, longitude):
    try:
        latitude, longitude = float(latitude), float(longitude)
    except (ValueError, TypeError, OverflowError):
        raise HTTPException(422, 'Select valid map coordinates.') from None
    if not isfinite(latitude) or not isfinite(longitude) or not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        raise HTTPException(422, 'Select valid map coordinates.')
    latitude, longitude = round(latitude, 6), round(longitude, 6)
    matches = set()
    for state, box, rings in boundaries():
        if not box[0] <= longitude <= box[2] or not box[1] <= latitude <= box[3]:
            continue
        outer = ring_position(longitude,latitude,rings[0])
        if outer is None:
            return None
        if not outer:
            continue
        in_hole = False
        for hole in rings[1:]:
            position = ring_position(longitude,latitude,hole)
            if position is None:
                return None
            if position:
                in_hole = True
                break
        if not in_hole:
            matches.add(state)
    return next(iter(matches)) if len(matches) == 1 else None


def validate_pin_state(latitude, longitude, selected_state):
    if latitude is None or longitude is None:
        return
    try:
        detected = detect_state(latitude, longitude)
    except HTTPException as exc:
        if exc.status_code == 503:
            return  # Manual confirmation remains usable if local data is missing.
        raise
    if detected is not None and selected_state != detected:
        raise HTTPException(422, f'The delivery pin is in {detected}. Confirm the pin and destination state again.')
