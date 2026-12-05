
"""Read-only operational reports. Collections use the completed transaction ledger."""

from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import select, func, case, or_

from app.models import (
    Appointment, Schedule, TimeSlot, Veterinarian, Consultation,
    Treatment, TreatmentProgress, Prescription, FollowupCare,
    Order, Payment, Transaction, ConsultationBill, User, Clinic,
)
from app.services.admin_profile_service import get_admin_record
from app.services.vet_profile_service import get_profile

MYT = ZoneInfo("Asia/Kuala_Lumpur")

REPORT_TYPES = {
    "overview", "appointments", "consultations", "treatments",
    "prescriptions", "followups", "collections", "orders",
}

REPORT_STATUSES = {
    "appointments": {
        "pending", "pending_payment", "confirmed", "in_progress",
        "completed", "cancelled", "rejected", "no_show",
    },
    "consultations": {"draft", "completed"},
    "treatments": {"planned", "in_progress", "completed", "cancelled"},
    "followups": {"pending", "completed", "cancelled"},
    "orders": {
        "pending_payment", "pending", "paid", "processing",
        "ready_for_pickup", "shipped", "completed", "cancelled",
        "refunded", "expired",
    },
}


def report_options(db, user):
    admin = user.role == "clinic_administrator"
    profile = get_admin_record(db, user) if admin else get_profile(db, user)
    vets = []

    if admin:
        statement = (
            select(Veterinarian.veterinarian_id, User.full_name)
            .join(User)
            .where(Veterinarian.clinic_id == profile.clinic_id)
            .order_by(User.full_name)
        )
        vets = [dict(id=id, name=name) for id, name in db.execute(statement)]

    return dict(veterinarians=vets)


def period(start, end):
    """Validate the reporting period and derive UTC query boundaries."""
    today = datetime.now(MYT).date()
    start = start or today.replace(day=1)
    end = end or today

    if end < start or (end - start).days > 365:
        raise HTTPException(422, "Choose a valid date range of at most 366 days.")

    if start < date(1900, 1, 1) or end == date.max:
        raise HTTPException(422, "Dates are outside the supported range.")

    def utc(value):
        return (
            datetime.combine(value, time.min, MYT)
            .astimezone(timezone.utc)
            .replace(tzinfo=None)
        )

    return start, end, utc(start), utc(end + timedelta(days=1))


def appointment_scope(clinic_id, vet_id=None):
    statement = (
        select(Appointment)
        .join(TimeSlot)
        .join(Schedule)
        .join(Veterinarian, Veterinarian.veterinarian_id == Schedule.veterinarian_id)
        .where(Veterinarian.clinic_id == clinic_id)
    )
    if vet_id is not None:
        statement = statement.where(
            Appointment.veterinarian_id == vet_id,
            Schedule.veterinarian_id == vet_id,
        )
    return statement


def count_rows(db, statement):
    records = statement.order_by(None).subquery()
    return db.scalar(select(func.count()).select_from(records)) or 0


def status_counts(db, statement, column):
    sub = statement.with_only_columns(column.label("status")).order_by(None).subquery()
    grouped = (
        select(sub.c.status, func.count())
        .group_by(sub.c.status)
        .order_by(sub.c.status)
    )
    return [
        dict(status=status or "unknown", count=count)
        for status, count in db.execute(grouped)
    ]


def local_day(db, column):
    if db.get_bind().dialect.name == "sqlite":
        return func.date(column, "+8 hours")
    # Numeric offsets do not require MySQL time-zone tables.
    return func.date(func.convert_tz(column, "+00:00", "+08:00"))


