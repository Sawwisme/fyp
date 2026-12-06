"""Owner-scoped lifecycle actions; never cascade medical or financial records."""
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models import (
    Appointment, DentalAssessmentJob, DentalImage, EmergencyAppointment,
    FollowupCare, Pet,
)
from app.services.pet_service import get_pet


def _has_row(db, statement):
    # Current reads are important after waiting for a concurrent booking's pet lock.
    return db.execute(statement.limit(1).with_for_update()).first() is not None


def check_archive_blockers(db, pet_id):
    today = datetime.now(ZoneInfo("Asia/Kuala_Lumpur")).date()
    if _has_row(db, select(Appointment.appointment_id).where(
        Appointment.pet_id == pet_id,
        Appointment.status.notin_(["cancelled", "rejected", "completed"]),
        Appointment.appointment_date >= today,
    )):
        raise HTTPException(409, "Resolve this pet's upcoming appointments before archiving.")
    if _has_row(db, select(FollowupCare.followup_care_id).where(
        FollowupCare.pet_id == pet_id,
        FollowupCare.status.notin_(["completed", "cancelled"]),
    )):
        raise HTTPException(409, "Complete or cancel this pet's active follow-up care before archiving.")
    if _has_row(db, select(EmergencyAppointment.emergency_appointment_id).where(
        EmergencyAppointment.pet_id == pet_id,
        EmergencyAppointment.approval_status == "pending",
    )):
        raise HTTPException(409, "Resolve this pet's pending emergency request before archiving.")
    if _has_row(db, select(DentalAssessmentJob.assessment_job_id).join(
        DentalImage, DentalImage.dental_image_id == DentalAssessmentJob.dental_image_id,
    ).where(DentalImage.pet_id == pet_id, DentalAssessmentJob.status.in_(["queued", "running"]))):
        raise HTTPException(409, "Wait for this pet's current AI assessment to finish before archiving.")


def change_archive_status(db, current_user, pet_id, archived):
    try:
        pet = get_pet(db, current_user, pet_id, lock=True)
        if archived and not pet.is_archived:
            check_archive_blockers(db, pet_id)
        pet.is_archived = archived
        db.commit()
        db.refresh(pet)
        return pet
    except Exception:
        db.rollback()
        raise


def pet_has_links(db, pet_id):
    # Includes conversations, scans, emergency requests and all clinical history.
    for table in sorted(Pet.metadata.tables.values(), key=lambda table: table.name):
        for column in table.columns:
            if any(fk.target_fullname == "pets.pet_id" for fk in column.foreign_keys):
                if _has_row(db, select(column).where(column == pet_id)):
                    return True
    return False


def delete_unused_pet(db, current_user, pet_id):
    try:
        pet = get_pet(db, current_user, pet_id, lock=True)
        if pet_has_links(db, pet_id):
            raise HTTPException(409, "This pet has linked records. Archive the pet to preserve its history.")
        db.delete(pet)
        db.flush()
        db.commit()
        return {"deleted": True, "pet_id": pet_id}
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "This pet has linked records. Archive the pet instead.") from None
    except Exception:
        db.rollback()
        raise
