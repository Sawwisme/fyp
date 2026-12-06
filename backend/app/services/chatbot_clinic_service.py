import re
from collections import Counter
from datetime import date, datetime, timedelta

from sqlalchemy import select
from app.clinic_time import CLINIC_TIMEZONE
from app.models import (Clinic, ClinicWorkingHour, User, Veterinarian,
    ChatbotMessage, Schedule, TimeSlot, Appointment, VeterinarianAbsence)

DAYS = [
    ('monday', 'isnin', '星期一', '周一'),
    ('tuesday', 'selasa', '星期二', '周二'),
    ('wednesday', 'rabu', '星期三', '周三'),
    ('thursday', 'khamis', '星期四', '周四'),
    ('friday', 'jumaat', '星期五', '周五'),
    ('saturday', 'sabtu', '星期六', '周六'),
    ('sunday', 'ahad', '星期日', '星期天', '周日'),
]
GENERIC = {'clinic', 'veterinary', 'veterinarian', 'vet', 'and', 'surgery', 'klinik', 'the', 'pets'}
OPERATIONS = ('open', 'opening', 'close', 'closing', 'hour', 'hours',
    'operating', 'operation', 'operations', 'business hours', 'address', 'location', 'phone',
    'contact', 'vet', 'vets', 'delivery', 'pickup', 'pick up', 'doctor', 'buka', 'tutup', 'waktu',
    'alamat', 'lokasi', 'telefon', 'penghantaran', 'ambil', 'doktor',
    '营业', '开门', '关门', '地址', '位置', '电话', '联系', '配送', '自取', '兽医', '医生')


def contains(question, term):
    if term.isascii():
        return re.search(r'(?<!\w)' + re.escape(term) + r'(?!\w)', question) is not None
    return term in question


def weekday_in(question):
    return next((i for i, names in enumerate(DAYS)
                 if any(contains(question, name) for name in names)), None)


def matching_clinics(clinics, question):
    full = [c for c in clinics if c.clinic_name.casefold() in question]
    if full:
        longest = max(len(c.clinic_name) for c in full)
        return [c for c in full if len(c.clinic_name) == longest]
    words = {c.clinic_id: set(re.findall(r'[a-z0-9]+', c.clinic_name.casefold())) - GENERIC for c in clinics}
    counts = Counter(word for values in words.values() for word in values if len(word) >= 4)
    return [c for c in clinics if any(len(w) >= 4 and counts[w] == 1 and contains(question, w)
                                    for w in words[c.clinic_id])]


def remembered_clinic(db, conversation):
    if conversation is None:
        return None
    latest = db.scalar(select(ChatbotMessage).where(
        ChatbotMessage.conversation_id == conversation.conversation_id,
        ChatbotMessage.sender_type == 'assistant').order_by(ChatbotMessage.message_id.desc()).limit(1))
    metadata = latest.response_metadata or {} if latest else {}
    if metadata.get('intent') == 'clinic_operations':
        context = metadata.get('clinic_context') or {}
        if context.get('pet_id') == conversation.pet_id:
            return context.get('clinic_id')
        return None
    # Never cross safety, reset, pet-switch or unrelated-topic boundaries.
    if latest and metadata.get('intent') != 'book_appointment':
        return None
    draft = conversation.booking_draft
    if not isinstance(draft, dict):
        return None
    if draft.get('conversation_id') != conversation.conversation_id or draft.get('pet_context_id') != conversation.pet_id:
        return None
    state = draft.get('state') or {}
    if state.get('appointment_id') is not None:
        return None
    selected = state.get('clinic') or {}
    return selected.get('clinic_id') if isinstance(selected, dict) else None


