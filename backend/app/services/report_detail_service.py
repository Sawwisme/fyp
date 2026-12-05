
"""Generate read-only clinical, operational and financial report details."""

from datetime import datetime, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select, case, or_

from app.models import (
    Appointment,
    Consultation,
    Treatment,
    TreatmentProgress,
    Prescription,
    FollowupCare,
    Order,
    Payment,
    Transaction,
    ConsultationBill,
    Pet,
    PetOwner,
    User,
    Veterinarian,
    TimeSlot,
)


MYT = ZoneInfo("Asia/Kuala_Lumpur")

FIELDS = {
    "appointments": [
        "appointment_id",
        "appointment_date",
        "appointment_type",
        "status",
    ],
    "consultations": [
        "consultation_id",
        "consultation_date",
        "diagnosis",
        "status",
    ],
    "treatments": [
        "treatment_id",
        "consultation_id",
        "treatment_date",
        "treatment_name",
        "status",
        "description",
    ],
    "prescriptions": [
        "prescription_id",
        "consultation_id",
        "prescription_date",
        "medication_name",
        "dosage",
        "administration_route",
        "frequency",
        "duration",
        "instructions",
    ],
    "followups": [
        "followup_care_id",
        "consultation_id",
        "recommended_date",
        "reason",
        "care_instructions",
        "status",
    ],
    "orders": [
        "order_id",
        "order_date",
        "shipping_method",
        "delivery_state",
        "subtotal",
        "shipping_fee",
        "total_amount",
        "order_status",
    ],
}


def cell(value):
    """Convert database values into report-friendly formats."""

    if value is None:
        return ""

    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)

        return value.astimezone(MYT).strftime(
            "%Y-%m-%d %H:%M:%S MYT"
        )

    if isinstance(value, Decimal):
        return str(value)

    if hasattr(value, "isoformat"):
        return value.isoformat()

    return value


def build_headers(kind):
    """Generate column headers for the selected report type."""

    fields = FIELDS[kind]

    headers = [
        name.replace("_", " ").title()
        for name in fields
    ]

    if kind == "consultations":
        index = fields.index("consultation_date")
        headers[index] += " (MYT)"

    if kind == "orders":
        index = fields.index("order_date")
        headers[index] += " (MYT)"
        headers.append("Owner")
    else:
        headers.extend([
            "Pet",
            "Owner",
            "Veterinarian",
        ])

    if kind == "appointments":
        headers.extend([
            "Start time (MYT)",
            "End time (MYT)",
        ])

    if kind == "treatments":
        headers.append("Effective treatment status")

    return headers


def get_related_details(db, kind, record):
    """Retrieve associated patient, owner and veterinarian details."""

    consultation = None

    if kind in {"treatments", "prescriptions", "followups"}:
        consultation = db.get(
            Consultation,
            record.consultation_id,
        )

    pet_id = (
        getattr(record, "pet_id", None)
        or getattr(consultation, "pet_id", None)
    )

    pet = db.get(Pet, pet_id) if pet_id else None

    owner_id = (
        getattr(record, "pet_owner_id", None)
        or getattr(pet, "pet_owner_id", None)
    )

    owner = (
        db.get(PetOwner, owner_id)
        if owner_id else None
    )

    owner_user = (
        db.get(User, owner.user_id)
        if owner else None
    )

    owner_name = (
        owner_user.full_name if owner_user else ""
    )

    if kind == "orders":
        return [owner_name]

    vet_id = (
        getattr(record, "veterinarian_id", None)
        or getattr(consultation, "veterinarian_id", None)
    )

    veterinarian = (
        db.get(Veterinarian, vet_id)
        if vet_id else None
    )

    vet_user = (
        db.get(User, veterinarian.user_id)
        if veterinarian else None
    )

    return [
        pet.pet_name if pet else "",
        owner_name,
        vet_user.full_name if vet_user else "",
    ]


def get_additional_details(db, kind, record):
    """Retrieve appointment times or effective treatment status."""

    if kind == "appointments":
        slot = db.get(
            TimeSlot,
            record.time_slot_id,
        )

        return [
            cell(slot.start_time) if slot else "",
            cell(slot.end_time) if slot else "",
        ]

    if kind == "treatments":
        progress = db.scalar(
            select(TreatmentProgress)
            .where(
                TreatmentProgress.treatment_id
                == record.treatment_id
            )
        )

        effective_status = (
            progress.status
            if progress and progress.status
            else record.status
        )

        return [effective_status]

    return []


