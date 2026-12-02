import unittest
from datetime import datetime, timezone
from decimal import Decimal
from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from fastapi import HTTPException

from app.models import Order, Payment, StripeWebhookEvent
from app.services import stripe_reconciliation_service as service
from app import stripe_reconciliation_worker as worker


class StripeReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.order=SimpleNamespace(order_id=381,order_status='pending_payment',total_amount=Decimal('100.00'))
        self.payment=SimpleNamespace(payment_status='pending')
        self.saved=SimpleNamespace(processing_status='pending')
        self.checkout=SimpleNamespace(stripe_session_id='cs_test_real',payment_id=575,amount_cents=10000,
                                      currency='myr',created_at=datetime.now(timezone.utc))
        self.remote=dict(id='cs_test_real',object='checkout.session',livemode=False,mode='payment',
            client_reference_id='381',metadata={'order_id':'381','payment_id':'575'},
            currency='myr',amount_total=10000,status='complete',payment_status='paid')
        self.event=dict(id='evt_real',type='checkout.session.async_payment_succeeded',livemode=False,
                        data={'object':dict(self.remote)})
        self.client=MagicMock()
        self.client.v1.checkout.sessions.retrieve.return_value.to_dict.side_effect=lambda:dict(self.remote)
        event_object=MagicMock();event_object.to_dict.side_effect=lambda:dict(self.event)
        self.client.v1.events.list.return_value.auto_paging_iter.side_effect=lambda:iter([event_object])
        self.db=MagicMock()
        self.db.scalar.return_value=self.checkout
        self.db.get.side_effect=lambda model,key: self.order if model is Order else self.payment if model is Payment else self.saved if model is StripeWebhookEvent else None
        self.session=MagicMock();self.session.return_value.__enter__.return_value=self.db
        self.patches=[patch.object(service,'get_stripe_client',return_value=self.client),
                      patch.object(service,'SessionLocal',self.session),
                      patch.object(service,'save_event'),patch.object(service,'process_event')]
        self.mocks=[p.start() for p in self.patches]
        self.save,self.process=self.mocks[-2:]
        def paid(*args):
            self.order.order_status='paid';self.payment.payment_status='paid';self.saved.processing_status='processed'
        self.process.side_effect=paid

    def tearDown(self):
        for p in reversed(self.patches):p.stop()

    def test_genuine_event_uses_existing_processor(self):
        self.assertTrue(service.reconcile_order(381))
        self.save.assert_called_once_with(self.db,self.event)
        self.process.assert_called_once_with(self.db,'evt_real')

    def test_repeated_check_does_not_process_or_charge_again(self):
        self.assertTrue(service.reconcile_order(381))
        self.assertFalse(service.reconcile_order(381))
        self.save.assert_called_once();self.process.assert_called_once()
        self.client.v1.checkout.sessions.create.assert_not_called()

    def test_unpaid_remote_is_unchanged(self):
        self.remote.update(status='open',payment_status='unpaid')
        self.assertFalse(service.reconcile_order(381))
        self.save.assert_not_called();self.process.assert_not_called()
        self.assertEqual(self.order.order_status,'pending_payment')

    def test_async_payment_still_processing_is_unchanged(self):
        self.remote['payment_status']='unpaid'
        self.assertFalse(service.reconcile_order(381))
        self.save.assert_not_called()

    def test_mismatched_amount_is_rejected(self):
        self.remote['amount_total']=1
        with self.assertRaises(HTTPException):service.reconcile_order(381)
        self.save.assert_not_called()

    def test_wrong_order_or_live_mode_is_rejected(self):
        for key,value in [('client_reference_id','999'),('livemode',True)]:
            original=self.remote[key];self.remote[key]=value
            with self.subTest(key=key):
                with self.assertRaises(HTTPException):service.reconcile_order(381)
            self.remote[key]=original
        self.save.assert_not_called()

    def test_no_genuine_event_does_not_fabricate_one(self):
        self.client.v1.events.list.return_value.auto_paging_iter.side_effect=lambda:iter([])
        self.assertFalse(service.reconcile_order(381))
        self.save.assert_not_called();self.process.assert_not_called()

    def test_unrelated_or_live_events_not_imported(self):
        self.event['data']['object']['id']='cs_test_other'
        self.assertFalse(service.reconcile_order(381))
        self.event['data']['object']['id']='cs_test_real';self.event['livemode']=True
        self.assertFalse(service.reconcile_order(381))
        self.save.assert_not_called()

    def test_network_failure_never_marks_paid(self):
        self.client.v1.checkout.sessions.retrieve.side_effect=RuntimeError('Network unavailable')
        with self.assertRaises(RuntimeError):service.reconcile_order(381)
        self.assertEqual(self.payment.payment_status,'pending')
        self.save.assert_not_called()

    def test_processor_error_leaves_existing_event_retryable(self):
        self.process.side_effect=RuntimeError('Retry required')
        with self.assertRaises(RuntimeError):service.reconcile_order(381)
        self.assertEqual(self.saved.processing_status,'pending')
        self.assertEqual(self.payment.payment_status,'pending')

    def test_cancelled_order_not_reported_as_recovered(self):
        def cancelled(*args):self.order.order_status='cancelled'
        self.process.side_effect=cancelled
        self.assertFalse(service.reconcile_order(381))

    def test_shutdown_skips_network(self):
        stop=Event();stop.set()
        self.assertFalse(service.reconcile_order(381,stop))
        self.client.v1.checkout.sessions.retrieve.assert_not_called()


class ReconciliationWorkerTests(unittest.TestCase):
    def test_failure_does_not_starve_next_order(self):
        db=MagicMock();db.scalars.return_value.all.return_value=[381,382]
        sessions=MagicMock();sessions.return_value.__enter__.return_value=db
        with patch.object(worker,'SessionLocal',sessions),patch.object(worker,'reconcile_order',side_effect=[HTTPException(503,'Unavailable'),True]) as check:
            self.assertEqual(worker.run_pass(Event(),0),382)
            self.assertEqual(check.call_count,2)

    def test_cursor_resets_after_queue_end(self):
        db=MagicMock();db.scalars.return_value.all.return_value=[]
        sessions=MagicMock();sessions.return_value.__enter__.return_value=db
        with patch.object(worker,'SessionLocal',sessions):
            self.assertEqual(worker.run_pass(Event(),999),0)


if __name__=='__main__':unittest.main()