def available_slots(db, clinic_id, start, end, now):
    occupied = select(Appointment.appointment_id).where(
        Appointment.time_slot_id == TimeSlot.time_slot_id,
        Appointment.status.notin_(['cancelled', 'rejected', 'expired'])
    ).correlate(TimeSlot).exists()
    absent = select(VeterinarianAbsence.absence_id).where(
        VeterinarianAbsence.veterinarian_id == Schedule.veterinarian_id,
        VeterinarianAbsence.absence_date == Schedule.schedule_date,
        VeterinarianAbsence.status == 'active',
        VeterinarianAbsence.start_time < TimeSlot.end_time,
        VeterinarianAbsence.end_time > TimeSlot.start_time,
    ).correlate(Schedule, TimeSlot).exists()
    statement = (select(TimeSlot, Schedule, User.full_name)
        .select_from(TimeSlot).join(Schedule).join(Veterinarian)
        .join(User, User.user_id == Veterinarian.user_id)
        .where(Veterinarian.clinic_id == clinic_id,
            Veterinarian.approval_status == 'approved',
            User.status == 'active', User.role == 'veterinarian',
            Schedule.status == 'active', TimeSlot.status == 'available',
            Schedule.schedule_date >= start, Schedule.schedule_date <= end,
            ~occupied, ~absent)
        .order_by(Schedule.schedule_date, TimeSlot.start_time, Veterinarian.veterinarian_id))
    hours = list(db.scalars(select(ClinicWorkingHour).where(ClinicWorkingHour.clinic_id == clinic_id)))
    result = []
    for slot, schedule, name in db.execute(statement):
        if datetime.combine(schedule.schedule_date, slot.start_time, tzinfo=CLINIC_TIMEZONE) <= now:
            continue
        if slot.start_time < schedule.start_time or slot.end_time > schedule.end_time:
            continue
        if not any(h.weekday == schedule.schedule_date.weekday() and
                   h.start_time <= slot.start_time and h.end_time >= slot.end_time for h in hours):
            continue
        result.append((schedule.schedule_date, slot.start_time, slot.end_time, name))
        if len(result) == 5:
            break
    return result