def _resolve_report_scope(db, user, report_type, status, veterinarian_id):
    """Apply role restrictions and validate the optional veterinarian filter."""
    admin = user.role == "clinic_administrator"
    profile = get_admin_record(db, user) if admin else get_profile(db, user)
    clinic_id = profile.clinic_id
    vet_id = None if admin else profile.veterinarian_id

    if report_type not in REPORT_TYPES or (
        not admin and report_type in {"collections", "orders"}
    ):
        raise HTTPException(403, "This report is not available for your account.")

    if status and status not in REPORT_STATUSES.get(report_type, set()):
        raise HTTPException(422, "Choose a valid status for this report.")

    if veterinarian_id is not None:
        if not admin:
            raise HTTPException(
                403, "Veterinarian filters are available to clinic administrators only."
            )
        if report_type in {"collections", "orders"}:
            raise HTTPException(422, "This report cannot be filtered by veterinarian.")

        selected_vet = db.scalar(
            select(Veterinarian).where(
                Veterinarian.clinic_id == clinic_id,
                Veterinarian.veterinarian_id == veterinarian_id,
            )
        )
        if selected_vet is None:
            raise HTTPException(404, "Veterinarian not found in your clinic.")
        vet_id = veterinarian_id

    return admin, clinic_id, vet_id


def _validate_filters(report_type, payment_method, payment_source, shipping_method, medication):
    if payment_method and (
        report_type != "collections"
        or payment_method not in {"card", "online_banking", "cash"}
    ):
        raise HTTPException(422, "Choose a valid payment method for a collections report.")

    if payment_source and (
        report_type != "collections"
        or payment_source not in {"shop", "booking_deposit", "consultation_balance"}
    ):
        raise HTTPException(422, "Choose a valid payment source for a collections report.")

    if shipping_method and (
        report_type != "orders" or shipping_method not in {"pickup", "delivery"}
    ):
        raise HTTPException(422, "Choose pickup or delivery for an orders report.")

    if medication and report_type != "prescriptions":
        raise HTTPException(422, "Medication search applies to prescriptions only.")


def _clinical_queries(clinic_id, vet_id, start, end, utc_start, utc_end):
    """Build clinic-scoped and, where applicable, veterinarian-scoped queries."""
    appts = appointment_scope(clinic_id, vet_id).where(
        Appointment.appointment_date >= start,
        Appointment.appointment_date <= end,
    )
    consults = select(Consultation).where(
        Consultation.clinic_id == clinic_id,
        Consultation.consultation_date >= utc_start,
        Consultation.consultation_date < utc_end,
    )
    if vet_id is not None:
        consults = consults.where(Consultation.veterinarian_id == vet_id)

    # Treatment and prescription dates are their recorded clinical dates.
    clinical_scope = select(Consultation.consultation_id).where(
        Consultation.clinic_id == clinic_id,
        Consultation.status == "completed",
    )
    if vet_id is not None:
        clinical_scope = clinical_scope.where(Consultation.veterinarian_id == vet_id)

    treatments = (
        select(Treatment)
        .outerjoin(TreatmentProgress)
        .where(
            Treatment.consultation_id.in_(clinical_scope),
            Treatment.treatment_date >= start,
            Treatment.treatment_date <= end,
        )
    )
    prescriptions = select(Prescription).where(
        Prescription.consultation_id.in_(clinical_scope),
        Prescription.prescription_date >= start,
        Prescription.prescription_date <= end,
    )
    followups = select(FollowupCare).where(
        FollowupCare.consultation_id.in_(clinical_scope),
        FollowupCare.recommended_date >= start,
        FollowupCare.recommended_date <= end,
    )
    if vet_id is not None:
        followups = followups.where(FollowupCare.veterinarian_id == vet_id)

    return dict(
        appointments=appts,
        consultations=consults,
        treatments=treatments,
        prescriptions=prescriptions,
        followups=followups,
    )


def _apply_clinical_filters(statements, report_type, status, medication):
    if status:
        if report_type == "appointments":
            statements["appointments"] = statements["appointments"].where(
                Appointment.status == status
            )
        elif report_type == "consultations":
            statements["consultations"] = statements["consultations"].where(
                Consultation.status == status
            )
        elif report_type == "treatments":
            statements["treatments"] = statements["treatments"].where(
                func.coalesce(TreatmentProgress.status, Treatment.status) == status
            )
        elif report_type == "followups":
            statements["followups"] = statements["followups"].where(
                FollowupCare.status == status
            )

    if medication and medication.strip():
        escaped = medication.strip().replace("!", "!!").replace("%", "!%").replace("_", "!_")
        pattern = "%" + escaped + "%"
        statements["prescriptions"] = statements["prescriptions"].where(
            Prescription.medication_name.ilike(pattern, escape="!")
        )


