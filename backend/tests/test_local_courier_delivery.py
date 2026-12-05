from unittest.mock import patch
import unittest
from decimal import Decimal
from types import SimpleNamespace
from fastapi import HTTPException
from pydantic import ValidationError
from app.services.delivery_fee_service import calculate_delivery_fee
from app.services.courier_zone_service import courier_zone, states_for_zones
from app.schemas.checkout import ShopSettingsUpdate, CheckoutQuoteRequest


class LocalCourierDeliveryTests(unittest.TestCase):
    def setUp(self):
        # Pricing tests use synthetic coordinates. Real polygon validation has its own tests.
        self.pin_validation = patch('app.services.delivery_state_service.validate_pin_state')
        self.pin_validation.start()
        self.clinic = SimpleNamespace(
            shop_local_delivery_enabled=True, shop_courier_enabled=True,
            shop_courier_zone_fees={'peninsular': '12.00', 'sabah_sarawak': '25.00'},
            shop_distance_pricing_enabled=True,
            latitude=5.4, longitude=100.3,
            shop_nearby_radius_km=10, shop_max_delivery_radius_km=30,
            shop_delivery_fee=Decimal('5'), shop_other_state_delivery_fee=Decimal('9'),
            shop_delivery_states=['Pulau Pinang'], state='Pulau Pinang')

    def tearDown(self):
        self.pin_validation.stop()

    def fee(self, mode, state='Pulau Pinang', lat=None, lon=None):
        return calculate_delivery_fee(self.clinic, state, lat, lon, delivery_mode=mode)

    def test_courier_does_not_use_local_radius_or_pin(self):
        self.assertEqual(self.fee('courier', 'Sabah', 6, 110), Decimal('25.00'))
        self.assertEqual(self.fee('courier', 'Selangor'), Decimal('12.00'))

    def test_local_uses_nearby_and_outer_fees(self):
        self.assertEqual(self.fee('local', lat=5.4, lon=100.3), Decimal('5.00'))
        self.assertEqual(self.fee('local', lat=5.58, lon=100.3), Decimal('9.00'))

    def test_local_can_cross_a_state_border(self):
        self.assertEqual(self.fee('local', 'Kedah', 5.4, 100.3), Decimal('5.00'))

    def test_local_rejects_outside_radius(self):
        with self.assertRaises(HTTPException): self.fee('local', lat=6, lon=100.3)

    def test_local_requires_valid_pin(self):
        for lat,lon in [(None,None),(float('nan'),100.3),(91,100.3)]:
            with self.subTest(lat=lat):
                with self.assertRaises(HTTPException): self.fee('local',lat=lat,lon=lon)

    def test_courier_requires_enabled_zone_and_method(self):
        with self.assertRaises(HTTPException): self.fee('courier','W.P. Labuan')
        self.clinic.shop_courier_enabled=False
        with self.assertRaises(HTTPException): self.fee('courier')

    def test_local_must_be_enabled(self):
        self.clinic.shop_local_delivery_enabled=False
        with self.assertRaises(HTTPException): self.fee('local',lat=5.4,lon=100.3)

    def test_mode_required_for_new_settings(self):
        with self.assertRaises(HTTPException): self.fee(None,lat=5.4,lon=100.3)

    def test_legacy_setting_still_works(self):
        self.clinic.shop_local_delivery_enabled=False
        self.clinic.shop_courier_enabled=False
        self.assertEqual(self.fee(None,lat=5.4,lon=100.3), Decimal('5.00'))

    def test_invalid_state_rejected_for_courier(self):
        with self.assertRaises(HTTPException): self.fee('courier','unknown')

    def test_zone_mapping(self):
        self.assertEqual(courier_zone('W.P. Labuan'),'labuan')
        self.assertEqual(courier_zone('Sarawak'),'sabah_sarawak')
        self.assertNotIn('Sabah',states_for_zones({'peninsular': 5}))

    def settings(self, **changes):
        values=dict(expected_version=1,pickup_enabled=True,delivery_enabled=True,
                    delivery_fee='5.00',other_state_delivery_fee='9.00',
                    local_delivery_enabled=False,courier_enabled=True,
                    courier_zone_fees={'peninsular':'12.00'})
        values.update(changes)
        return ShopSettingsUpdate(**values)

    def test_settings_derive_coverage_without_state_checkboxes(self):
        settings=self.settings()
        self.assertTrue(settings.delivery_enabled)
        self.assertFalse(settings.distance_pricing_enabled)
        self.assertIn('Selangor',settings.delivery_states)
        self.assertNotIn('Sabah',settings.delivery_states)

    def test_empty_courier_zones_rejected(self):
        with self.assertRaises(ValidationError): self.settings(courier_zone_fees={})

    def test_invalid_zone_or_fee_rejected(self):
        for fees in [{'unknown':'1.00'},{'peninsular':'-1.00'},{'peninsular':'1.234'}]:
            with self.subTest(fees=fees):
                with self.assertRaises(ValidationError): self.settings(courier_zone_fees=fees)

    def test_local_only_needs_no_courier_zone(self):
        settings=self.settings(local_delivery_enabled=True,courier_enabled=False,courier_zone_fees={})
        self.assertTrue(settings.distance_pricing_enabled)
        self.assertTrue(settings.delivery_enabled)

    def test_quote_accepts_delivery_mode(self):
        quote=CheckoutQuoteRequest(expected_cart_version=1,shipping_method='delivery',delivery_mode='courier',delivery_state='Selangor')
        self.assertEqual(quote.delivery_mode,'courier')


if __name__=='__main__': unittest.main()