def clinic_operation_reply(db, message, language='en', conversation=None):
    language = language if language in {'en', 'ms', 'zh'} else 'en'
    tr = lambda en, ms, zh: {'en': en, 'ms': ms, 'zh': zh}[language]
    question = message.casefold().strip()
    day = weekday_in(question)
    slots_requested = any(contains(question, term) for term in (
        'slots', 'slot', 'available appointments', 'appointment availability', '预约时段', '可预约', '空位'))
    operation = any(contains(question, term) for term in OPERATIONS)
    has_clinic_word = any(contains(question, term) for term in ('clinic', 'klinik', '诊所', '医院'))
    clinics = list(db.scalars(select(Clinic).where(Clinic.status == 'active').order_by(Clinic.clinic_name)))
    matches = matching_clinics(clinics, question)
    memory_id = remembered_clinic(db, conversation)
    reset_selection = any(contains(question, term) for term in ('another clinic', 'other clinic', 'klinik lain', '其他诊所', '另一家'))

    if not (has_clinic_word or matches or memory_id):
        return None
    if not (operation or slots_requested or day is not None or matches):
        return None

    def answer(reply, clinic=None):
        return dict(intent='clinic_operations', reply=reply, mode='database', sources=[],
            similarity=None, recommended_action='NONE', clinic_context=(
                dict(clinic_id=clinic.clinic_id, pet_id=conversation.pet_id if conversation else None)
                if clinic else None))

    clinic = matches[0] if len(matches) == 1 else None
    # Explicit unmatched clinic wording must not silently reuse a different clinic.
    generic_reference = any(contains(question, term) for term in (
        'the clinic', 'this clinic', 'that clinic', 'klinik ini', 'klinik itu', '这家诊所', '那家诊所'))
    if not matches and (not has_clinic_word or generic_reference) and not reset_selection:
        clinic = next((c for c in clinics if c.clinic_id == memory_id), None)
    if reset_selection:
        clinic = matches[0] if len(matches) == 1 else None
    if clinic is None:
        heading = tr('Which clinic do you mean? Reply with its name:',
                     'Klinik yang mana? Balas dengan namanya:', '您想查询哪家诊所？请回复诊所名称：')
        return answer(heading + '\n\n' + '\n'.join(f'• {c.clinic_name} — {c.state or "—"}' for c in clinics))

    if slots_requested:
        now = datetime.now(CLINIC_TIMEZONE)
        start, end = now.date(), now.date() + timedelta(days=6)
        iso = re.search(r'\b\d{4}-\d{2}-\d{2}\b', question)
        if iso:
            try: start = end = date.fromisoformat(iso.group())
            except ValueError:
                return answer(tr('Enter a valid date as YYYY-MM-DD.', 'Masukkan tarikh sah YYYY-MM-DD.', '请输入有效日期 YYYY-MM-DD。'), clinic)
        elif any(contains(question, x) for x in ('tomorrow', 'esok', '明天')):
            start = end = now.date() + timedelta(days=1)
        elif any(contains(question, x) for x in ('today', 'hari ini', '今天')):
            start = end = now.date()
        elif day is not None:
            start = end = now.date() + timedelta(days=(day - now.weekday()) % 7)
        if start < now.date():
            return answer(tr('Choose today or a future date.', 'Pilih hari ini atau tarikh akan datang.', '请选择今天或未来日期。'), clinic)
        slots = available_slots(db, clinic.clinic_id, start, end, now)
        heading = tr('Available appointment slots', 'Slot temu janji tersedia', '可预约时段')
        lines = [f'{clinic.clinic_name}\n{heading}: {start} — {end} (MYT)']
        lines.extend(f'• {d} {s:%H:%M}–{e:%H:%M} · {vet}' for d,s,e,vet in slots)
        if not slots:
            lines.append(tr('No available slots found for this period.', 'Tiada slot tersedia untuk tempoh ini.', '此期间没有可用时段。'))
        lines.append(tr('Showing up to 5 current options. Nothing is reserved. Open booking and confirm your selection.',
            'Sehingga 5 pilihan semasa dipaparkan. Tiada slot ditempah. Buka tempahan dan sahkan pilihan.',
            '最多显示5个当前时段，尚未保留。请进入预约并确认。'))
        return answer('\n\n'.join(lines), clinic)

    if day is not None:
        hours = list(db.scalars(select(ClinicWorkingHour).where(
            ClinicWorkingHour.clinic_id == clinic.clinic_id, ClinicWorkingHour.weekday == day
        ).order_by(ClinicWorkingHour.start_time)))
        label = DAYS[day][{'en':0, 'ms':1, 'zh':2}[language]]
        text = '\n'.join(f'• {h.start_time:%H:%M}–{h.end_time:%H:%M}' for h in hours)
        return answer(f'{clinic.clinic_name} — {label}\n\n' + (text or tr(
            'No opening hours recorded for this day. Contact the clinic to confirm.',
            'Tiada waktu operasi direkodkan untuk hari ini. Hubungi klinik untuk pengesahan.',
            '此日没有已记录的营业时间，请联系诊所确认。')), clinic)
    return _clinic_details(db, clinic, language, answer)


