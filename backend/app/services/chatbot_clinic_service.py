import re

from sqlalchemy import select

from app.models import (
    Clinic,
    ClinicWorkingHour,
    User,
    Veterinarian,
)


def clinic_operation_reply(db, message, language="en"):
    language = language if language in {"en", "ms", "zh"} else "en"

    def tr(en, ms, zh):
        return {"en": en, "ms": ms, "zh": zh}[language]

    def answer(reply):
        return {
            "intent": "clinic_operations",
            "reply": reply,
            "mode": "database",
            "sources": [],
            "similarity": None,
            "recommended_action": "NONE",
        }

    question = message.casefold().strip()

    clinic_terms = (
        "clinic", "klinik", "诊所", "醫院", "医院",
    )
    operation_terms = (
        "open", "close", "hours", "operation",
        "address", "location", "phone", "contact",
        "delivery", "pickup", "pick up", "vet", "doctor",
        "buka", "tutup", "waktu", "alamat", "lokasi",
        "telefon", "penghantaran", "ambil", "doktor",
        "营业", "开门", "关门", "地址", "位置",
        "电话", "联系", "配送", "自取", "兽医", "医生",
    )

    # Avoid intercepting unrelated medical/product questions.
    if not any(term in question for term in clinic_terms):
        return None

    if not any(term in question for term in operation_terms):
        return None

    clinics = list(
        db.scalars(
            select(Clinic)
            .where(Clinic.status == "active")
            .order_by(Clinic.clinic_name)
        ).all()
    )

    if not clinics:
        return answer(tr(
            "No active clinics are currently listed.",
            "Tiada klinik aktif disenaraikan buat masa ini.",
            "目前没有已登记的营业诊所。",
        ))

    # Match the complete saved name, or a distinctive name fragment.
    generic_words = {
        "clinic", "veterinary", "veterinarian", "vet",
        "and", "surgery", "klinik", "the",
    }
    matches = []

    for clinic in clinics:
        name = clinic.clinic_name.casefold()
        words = {
            word for word in re.findall(r"[a-z0-9]+", name)
            if len(word) >= 4 and word not in generic_words
        }

        if name in question or any(
            re.search(rf"\b{re.escape(word)}\b", question)
            for word in words
        ):
            matches.append(clinic)

    if len(matches) != 1:
        heading = tr(
            "Which clinic do you mean? Include its name in your question:",
            "Klinik yang mana? Sertakan namanya dalam soalan:",
            "您想查询哪家诊所？请在问题中加上诊所名称：",
        )
        names = "\n".join(
            f"• {clinic.clinic_name} — {clinic.state or '—'}"
            for clinic in clinics
        )
        return answer(f"{heading}\n\n{names}")

    clinic = matches[0]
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

    if clinic.shop_delivery_enabled:
        states = clinic.shop_delivery_states
        coverage = (
            ", ".join(states)
            if isinstance(states, list) and states
            else unavailable
        )
        sections.append(f"{labels[6]}: {coverage}")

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

    return answer("\n\n".join(sections))