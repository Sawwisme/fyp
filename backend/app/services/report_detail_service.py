"""Read-only detail sections from the existing report's scoped statements."""
from datetime import datetime, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo
from sqlalchemy import select, case, or_
from app.models import (Appointment, Consultation, Treatment, TreatmentProgress,
    Prescription, FollowupCare, Order, Payment, Transaction, ConsultationBill,
    Pet, PetOwner, User, Veterinarian, TimeSlot)

MYT = ZoneInfo('Asia/Kuala_Lumpur')
FIELDS = {
    'appointments': ['appointment_id', 'appointment_date', 'appointment_type', 'status'],
    'consultations': ['consultation_id', 'consultation_date', 'diagnosis', 'status'],
    'treatments': ['treatment_id', 'consultation_id', 'treatment_date', 'treatment_name', 'status', 'description'],
    'prescriptions': ['prescription_id', 'consultation_id', 'prescription_date', 'medication_name',
                      'dosage', 'administration_route', 'frequency', 'duration', 'instructions'],
    'followups': ['followup_care_id', 'consultation_id', 'recommended_date', 'reason', 'care_instructions', 'status'],
    'orders': ['order_id', 'order_date', 'shipping_method', 'delivery_state', 'subtotal', 'shipping_fee', 'total_amount', 'order_status'],
}


def cell(value):
    if value is None:
        return ''
    if isinstance(value, datetime):
        value = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
        return value.astimezone(MYT).strftime('%Y-%m-%d %H:%M:%S MYT')
    if isinstance(value, Decimal):
        return str(value)
    return value.isoformat() if hasattr(value, 'isoformat') else value


def detail_sections(db, report_type, statements, clinic_id, start, end,
                    include_finance, payment_method, payment_source):
    sections = []
    selected = list(statements) if report_type == 'overview' else [report_type]
    for kind in selected:
        if kind not in statements:
            continue
        fields = FIELDS[kind]
        headers = [name.replace('_', ' ').title() for name in fields]
        if kind == 'consultations':
            headers[fields.index('consultation_date')] += ' (MYT)'
        if kind == 'orders':
            headers[fields.index('order_date')] += ' (MYT)'
        headers += ['Pet', 'Owner', 'Veterinarian'] if kind != 'orders' else ['Owner']
        if kind == 'appointments':
            headers += ['Start time (MYT)', 'End time (MYT)']
        if kind == 'treatments':
            headers += ['Effective treatment status']
        rows = []
        # Stable ordering; no pagination or top-20 truncation.
        statement = statements[kind]
        model = statement.column_descriptions[0]['entity']
        pk = model.__mapper__.primary_key[0]
        for record in db.scalars(statement.order_by(None).order_by(pk)).unique():
            row = [cell(getattr(record, field)) for field in fields]
            consultation = (db.get(Consultation, record.consultation_id)
                            if kind in {'treatments', 'prescriptions', 'followups'} else None)
            pet_id = getattr(record, 'pet_id', None) or getattr(consultation, 'pet_id', None)
            pet = db.get(Pet, pet_id) if pet_id else None
            owner_id = getattr(record, 'pet_owner_id', None) or getattr(pet, 'pet_owner_id', None)
            owner = db.get(PetOwner, owner_id) if owner_id else None
            owner_user = db.get(User, owner.user_id) if owner else None
            if kind == 'orders':
                row += [owner_user.full_name if owner_user else '']
            else:
                vet_id = getattr(record, 'veterinarian_id', None) or getattr(consultation, 'veterinarian_id', None)
                vet = db.get(Veterinarian, vet_id) if vet_id else None
                vet_user = db.get(User, vet.user_id) if vet else None
                row += [pet.pet_name if pet else '', owner_user.full_name if owner_user else '',
                        vet_user.full_name if vet_user else '']
            if kind == 'appointments':
                slot = db.get(TimeSlot, record.time_slot_id)
                row += [cell(slot.start_time) if slot else '', cell(slot.end_time) if slot else '']
            if kind == 'treatments':
                progress = db.scalar(select(TreatmentProgress).where(
                    TreatmentProgress.treatment_id == record.treatment_id))
                row.append(progress.status if progress and progress.status else record.status)
            rows.append(row)
        sections.append(dict(title=kind.title(), headers=headers, rows=rows))

    if include_finance and report_type in {'overview', 'collections'}:
        from app.services.report_service import appointment_scope
        orders = select(Order.order_id).where(Order.clinic_id == clinic_id)
        bills = select(ConsultationBill.consultation_bill_id).where(ConsultationBill.clinic_id == clinic_id)
        appointments = appointment_scope(clinic_id).with_only_columns(Appointment.appointment_id)
        scope = or_(Payment.order_id.in_(orders), Payment.consultation_bill_id.in_(bills),
            (Payment.payment_purpose == 'booking_deposit') & Payment.appointment_id.in_(appointments))
        source = case((Payment.order_id.is_not(None), 'shop'),
                      (Payment.consultation_bill_id.is_not(None), 'consultation_balance'), else_='booking_deposit')
        statement = (select(Transaction, Payment, source.label('source'))
            .join(Payment, Payment.payment_id == Transaction.payment_id)
            .where(scope, Transaction.transaction_status == 'completed',
                Transaction.transaction_type.in_(['payment', 'refund']),
                Transaction.transaction_date >= start, Transaction.transaction_date < end)
            .order_by(Transaction.transaction_date, Transaction.transaction_id))
        if payment_method:
            statement = statement.where(Payment.payment_method == payment_method)
        if payment_source:
            statement = statement.where(source == payment_source)
        rows = [[t.transaction_id, p.payment_id, cell(t.transaction_date), origin,
                 p.payment_method, t.transaction_type, cell(t.amount), t.transaction_status,
                 p.order_id or '', p.consultation_bill_id or '', p.appointment_id or '']
                for t, p, origin in db.execute(statement)]
        sections.append(dict(title='Collections', headers=['Transaction ID', 'Payment ID',
            'Recorded at (MYT)', 'Source', 'Payment method', 'Transaction type', 'Amount (MYR)',
            'Transaction status', 'Order ID', 'Bill ID', 'Appointment ID'], rows=rows))
    return sections