def _clinical_summary(db, statements, admin, start, end):
    appts = statements["appointments"]
    consults = statements["consultations"]
    treatments = statements["treatments"]
    prescriptions = statements["prescriptions"]
    followups = statements["followups"]

    patient_ids = (
        appts.with_only_columns(Appointment.pet_id)
        .union(consults.with_only_columns(Consultation.pet_id))
        .subquery()
    )
    appointment_statuses = status_counts(db, appts, Appointment.status)
    consultation_statuses = status_counts(db, consults, Consultation.status)
    treatment_statuses = status_counts(
        db, treatments, func.coalesce(TreatmentProgress.status, Treatment.status)
    )
    followup_statuses = status_counts(db, followups, FollowupCare.status)

    return dict(
        role="admin" if admin else "vet",
        date_from=start,
        date_to=end,
        summary=dict(
            appointments=count_rows(db, appts),
            completed_consultations=sum(
                x["count"] for x in consultation_statuses if x["status"] == "completed"
            ),
            patients=db.scalar(select(func.count()).select_from(patient_ids)) or 0,
            treatments=count_rows(db, treatments),
            prescriptions=count_rows(db, prescriptions),
            followups_due=count_rows(db, followups),
        ),
        appointment_statuses=appointment_statuses,
        consultation_statuses=consultation_statuses,
        treatment_statuses=treatment_statuses,
        followup_statuses=followup_statuses,
    )


def _medication_counts(db, prescriptions):
    names = prescriptions.with_only_columns(Prescription.medication_name.label("name")).subquery()
    grouped_names = db.execute(
        select(names.c.name, func.count().label("count"))
        .group_by(names.c.name)
        .order_by(func.count().desc(), names.c.name)
        .limit(20)
    )
    return [dict(name=name, count=count) for name, count in grouped_names]


def _daily_consultations(db, consults, start, end):
    day = local_day(db, Consultation.consultation_date)
    grouped = db.execute(
        select(day, func.count())
        .where(
            Consultation.consultation_id.in_(
                consults.with_only_columns(Consultation.consultation_id)
            ),
            Consultation.status == "completed",
        )
        .group_by(day)
    ).all()
    consult_days = {str(day): count for day, count in grouped}
    return [
        dict(
            date=(start + timedelta(days=i)).isoformat(),
            consultations=consult_days.get((start + timedelta(days=i)).isoformat(), 0),
        )
        for i in range((end - start).days + 1)
    ]


def _order_query(clinic_id, utc_start, utc_end, report_type, status, shipping_method):
    orders = select(Order).where(
        Order.clinic_id == clinic_id,
        Order.order_date >= utc_start,
        Order.order_date < utc_end,
    )
    if report_type == "orders" and status:
        orders = orders.where(Order.order_status == status)
    if shipping_method:
        orders = orders.where(Order.shipping_method == shipping_method)
    return orders


