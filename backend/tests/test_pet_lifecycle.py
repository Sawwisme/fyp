import unittest
from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import (
    Appointment, DentalAssessmentJob, DentalImage, EmergencyAppointment,
    FollowupCare, Pet, PetOwner, User,
)
from app.services import pet_lifecycle_service as service
from app.services.pet_service import get_pet, list_pets, require_active_pet


class PetLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        tables = {User.__table__, PetOwner.__table__, Pet.__table__, DentalAssessmentJob.__table__}
        for table in Pet.metadata.tables.values():
            if any(fk.target_fullname == "pets.pet_id" for column in table.columns for fk in column.foreign_keys):
                tables.add(table)
        for table in tables:
            table.create(self.engine)
        self.db = Session(self.engine)
        self.user = User(user_id=1, full_name="Owner", email="owner@example.com", password_hash="unused", role="pet_owner", status="active")
        self.db.add(self.user)
        self.db.add_all([PetOwner(pet_owner_id=1, user_id=1), PetOwner(pet_owner_id=2, contact_name="Other owner", contact_phone="0123456789")])
        self.pet = Pet(pet_id=1, pet_owner_id=1, pet_name="Kopi", species="cat")
        self.db.add_all([self.pet, Pet(pet_id=2, pet_owner_id=2, pet_name="Other", species="dog")])
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def archive(self):
        return service.change_archive_status(self.db, self.user, 1, True)

    def assert_blocked(self):
        with self.assertRaises(HTTPException) as raised:
            self.archive()
        self.assertEqual(raised.exception.status_code, 409)
        self.assertFalse(self.db.get(Pet, 1).is_archived)

    def test_archive_restore_and_default_lists(self):
        self.archive()
        self.assertEqual(list_pets(self.db, self.user, 0, 20), [])
        self.assertEqual([p.pet_id for p in list_pets(self.db, self.user, 0, 20, True)], [1])
        self.assertEqual(get_pet(self.db, self.user, 1).pet_name, "Kopi")
        service.change_archive_status(self.db, self.user, 1, False)
        self.assertEqual([p.pet_id for p in list_pets(self.db, self.user, 0, 20)], [1])

    def test_other_owner_cannot_archive_restore_or_delete(self):
        for action in [lambda: service.change_archive_status(self.db, self.user, 2, True),
                       lambda: service.change_archive_status(self.db, self.user, 2, False),
                       lambda: service.delete_unused_pet(self.db, self.user, 2)]:
            with self.assertRaises(HTTPException) as raised:
                action()
            self.assertEqual(raised.exception.status_code, 404)

    def test_active_pet_required_for_new_actions(self):
        self.archive()
        with self.assertRaises(HTTPException):
            get_pet(self.db, self.user, 1, active_only=True)
        with self.assertRaises(HTTPException):
            require_active_pet(self.pet)

    def add_appointment(self, status="confirmed", days=1):
        today = datetime.now(ZoneInfo("Asia/Kuala_Lumpur")).date()
        self.db.add(Appointment(pet_id=1, pet_owner_id=1, time_slot_id=1,
            appointment_type="dental", appointment_date=today + timedelta(days=days), status=status))
        self.db.commit()

    def test_future_booking_blocks_archive(self):
        self.add_appointment()
        self.assert_blocked()

    def test_today_booking_blocks_archive(self):
        self.add_appointment(days=0)
        self.assert_blocked()

    def test_completed_history_is_preserved(self):
        self.add_appointment(status="completed", days=-1)
        self.archive()
        self.assertEqual(self.db.query(Appointment).count(), 1)

    def test_cancelled_booking_does_not_block_archive_but_blocks_delete(self):
        self.add_appointment(status="cancelled")
        self.archive()
        with self.assertRaises(HTTPException):
            service.delete_unused_pet(self.db, self.user, 1)

    def test_pending_followup_blocks_archive_even_if_overdue(self):
        self.db.add(FollowupCare(consultation_id=1, pet_id=1, veterinarian_id=1, status="pending"))
        self.db.commit()
        self.assert_blocked()

    def test_pending_emergency_blocks_archive(self):
        self.db.add(EmergencyAppointment(clinic_id=1, pet_owner_id=1, pet_id=1,
            emergency_reason="Request", approval_status="pending"))
        self.db.commit()
        self.assert_blocked()

    def test_running_scan_blocks_archive(self):
        image = DentalImage(pet_id=1, uploaded_by=1, image_url="test.jpg")
        self.db.add(image)
        self.db.flush()
        self.db.add(DentalAssessmentJob(dental_image_id=image.dental_image_id, status="running"))
        self.db.commit()
        self.assert_blocked()

    def test_scan_history_blocks_delete_and_is_preserved_by_archive(self):
        self.db.add(DentalImage(pet_id=1, uploaded_by=1, image_url="test.jpg"))
        self.db.commit()
        with self.assertRaises(HTTPException):
            service.delete_unused_pet(self.db, self.user, 1)
        self.archive()
        self.assertEqual(self.db.query(DentalImage).count(), 1)

    def test_unused_pet_can_be_permanently_deleted(self):
        self.assertTrue(service.delete_unused_pet(self.db, self.user, 1)["deleted"])
        self.assertIsNone(self.db.get(Pet, 1))
        self.assertIsNotNone(self.db.get(Pet, 2))

    def test_repeated_archive_and_restore_are_idempotent(self):
        self.archive()
        self.archive()
        service.change_archive_status(self.db, self.user, 1, False)
        service.change_archive_status(self.db, self.user, 1, False)
        self.assertFalse(self.db.get(Pet, 1).is_archived)

    def test_old_uploaded_image_cannot_start_new_scan_after_archive(self):
        from app.services import dental_assessment_service
        image = DentalImage(pet_id=1, uploaded_by=1, image_url="test.jpg")
        self.db.add(image)
        self.db.commit()
        self.archive()
        with patch.object(dental_assessment_service, "get_image_path") as file_access:
            with self.assertRaises(HTTPException) as raised:
                dental_assessment_service.queue_assessment(self.db, self.user, image.dental_image_id)
            self.assertEqual(raised.exception.status_code, 409)
            file_access.assert_not_called()
        self.assertEqual(self.db.query(DentalAssessmentJob).count(), 0)


if __name__ == "__main__":
    unittest.main()