def _clinic_details(db, clinic, language, answer):
    tr = lambda en, ms, zh: {'en': en, 'ms': ms, 'zh': zh}[language]

    unavailable = tr(
        "Not recorded", "Tidak direkodkan", "未记录",
    )
    enabled = tr("Available", "Tersedia", "已提供")
    disabled = tr("Not offered", "Tidak ditawarkan", "未提供")

    hours = list(
        db.scalars(
            select(ClinicWorkingHour)
            .where(ClinicWorkingHour.clinic_id == clinic.clinic_id)
            .order_by(
                ClinicWorkingHour.weekday,
                ClinicWorkingHour.start_time,
            )
        ).all()
    )

    vets = list(
        db.scalars(
            select(User.full_name)
            .join(
                Veterinarian,
                Veterinarian.user_id == User.user_id,
            )
            .where(
                Veterinarian.clinic_id == clinic.clinic_id,
                Veterinarian.approval_status == "approved",
                User.status == "active",
                User.role == "veterinarian",
            )
            .order_by(User.full_name)
        ).all()
    )

    days = {
        "en": [
            "Monday", "Tuesday", "Wednesday", "Thursday",
            "Friday", "Saturday", "Sunday",
        ],
        "ms": [
            "Isnin", "Selasa", "Rabu", "Khamis",
            "Jumaat", "Sabtu", "Ahad",
        ],
        "zh": [
            "星期一", "星期二", "星期三", "星期四",
            "星期五", "星期六", "星期日",
        ],
    }[language]

    labels = {
        "en": ["Address", "Phone", "Opening hours", "Vets",
               "Clinic pickup", "Delivery", "Delivery coverage"],
        "ms": ["Alamat", "Telefon", "Waktu operasi", "Doktor veterinar",
               "Pengambilan di klinik", "Penghantaran", "Kawasan penghantaran"],
        "zh": ["地址", "电话", "营业时间", "兽医",
               "诊所自取", "配送", "配送地区"],
    }[language]

    sections = [
        clinic.clinic_name,
        f"{labels[0]}: {clinic.address or unavailable}",
        f"{labels[1]}: {clinic.phone_number or unavailable}",
    ]

    if hours:
        hour_lines = [
            (
                f"• {days[row.weekday]}: "
                f"{row.start_time:%H:%M}–{row.end_time:%H:%M}"
            )
            for row in hours
            if row.weekday in range(7)
        ]
        sections.append(
            f"{labels[2]}:\n" + "\n".join(hour_lines)
            + "\n"
            + tr(
                "Days without an entry have no recorded opening hours.",
                "Hari tanpa entri tiada waktu operasi yang direkodkan.",
                "未列出的日期没有已记录的营业时间。",
            )
        )
    else:
        sections.append(f"{labels[2]}: {unavailable}")

    sections.extend([
        f"{labels[3]}: {', '.join(vets) if vets else unavailable}",
        f"{labels[4]}: "
        f"{enabled if clinic.shop_pickup_enabled else disabled}",
        f"{labels[5]}: "
        f"{enabled if clinic.shop_delivery_enabled else disabled}",
    ])

    local = getattr(clinic, 'shop_local_delivery_enabled', False)
    courier = getattr(clinic, 'shop_courier_enabled', False)
    if local:
        sections.append(tr('Local delivery maximum straight-line radius',
                           'Jejari maksimum penghantaran tempatan (garis lurus)',
                           '本地配送最大直线距离') + f': {clinic.shop_max_delivery_radius_km} km')
    if courier:
        zone_names = {
            'peninsular': tr('Peninsular Malaysia', 'Semenanjung Malaysia', '马来西亚半岛'),
            'sabah_sarawak': tr('Sabah and Sarawak', 'Sabah dan Sarawak', '沙巴和砂拉越'),
            'labuan': 'Labuan',
        }
        zone_lines = [f'• {zone_names.get(zone, zone)}: RM {fee}'
                      for zone, fee in (clinic.shop_courier_zone_fees or {}).items()]
        sections.append(tr('Courier zones and fees', 'Zon dan caj kurier', '快递地区与运费')
                        + ':\n' + '\n'.join(zone_lines))
    if clinic.shop_delivery_enabled and not local and not courier:
        states = clinic.shop_delivery_states
        sections.append(f"{labels[6]}: " + (', '.join(states) if isinstance(states, list) and states else unavailable))

    sections.append(tr(
        "These are the details saved in the system. "
        "Opening hours do not guarantee an available appointment. "
        "Check booking for current slots.",
        "Ini ialah maklumat yang disimpan dalam sistem. "
        "Waktu operasi tidak menjamin slot temu janji tersedia. "
        "Semak tempahan untuk slot semasa.",
        "以上为系统中保存的信息。营业时间不代表一定有可预约时段，"
        "请在预约页面查看当前时段。",
    ))

    return answer("\n\n".join(sections), clinic)