def build_report(
    db, user, start=None, end=None, report_type="overview",
    status=None, veterinarian_id=None, payment_method=None,
    payment_source=None, shipping_method=None, medication=None,
    include_details=False,
):
    """Generate a report using validated filters and role-scoped queries."""
    start, end, utc_start, utc_end = period(start, end)
    admin, clinic_id, vet_id = _resolve_report_scope(
        db, user, report_type, status, veterinarian_id
    )
    _validate_filters(report_type, payment_method, payment_source, shipping_method, medication)

    statements = _clinical_queries(clinic_id, vet_id, start, end, utc_start, utc_end)
    _apply_clinical_filters(statements, report_type, status, medication)
    result = _clinical_summary(db, statements, admin, start, end)

    clinic = db.get(Clinic, clinic_id)
    vet_name = (
        db.scalar(
            select(User.full_name)
            .join(Veterinarian, Veterinarian.user_id == User.user_id)
            .where(Veterinarian.veterinarian_id == vet_id)
        )
        if vet_id else "All clinic veterinarians"
    )
    result.update(
        report_type=report_type,
        clinic_name=clinic.clinic_name if clinic else "Clinic",
        prepared_by=user.full_name,
        generated_at=datetime.now(timezone.utc),
        filters=dict(
            status=status,
            veterinarian=vet_name,
            payment_method=payment_method,
            payment_source=payment_source,
            shipping_method=shipping_method,
            medication=medication,
        ),
    )

    if report_type == "prescriptions":
        result["medications"] = _medication_counts(db, statements["prescriptions"])
    result["daily"] = _daily_consultations(db, statements["consultations"], start, end)

    if admin:
        # Clinical filters do not expose misleading unfiltered financial summaries.
        if report_type in {"overview", "collections"} and veterinarian_id is None:
            result["financial"] = financial_report(
                db, clinic_id, utc_start, utc_end, payment_method, payment_source
            )
        orders = _order_query(clinic_id, utc_start, utc_end, report_type, status, shipping_method)
        result["summary"]["orders"] = count_rows(db, orders)
        result["order_statuses"] = (
            status_counts(db, orders, Order.order_status) if veterinarian_id is None else None
        )

    if include_details:
        from app.services.report_detail_service import detail_sections

        if admin and veterinarian_id is None:
            statements["orders"] = orders
        result["detail_sections"] = detail_sections(
            db, report_type, statements, clinic_id, utc_start, utc_end,
            admin and veterinarian_id is None, payment_method, payment_source,
        )

    return result


def financial_report(db, clinic_id, start, end, payment_method=None, payment_source=None):
    """Aggregate completed payments and refunds using the transaction ledger."""
    clinic_orders = select(Order.order_id).where(Order.clinic_id == clinic_id)
    clinic_bills = select(ConsultationBill.consultation_bill_id).where(
        ConsultationBill.clinic_id == clinic_id
    )
    clinic_appointments = appointment_scope(clinic_id).with_only_columns(Appointment.appointment_id)

    scope = or_(
        Payment.order_id.in_(clinic_orders),
        Payment.consultation_bill_id.in_(clinic_bills),
        (Payment.payment_purpose == "booking_deposit")
        & Payment.appointment_id.in_(clinic_appointments),
    )
    source = case(
        (Payment.order_id.is_not(None), "shop"),
        (Payment.consultation_bill_id.is_not(None), "consultation_balance"),
        else_="booking_deposit",
    )
    statement = (
        select(
            source.label("source"), Payment.payment_method,
            Transaction.transaction_type, func.sum(Transaction.amount),
        )
        .select_from(Transaction)
        .join(Payment, Payment.payment_id == Transaction.payment_id)
        .where(
            scope,
            Transaction.transaction_status == "completed",
            Transaction.transaction_type.in_(["payment", "refund"]),
            Transaction.transaction_date >= start,
            Transaction.transaction_date < end,
        )
        .group_by(source, Payment.payment_method, Transaction.transaction_type)
    )
    if payment_method:
        statement = statement.where(Payment.payment_method == payment_method)
    if payment_source:
        statement = statement.where(source == payment_source)

    collected = Decimal("0")
    refunded = Decimal("0")
    buckets = {}

    for channel, method, kind, amount in db.execute(statement):
        key = (channel, method)
        bucket = buckets.setdefault(
            key,
            dict(source=channel, method=method, collected=Decimal("0"), refunded=Decimal("0")),
        )
        if kind == "payment":
            collected += amount
            bucket["collected"] += amount
        else:
            refunded += amount
            bucket["refunded"] += amount

    rows = [
        dict(
            source=b["source"],
            method=b["method"],
            collected=str(b["collected"]),
            refunded=str(b["refunded"]),
            net=str(b["collected"] - b["refunded"]),
        )
        for _, b in sorted(buckets.items())
    ]
    return dict(
        collected=str(collected),
        refunded=str(refunded),
        net=str(collected - refunded),
        breakdown=rows,
    )
