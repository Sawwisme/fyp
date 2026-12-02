import logging
from fastapi import HTTPException
from sqlalchemy import select
from app.database import SessionLocal
from app.models import Order, StripeCheckoutSession
from app.services.stripe_reconciliation_service import reconcile_order

logger = logging.getLogger(__name__)


def run_pass(stop_event, after_id):
    with SessionLocal() as db:
        ids = list(db.scalars(select(Order.order_id)
            .join(StripeCheckoutSession, StripeCheckoutSession.order_id == Order.order_id)
            .where(Order.order_status == 'pending_payment', Order.order_id > after_id,
                   StripeCheckoutSession.stripe_session_id.is_not(None))
            .order_by(Order.order_id).limit(10)).all())
    if not ids:
        return 0
    for order_id in ids:
        if stop_event.is_set():
            return after_id
        try:
            reconcile_order(order_id, stop_event)
        except HTTPException as exc:
            logger.warning('Shop payment reconciliation deferred for order %s (HTTP %s)', order_id, exc.status_code)
        except Exception:
            logger.exception('Shop payment reconciliation failed for order %s; order was not manually marked paid', order_id)
        after_id = order_id
    return after_id


def run_worker(stop_event):
    after_id = 0
    while not stop_event.is_set():
        try:
            after_id = run_pass(stop_event, after_id)
        except Exception:
            logger.exception('Shop payment reconciliation pass failed')
        stop_event.wait(30)
