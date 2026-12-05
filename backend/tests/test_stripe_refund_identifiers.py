import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from fastapi import HTTPException
from app.services import stripe_refund_gateway as gateway


class RefundIdentifierTests(unittest.TestCase):
    def setUp(self):
        self.refund=SimpleNamespace(refund_id=1,refund_amount=Decimal('160.40'),
            gateway_refund_id='pyr_existing',gateway_idempotency_key='same-retry-key',
            gateway_requested_at=datetime.now(timezone.utc)-timedelta(days=2))
        self.payment=SimpleNamespace(payment_id=5,payment_method='online_banking',
            gateway_reference='pi_original',amount=Decimal('160.40'))
        self.order=SimpleNamespace(order_id=378,total_amount=Decimal('160.40'))
        self.intent=dict(id='pi_original',livemode=False,status='succeeded',currency='myr',
            amount=16040,amount_received=16040,metadata={'order_id':'378','payment_id':'5'})
        self.remote=dict(id='pyr_existing',object='refund',payment_intent='pi_original',
            currency='myr',amount=16040,status='succeeded',
            metadata={'refund_id':'1','order_id':'378','payment_id':'5'})
        self.client=MagicMock()
        self.client.v1.payment_intents.retrieve.return_value.to_dict.side_effect=lambda:dict(self.intent)
        self.client.v1.refunds.retrieve.return_value.to_dict.side_effect=lambda:dict(self.remote)
        self.client.v1.refunds.create.return_value.to_dict.side_effect=lambda:{'id':self.remote['id']}
        self.patcher=patch.object(gateway,'get_stripe_client',return_value=self.client)
        self.patcher.start()

    def tearDown(self):self.patcher.stop()

    def resolve(self):return gateway.resolve_stripe_refund(self.refund,self.payment,self.order)

    def test_existing_fpx_refund_retrieved_without_creation(self):
        self.assertEqual(self.resolve()['status'],'succeeded')
        self.client.v1.refunds.create.assert_not_called()

    def test_existing_card_refund_still_supported(self):
        self.refund.gateway_refund_id='re_existing';self.remote['id']='re_existing'
        self.assertEqual(self.resolve()['status'],'succeeded')
        self.client.v1.refunds.create.assert_not_called()

    def test_new_fpx_identifier_is_retained(self):
        self.refund.gateway_refund_id=None
        self.refund.gateway_requested_at=datetime.now(timezone.utc)
        self.resolve()
        self.assertEqual(self.refund.gateway_refund_id,'pyr_existing')
        self.assertEqual(self.client.v1.refunds.create.call_args.kwargs['options']['idempotency_key'],'same-retry-key')

    def test_old_request_without_reference_cannot_create_again(self):
        self.refund.gateway_refund_id=None
        with self.assertRaises(HTTPException):self.resolve()
        self.client.v1.refunds.create.assert_not_called()

    def test_invalid_reference_is_rejected(self):
        self.refund.gateway_refund_id='invalid'
        with self.assertRaises(HTTPException):self.resolve()
        self.client.v1.refunds.create.assert_not_called()

    def test_amount_currency_and_intent_mismatches_still_rejected(self):
        for key,value in [('amount',1),('currency','usd'),('payment_intent','pi_other'),('object','payment_intent')]:
            original=self.remote[key];self.remote[key]=value
            with self.subTest(key=key):
                with self.assertRaises(HTTPException):self.resolve()
            self.remote[key]=original
        self.client.v1.refunds.create.assert_not_called()

    def test_wrong_metadata_still_rejected(self):
        self.remote['metadata']['order_id']='999'
        with self.assertRaises(HTTPException):self.resolve()
        self.client.v1.refunds.create.assert_not_called()


if __name__=='__main__':unittest.main()
