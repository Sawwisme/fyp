"""Recover missed shop-payment events using Stripe's authenticated Events API."""
import logging
from datetime import datetime, timedelta, timezone
from sqlalchemy import select
from app.database import SessionLocal
from app.models import Order, Payment, StripeCheckoutSession, StripeWebhookEvent
from app.services.stripe_gateway import get_stripe_client
from app.services.stripe_reservation_service import validate_remote_session
from app.services.stripe_webhook_service import save_event
from app.services.stripe_event_processor import process_event

logger = logging.getLogger(__name__)
EVENT_TYPES = ('checkout.session.async_payment_succeeded', 'checkout.session.completed')
MAX_EVENTS_PER_TYPE = 1000


def find_paid_event(client, session_id, created_at, stop_event=None):
    now = datetime.now(timezone.utc)
    earliest = now - timedelta(days=29)
    if created_at is not None:
        created_at = created_at.replace(tzinfo=timezone.utc) if created_at.tzinfo is None else created_at
        earliest = max(earliest, created_at - timedelta(minutes=5))
    for event_type in EVENT_TYPES:
        if stop_event is not None and stop_event.is_set():
            return None
        listing = client.v1.events.list({'type': event_type, 'limit': 100,
            'created': {'gte': int(earliest.timestamp())}})
        for index, event in enumerate(listing.auto_paging_iter()):
            if stop_event is not None and stop_event.is_set():
                return None
            if index >= MAX_EVENTS_PER_TYPE:
                break
            data = event.to_dict()
            obj = (data.get('data') or {}).get('object') or {}
            if (data.get('livemode') is False and data.get('type') == event_type
                    and obj.get('id') == session_id and obj.get('object') == 'checkout.session'):
                return data
    return None


def reconcile_order(order_id, stop_event=None):
    if stop_event is not None and stop_event.is_set():
        return False
    client = get_stripe_client()
    with SessionLocal() as db:
        order = db.get(Order, order_id)
        if order is None or order.order_status != 'pending_payment':
            return False
        checkout = db.scalar(select(StripeCheckoutSession).where(
            StripeCheckoutSession.order_id == order_id))
        if checkout is None or not checkout.stripe_session_id:
            return False
        session_id = checkout.stripe_session_id
        created_at = checkout.created_at
        payment_id = checkout.payment_id
        remote = client.v1.checkout.sessions.retrieve(session_id).to_dict()
        validate_remote_session(remote, checkout, order)
        paid = remote.get('status') == 'complete' and remote.get('payment_status') == 'paid'
        db.rollback()
    if not paid:
        return False
    event = find_paid_event(client, session_id, created_at, stop_event)
    if event is None:
        logger.warning('Paid shop order %s has no matching event in the bounded recent Stripe search; manual review may be needed', order_id)
        return False
    if stop_event is not None and stop_event.is_set():
        return False
    # API-authenticated event, not a fabricated event or a client-provided status.
    # Unique event IDs and the existing processor handle webhook/recovery races.
    with SessionLocal() as db:
        save_event(db, event)
    with SessionLocal() as db:
        process_event(db, event['id'])
    with SessionLocal() as db:
        order = db.get(Order, order_id)
        payment = db.get(Payment, payment_id)
        saved_event = db.get(StripeWebhookEvent, event['id'])
        confirmed = (order is not None and payment is not None
            and payment.payment_status == 'paid'
            and order.order_status in {'paid', 'processing', 'ready_for_pickup', 'shipped', 'completed'}
            and saved_event is not None and saved_event.processing_status == 'processed')
    if confirmed:
        logger.info('Recovered missed Stripe payment for shop order %s', order_id)
    return confirmed
