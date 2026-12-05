import unittest
from unittest.mock import patch
from fastapi import HTTPException
from app.services import delivery_state_service as service


class DeliveryStateDetectionTests(unittest.TestCase):
    def test_all_states_and_federal_territories(self):
        points = [('Pulau Pinang',5.4141,100.3288),('W.P. Kuala Lumpur',3.139,101.6869),
            ('W.P. Putrajaya',2.9264,101.6964),('W.P. Labuan',5.2831,115.2308),
            ('Johor',1.4927,103.7414),('Kedah',6.1248,100.3678),('Sarawak',1.5533,110.3592),
            ('Sabah',5.9804,116.0735),('Perlis',6.4414,100.1986),('Melaka',2.1896,102.2501),
            ('Negeri Sembilan',2.7258,101.9424),('Pahang',3.8077,103.326),
            ('Kelantan',6.1254,102.2381),('Terengganu',5.3296,103.137),
            ('Perak',4.5975,101.0901),('Selangor',3.1073,101.6067)]
        for state,lat,lon in points:
            with self.subTest(state=state):self.assertEqual(service.detect_state(lat,lon),state)

    def test_unmatched_location_returns_no_suggestion(self):
        self.assertIsNone(service.detect_state(0,0))

    def test_invalid_coordinates_rejected(self):
        for lat,lon in [(float('nan'),100),(91,100),(5,float('inf'))]:
            with self.subTest(lat=lat,lon=lon):
                with self.assertRaises(HTTPException):service.detect_state(lat,lon)

    def test_pin_state_mismatch_is_blocked(self):
        with self.assertRaises(HTTPException) as caught:
            service.validate_pin_state(5.4141,100.3288,'Sabah')
        self.assertEqual(caught.exception.status_code,422)

    def test_matching_pin_state_is_accepted(self):
        service.validate_pin_state(5.4141,100.3288,'Pulau Pinang')

    def test_no_pin_preserves_manual_courier_selection(self):
        service.validate_pin_state(None,None,'Pulau Pinang')

    def test_missing_boundary_data_preserves_manual_fallback(self):
        with patch.object(service,'detect_state',side_effect=HTTPException(503,'Unavailable')):
            service.validate_pin_state(5,100,'Pulau Pinang')

    def test_polygon_holes_and_edges_are_not_guessed(self):
        outer=[[0,0],[10,0],[10,10],[0,10],[0,0]]
        hole=[[4,4],[6,4],[6,6],[4,6],[4,4]]
        with patch.object(service,'boundaries',return_value=[('Test',(0,0,10,10),[outer,hole])]):
            self.assertEqual(service.detect_state(2,2),'Test')
            self.assertIsNone(service.detect_state(5,5))
            self.assertIsNone(service.detect_state(0,5))

    def test_overlapping_state_polygons_require_manual_confirmation(self):
        ring=[[0,0],[10,0],[10,10],[0,10],[0,0]]
        with patch.object(service,'boundaries',return_value=[('One',(0,0,10,10),[ring]),('Two',(0,0,10,10),[ring])]):
            self.assertIsNone(service.detect_state(2,2))


if __name__=='__main__':unittest.main()
