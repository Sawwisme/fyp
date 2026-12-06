import unittest
from datetime import datetime, date, time
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app.models import (Clinic, ClinicWorkingHour, User, Veterinarian, Schedule,
    TimeSlot, Appointment, VeterinarianAbsence, ChatbotMessage)
from app.services import chatbot_clinic_service as service
from app.clinic_time import CLINIC_TIMEZONE


class FixedDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        value = cls(2030, 1, 7, 8, tzinfo=CLINIC_TIMEZONE)
        return value.astimezone(tz) if tz else value.replace(tzinfo=None)


class ClinicContextTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        for model in [User, Clinic, Veterinarian, ClinicWorkingHour, Schedule,
                      TimeSlot, Appointment, VeterinarianAbsence, ChatbotMessage]:
            model.__table__.create(self.engine)
        self.db = Session(self.engine)
        self.clinic = Clinic(clinic_id=1, clinic_code='C1', clinic_name='Pet Wellness Veterinary Clinic', state='Pulau Pinang', status='active')
        self.other = Clinic(clinic_id=2, clinic_code='C2', clinic_name='Pets Health Veterinary Clinic and Surgery', state='Selangor', status='active')
        user = User(user_id=1, full_name='Veterinarian One', email='vet@example.com', password_hash='unused', role='veterinarian', status='active')
        vet = Veterinarian(veterinarian_id=1,user_id=1,clinic_id=1,registration_number='TEST-1',approval_status='approved')
        self.db.add_all([self.clinic,self.other,user,vet])
        self.db.add(ClinicWorkingHour(clinic_id=1,weekday=0,start_time=time(9),end_time=time(18)))
        self.db.flush()
        self.conversation = SimpleNamespace(conversation_id=10,pet_id=3,booking_draft=None,status='active')
        self.clock = patch.object(service,'datetime',FixedDatetime)
        self.clock.start()

    def tearDown(self):
        self.clock.stop()
        self.db.close()
        self.engine.dispose()

    def remember(self, clinic_id=1, pet_id=3, conversation_id=10, intent='clinic_operations'):
        self.db.add(ChatbotMessage(conversation_id=conversation_id,sender_type='assistant',message_text='Saved reply',
            response_metadata={'intent':intent,'clinic_context':{'clinic_id':clinic_id,'pet_id':pet_id}}))
        self.db.flush()

    def reply(self, question, language='en'):
        return service.clinic_operation_reply(self.db,question,language,self.conversation)

    def test_generic_open_hour_question_requests_clinic_instead_of_fallback(self):
        result = self.reply('what is the open hour of the clinic')
        self.assertEqual(result['intent'], 'clinic_operations')
        self.assertIsNone(result['clinic_context'])
        self.assertIn('Which clinic', result['reply'])
        self.assertIn(self.clinic.clinic_name, result['reply'])
        self.assertIn(self.other.clinic_name, result['reply'])

    def test_singular_opening_hour_and_operating_variants(self):
        for question in ['clinic opening hour', 'clinic operating time',
                         'clinic closing time', 'clinic operation hour']:
            with self.subTest(question=question):
                self.assertEqual(self.reply(question)['intent'], 'clinic_operations')

    def test_open_hour_uses_selected_clinic_context(self):
        self.remember()
        result = self.reply('what is the open hour of the clinic')
        self.assertEqual(result['clinic_context']['clinic_id'], 1)
        self.assertIn('09:00', result['reply'])
        self.assertIn('18:00', result['reply'])

    def test_generic_hours_questions_in_malay_and_chinese(self):
        for question, language in [('waktu operasi klinik', 'ms'), ('诊所营业时间', 'zh')]:
            with self.subTest(language=language):
                result = self.reply(question, language)
                self.assertEqual(result['intent'], 'clinic_operations')
                self.assertIsNone(result['clinic_context'])

    def test_named_clinic_creates_context(self):
        result=self.reply('What are Pet Wellness clinic hours?')
        self.assertEqual(result['clinic_context'],{'clinic_id':1,'pet_id':3})

    def test_sunday_followup_uses_saved_clinic_without_inventing_closure(self):
        self.remember()
        result=self.reply('What about Sunday?')
        self.assertIn('Pet Wellness',result['reply'])
        self.assertIn('No opening hours recorded',result['reply'])

    def test_clinic_switch_uses_new_name(self):
        self.remember()
        self.assertEqual(self.reply('Pets Health clinic address')['clinic_context']['clinic_id'],2)

    def test_unknown_explicit_clinic_does_not_reuse_old(self):
        self.remember()
        self.assertIsNone(self.reply('What are Missing Clinic opening hours?')['clinic_context'])

    def test_different_conversation_does_not_recall(self):
        self.remember(conversation_id=99)
        self.assertIsNone(self.reply('What about Sunday?'))

    def test_different_pet_does_not_recall(self):
        self.remember(pet_id=999)
        self.assertIsNone(self.reply('What about Sunday?'))

    def test_reset_and_safety_are_recall_boundaries(self):
        self.remember()
        self.remember(intent='conversation_reset')
        self.assertIsNone(self.reply('What about Sunday?'))
        self.remember(intent='urgent')
        self.assertIsNone(self.reply('What about Sunday?'))

    def test_unrelated_question_is_not_intercepted(self):
        self.remember()
        self.assertIsNone(self.reply('what is gingivitis'))

    def test_booking_draft_clinic_used_only_for_matching_context(self):
        self.conversation.booking_draft={'conversation_id':10,'pet_context_id':3,'state':{'clinic':{'clinic_id':2}}}
        self.assertEqual(self.reply('What about Sunday?')['clinic_context']['clinic_id'],2)
        self.conversation.booking_draft['conversation_id']=11
        self.assertIsNone(self.reply('What about Sunday?'))

    def test_three_languages(self):
        self.remember()
        self.assertIn('Tiada waktu operasi',self.reply('Bagaimana dengan Ahad?','ms')['reply'])
        self.assertIn('没有已记录',self.reply('星期天呢？','zh')['reply'])

    def test_inactive_clinic_is_not_recalled(self):
        self.remember()
        self.clinic.status='inactive'; self.db.flush()
        self.assertIsNone(self.reply('What about Sunday?')['clinic_context'])

    def test_slot_query_excludes_booked_blocked_absent_and_outside_hours(self):
        schedule=Schedule(schedule_id=1,veterinarian_id=1,schedule_date=date(2030,1,7),start_time=time(8),end_time=time(18),status='active')
        self.db.add(schedule);self.db.flush()
        self.db.add_all([
            TimeSlot(time_slot_id=1,schedule_id=1,start_time=time(9),end_time=time(9,30),status='available'),
            TimeSlot(time_slot_id=2,schedule_id=1,start_time=time(10),end_time=time(10,30),status='available'),
            TimeSlot(time_slot_id=3,schedule_id=1,start_time=time(11),end_time=time(11,30),status='blocked'),
            TimeSlot(time_slot_id=4,schedule_id=1,start_time=time(12),end_time=time(12,30),status='available'),
            TimeSlot(time_slot_id=5,schedule_id=1,start_time=time(8),end_time=time(8,30),status='available'),
        ])
        self.db.flush()
        self.db.add(Appointment(pet_owner_id=1,pet_id=3,time_slot_id=1,appointment_type='normal',appointment_date=date(2030,1,7),status='confirmed'))
        self.db.add(VeterinarianAbsence(clinic_id=1,veterinarian_id=1,absence_date=date(2030,1,7),start_time=time(10),end_time=time(10,30),reason='Unavailable',status='active',created_by_user_id=1))
        self.db.flush()
        self.remember()
        result=self.reply('available slots today')
        self.assertIn('12:00',result['reply'])
        self.assertNotIn('09:00',result['reply'])
        self.assertNotIn('10:00',result['reply'])
        self.assertNotIn('11:00',result['reply'])
        self.assertNotIn('08:00',result['reply'])
        self.assertIn('Nothing is reserved',result['reply'])

    def test_invalid_slot_date_is_clarified(self):
        self.remember()
        self.assertIn('valid date',self.reply('available slots 2030-02-31')['reply'])


class ClinicSafetyPrecedenceTests(unittest.TestCase):
    def test_safety_reply_bypasses_clinic_lookup(self):
        from app.services import chatbot_service as chat
        db=Mock();db.scalars.return_value.all.return_value=[]
        conversation=SimpleNamespace(status='active')
        safety=dict(intent='urgent',reply='Urgent safety reply',language='en',mode='rule',sources=[],similarity=None)
        data=SimpleNamespace(client_request_id='test',message='clinic: cannot breathe',product_preferences=None)
        with patch.object(chat,'owned_conversation',return_value=conversation), \
             patch.object(chat,'saved_language',return_value='en'), \
             patch.object(chat,'multilingual_safety_reply',return_value=safety), \
             patch.object(chat,'clinic_operation_reply') as lookup:
            response=chat.send_message(db,SimpleNamespace(user_id=1),10,data)
            lookup.assert_not_called()
            self.assertEqual(response['messages'][1]['message_text'],'Urgent safety reply')


if __name__=='__main__':unittest.main()