def build_operational_section(db, kind, statement):
    """Generate detailed rows from an existing scoped query."""

    fields = FIELDS[kind]
    headers = build_headers(kind)

    model = statement.column_descriptions[0]["entity"]
    primary_key = model.__mapper__.primary_key[0]

    records = db.scalars(
        statement
        .order_by(None)
        .order_by(primary_key)
    ).unique()

    rows = []

    for record in records:
        row = [
            cell(getattr(record, field))
            for field in fields
        ]

        row.extend(
            get_related_details(db, kind, record)
        )

        row.extend(
            get_additional_details(db, kind, record)
        )

        rows.append(row)

    return {
        "title": kind.title(),
        "headers": headers,
        "rows": rows,
    }


def build_financial_section(
    db,
    clinic_id,
    start,
    end,
    payment_method=None,
    payment_source=None,
):
    """Generate detailed payment and refund transaction records."""

    from app.services.report_service import appointment_scope

    orders = select(Order.order_id).where(
        Order.clinic_id == clinic_id
    )

    bills = select(
        ConsultationBill.consultation_bill_id
    ).where(
        ConsultationBill.clinic_id == clinic_id
    )

    appointments = appointment_scope(
        clinic_id
    ).with_only_columns(
        Appointment.appointment_id
    )

    scope = or_(
        Payment.order_id.in_(orders),

        Payment.consultation_bill_id.in_(bills),

        (
            Payment.payment_purpose == "booking_deposit"
        ) & Payment.appointment_id.in_(appointments),
    )

    source = case(
        (
            Payment.order_id.is_not(None),
            "shop",
        ),
        (
            Payment.consultation_bill_id.is_not(None),
            "consultation_balance",
        ),
        else_="booking_deposit",
    )

    statement = (
        select(
            Transaction,
            Payment,
            source.label("source"),
        )
        .join(
            Payment,
            Payment.payment_id == Transaction.payment_id,
        )
        .where(
            scope,
            Transaction.transaction_status == "completed",
            Transaction.transaction_type.in_([
                "payment",
                "refund",
            ]),
            Transaction.transaction_date >= start,
            Transaction.transaction_date < end,
        )
        .order_by(
            Transaction.transaction_date,
            Transaction.transaction_id,
        )
    )

    if payment_method:
        statement = statement.where(
            Payment.payment_method == payment_method
        )

    if payment_source:
        statement = statement.where(
            source == payment_source
        )

    rows = []

    for transaction, payment, origin in db.execute(statement):
        rows.append([
            transaction.transaction_id,
            payment.payment_id,
            cell(transaction.transaction_date),
            origin,
            payment.payment_method,
            transaction.transaction_type,
            cell(transaction.amount),
            transaction.transaction_status,
            payment.order_id or "",
            payment.consultation_bill_id or "",
            payment.appointment_id or "",
        ])

    headers = [
        "Transaction ID",
        "Payment ID",
        "Recorded at (MYT)",
        "Source",
        "Payment method",
        "Transaction type",
        "Amount (MYR)",
        "Transaction status",
        "Order ID",
        "Bill ID",
        "Appointment ID",
    ]

    return {
        "title": "Collections",
        "headers": headers,
        "rows": rows,
    }


def detail_sections(
    db,
    report_type,
    statements,
    clinic_id,
    start,
    end,
    include_finance,
    payment_method,
    payment_source,
):
    """Generate the requested detailed report sections."""

    sections = []

    selected = (
        list(statements)
        if report_type == "overview"
        else [report_type]
    )

    for kind in selected:

        if kind not in statements:
            continue

        section = build_operational_section(
            db,
            kind,
            statements[kind],
        )

        sections.append(section)

    if include_finance and report_type in {
        "overview",
        "collections",
    }:
        financial_section = build_financial_section(
            db,
            clinic_id,
            start,
            end,
            payment_method,
            payment_source,
        )

        sections.append(financial_section)

    return sections
