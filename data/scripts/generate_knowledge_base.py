"""
Generate the knowledge base (KB) for the flagship clinic that the AI receptionist
answers questions about: "Pearl Coast Dental Clinic", Jumeirah, Dubai (fictional).

Why this shape (see data/README.md):
  * Structured JSON is the *source of truth*. Facts the agent must get exactly
    right (prices, hours, doctor schedules) are read by tools/function calls,
    not paraphrased from free text.
  * Markdown files are rendered from the same data for humans and for RAG over
    the "soft" knowledge (policies, FAQs, aftercare).
  * kb_chunks.jsonl is a ready-to-embed list of small, self-contained chunks
    with metadata (doc type, language, section) so retrieval can filter.

Everything here is synthetic. Names, phone numbers, licence numbers and prices
are invented for a demo and must not be presented as a real clinic.

Usage:
    python data/scripts/generate_knowledge_base.py
"""

from __future__ import annotations

import json
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[1]
KB_DIR = DATA_DIR / "knowledge_base"
KB_VERSION = "1.0.0"
LAST_UPDATED = "2026-12-07"

# --------------------------------------------------------------------------
# Source-of-truth content
# --------------------------------------------------------------------------

CLINIC = {
    "clinic_id": "DXB-DC-0001",
    "name": "Pearl Coast Dental Clinic",
    "name_ar": "عيادة بيرل كوست لطب الأسنان",
    "tagline": "Family, cosmetic and specialist dentistry in Jumeirah",
    "type": "Multi-specialty Dental",
    "dha_facility_license": "DHA-F-4821736",
    "year_opened": 2016,
    "address": {
        "line1": "Villa 27, Al Wasl Road",
        "area": "Jumeirah 2",
        "city": "Dubai",
        "country": "United Arab Emirates",
        "landmark": "Opposite Jumeirah Park Pavilion, next to the Al Wasl Road petrol station",
        "latitude": 25.20871,
        "longitude": 55.25402,
    },
    "contact": {
        "phone": "+971 4 555 0142",
        "whatsapp": "+971 50 555 0142",
        "emergency_after_hours": "+971 50 555 0199",
        "email": "hello@pearlcoastdental.example",
        "website": "https://pearlcoastdental.example",
    },
    "getting_here": {
        "parking": "Free private parking for 12 cars in front of the villa, plus paid RTA street parking on Al Wasl Road (zone 365C).",
        "metro": "Nearest metro: Business Bay station (Red Line), about 10 minutes by taxi.",
        "taxi": "Ask the driver for 'Al Wasl Road, opposite Jumeirah Park Pavilion'.",
        "accessibility": "Step-free entrance, wheelchair-accessible treatment room on the ground floor, accessible restroom.",
    },
    "languages_spoken": ["English", "Arabic", "Hindi", "Malayalam", "Russian", "French", "Persian", "Tagalog"],
    "dental_chairs": 8,
    "facilities": ["Digital X-ray and OPG", "3D CBCT scanner", "Intraoral scanner (no messy impressions)",
                   "In-house sterilisation unit", "Kids play corner", "Prayer room", "Free Wi-Fi"],
}

HOURS = {
    "timezone": "Asia/Dubai (GMT+4)",
    "regular": {
        "Saturday": "09:00-21:00", "Sunday": "09:00-21:00", "Monday": "09:00-21:00",
        "Tuesday": "09:00-21:00", "Wednesday": "09:00-21:00", "Thursday": "09:00-21:00",
        "Friday": "14:00-21:00",
    },
    "notes": [
        "Friday opens at 14:00, after Jumu'ah (Friday) prayer.",
        "Last appointment is booked 30 minutes before closing.",
        "The phone line opens 30 minutes before the clinic and closes at clinic closing time.",
    ],
    "ramadan": {
        "Saturday-Thursday": "10:00-16:00 and 20:00-23:00",
        "Friday": "20:00-23:00",
        "notes": "Ramadan dates follow the official UAE moon-sighting announcement. Hours are confirmed on our website and WhatsApp at the start of Ramadan.",
    },
    "public_holidays": [
        {"holiday": "Eid al-Fitr", "hours": "Closed on day 1 and day 2; 14:00-21:00 from day 3. Emergency line stays on."},
        {"holiday": "Eid al-Adha", "hours": "Closed on day 1 and day 2; 14:00-21:00 from day 3. Emergency line stays on."},
        {"holiday": "UAE National Day (2-3 December)", "hours": "10:00-16:00"},
        {"holiday": "New Year's Day (1 January)", "hours": "14:00-21:00"},
        {"holiday": "Islamic New Year / Prophet's Birthday", "hours": "10:00-18:00"},
    ],
}

DOCTORS = [
    {"doctor_id": "DR-01", "name": "Dr. Layla Haddad", "title": "Specialist General Dentist (DHA licensed)",
     "specialty": "General & Family Dentistry", "years_experience": 14, "gender": "female",
     "languages": ["English", "Arabic", "French"],
     "schedule": {"Saturday": "09:00-17:00", "Sunday": "09:00-17:00", "Monday": "13:00-21:00",
                  "Tuesday": "09:00-17:00", "Wednesday": "13:00-21:00"},
     "bio": "Leads the family dentistry team. Known for gentle care with anxious patients."},
    {"doctor_id": "DR-02", "name": "Dr. Arjun Menon", "title": "Consultant Orthodontist",
     "specialty": "Orthodontics (braces and clear aligners)", "years_experience": 18, "gender": "male",
     "languages": ["English", "Hindi", "Malayalam"],
     "schedule": {"Sunday": "13:00-21:00", "Tuesday": "13:00-21:00", "Thursday": "09:00-17:00",
                  "Friday": "14:00-21:00"},
     "bio": "Certified clear-aligner provider; treats children from age 7 and adults."},
    {"doctor_id": "DR-03", "name": "Dr. Omar Al Suwaidi", "title": "Specialist Oral Surgeon & Implantologist",
     "specialty": "Dental Implants & Oral Surgery", "years_experience": 12, "gender": "male",
     "languages": ["Arabic", "English"],
     "schedule": {"Saturday": "13:00-21:00", "Monday": "09:00-17:00", "Wednesday": "09:00-17:00",
                  "Thursday": "13:00-21:00"},
     "bio": "Performs implants, bone grafts and wisdom tooth surgery, with sedation options."},
    {"doctor_id": "DR-04", "name": "Dr. Sofia Petrova", "title": "Specialist Prosthodontist",
     "specialty": "Cosmetic Dentistry, Veneers, Crowns", "years_experience": 11, "gender": "female",
     "languages": ["English", "Russian"],
     "schedule": {"Saturday": "09:00-17:00", "Monday": "09:00-17:00", "Tuesday": "13:00-21:00",
                  "Thursday": "13:00-21:00"},
     "bio": "Designs smile makeovers using digital smile design and same-day scanning."},
    {"doctor_id": "DR-05", "name": "Dr. Maryam Rahimi", "title": "Specialist Pediatric Dentist",
     "specialty": "Pediatric Dentistry", "years_experience": 9, "gender": "female",
     "languages": ["English", "Persian", "Arabic"],
     "schedule": {"Sunday": "09:00-17:00", "Monday": "13:00-21:00", "Wednesday": "09:00-17:00",
                  "Thursday": "13:00-21:00", "Saturday": "09:00-13:00"},
     "bio": "Sees children from 1 year old to 15. After-school slots from 15:00 are popular, book early."},
    {"doctor_id": "DR-06", "name": "Dr. Daniel Okafor", "title": "Specialist Endodontist",
     "specialty": "Root Canal Treatment", "years_experience": 13, "gender": "male",
     "languages": ["English"],
     "schedule": {"Sunday": "09:00-17:00", "Tuesday": "09:00-17:00", "Wednesday": "13:00-21:00",
                  "Friday": "14:00-21:00"},
     "bio": "Microscope-assisted root canal treatment and re-treatment of failed root canals."},
    {"doctor_id": "HY-01", "name": "Grace Santos", "title": "Dental Hygienist (DHA licensed)",
     "specialty": "Cleaning, scaling & polishing, gum care", "years_experience": 8, "gender": "female",
     "languages": ["English", "Tagalog"],
     "schedule": {"Saturday": "09:00-17:00", "Sunday": "09:00-17:00", "Monday": "09:00-17:00",
                  "Tuesday": "13:00-21:00", "Wednesday": "13:00-21:00", "Thursday": "09:00-17:00"},
     "bio": "Runs hygiene appointments and teaches home-care routines."},
]

# price_aed_from/to are self-pay prices excluding VAT; duration is chair time per visit.
SERVICES = [
    # category, id, name, name_ar, from, to, unit, duration_min, visits, providers, bookable_directly, insurance_note, description
    ("Diagnostics", "SV-001", "New patient consultation & exam", "استشارة وفحص للمريض الجديد", 250, 250, "per visit", 30, "1", ["DR-01"], True,
     "Usually covered by insurance (co-pay may apply).", "Full oral exam, treatment plan and cost estimate. Includes 2 bitewing X-rays."),
    ("Diagnostics", "SV-002", "Specialist consultation", "استشارة أخصائي", 350, 350, "per visit", 30, "1", ["DR-02", "DR-03", "DR-04", "DR-06"], True,
     "Some plans need a referral or pre-approval.", "Consultation with an orthodontist, surgeon, prosthodontist or endodontist."),
    ("Diagnostics", "SV-003", "Panoramic X-ray (OPG)", "أشعة بانورامية", 250, 250, "per scan", 10, "1", ["DR-01", "DR-02", "DR-03", "DR-04", "DR-05", "DR-06"], False,
     "Usually covered when clinically needed.", "Full-mouth X-ray. Booked as part of a consultation."),
    ("Diagnostics", "SV-004", "3D CBCT scan", "أشعة مقطعية ثلاثية الأبعاد", 750, 950, "per scan", 15, "1", ["DR-03", "DR-06"], False,
     "Needs pre-approval.", "3D scan used for implant planning and complex root canals."),
    ("Preventive", "SV-010", "Check-up, scaling & polishing", "فحص وتنظيف وتلميع", 450, 450, "per visit", 45, "1", ["HY-01", "DR-01"], True,
     "Covered once or twice a year on most plans.", "Routine check-up with the dentist plus professional cleaning by the hygienist."),
    ("Preventive", "SV-011", "Deep cleaning (per quadrant)", "تنظيف عميق (لكل ربع)", 600, 600, "per quadrant", 60, "1-4", ["HY-01"], False,
     "Needs pre-approval on most plans.", "Root planing for gum disease. Requires a prior exam."),
    ("Preventive", "SV-012", "Night guard", "واقي الأسنان الليلي", 1500, 1800, "per appliance", 30, "2", ["DR-01", "DR-04"], False,
     "Rarely covered.", "Custom guard for teeth grinding (bruxism)."),
    ("Restorative", "SV-020", "Tooth-coloured filling", "حشوة بلون الأسنان", 400, 850, "per tooth", 45, "1", ["DR-01", "DR-04"], False,
     "Usually covered (co-pay may apply).", "Composite filling; price depends on size."),
    ("Restorative", "SV-021", "Root canal treatment", "علاج عصب الأسنان", 2200, 4200, "per tooth", 90, "1-2", ["DR-06"], False,
     "Usually covered with pre-approval.", "Front teeth are at the lower end of the range, molars at the upper end. Crown is separate."),
    ("Restorative", "SV-022", "Zirconia crown", "تاج زركونيا", 2800, 3800, "per tooth", 60, "2", ["DR-04", "DR-01"], False,
     "Partially covered on some plans with pre-approval.", "Scanned digitally; fitted on the second visit about 7 days later."),
    ("Restorative", "SV-023", "Simple extraction", "خلع بسيط", 450, 700, "per tooth", 30, "1", ["DR-01", "DR-03"], False,
     "Usually covered.", "Removal of a visible tooth under local anaesthetic."),
    ("Surgical", "SV-030", "Wisdom tooth surgical removal", "خلع ضرس العقل جراحياً", 1800, 3200, "per tooth", 60, "1", ["DR-03"], False,
     "Covered with pre-approval when clinically needed.", "Price depends on how impacted the tooth is. Sedation available at extra cost."),
    ("Surgical", "SV-031", "Dental implant (implant + crown)", "زراعة الأسنان (زرعة وتاج)", 7500, 9800, "per tooth", 90, "3-4 over 3-6 months", ["DR-03", "DR-04"], False,
     "Rarely covered; some premium plans contribute.", "Titanium implant, abutment and crown. Bone graft, if needed, is extra (AED 2,500-4,000)."),
    ("Surgical", "SV-032", "IV sedation", "التخدير الوريدي", 1500, 1500, "per session", 0, "1", ["DR-03"], False,
     "Not covered.", "For anxious patients and longer surgery. Requires a pre-assessment and an adult escort home."),
    ("Orthodontics", "SV-040", "Metal braces (full treatment)", "تقويم معدني (علاج كامل)", 12000, 16000, "per treatment", 60, "monthly, 12-24 months", ["DR-02"], False,
     "Usually not covered for adults; some plans cover children.", "Includes adjustments and the first set of retainers."),
    ("Orthodontics", "SV-041", "Ceramic braces (full treatment)", "تقويم خزفي (علاج كامل)", 15000, 19000, "per treatment", 60, "monthly, 12-24 months", ["DR-02"], False,
     "Usually not covered.", "Tooth-coloured brackets."),
    ("Orthodontics", "SV-042", "Clear aligners (full treatment)", "التقويم الشفاف (علاج كامل)", 14000, 22000, "per treatment", 45, "every 6-8 weeks, 6-18 months", ["DR-02"], False,
     "Not covered.", "Price depends on case complexity. 3D simulation shown at the consultation."),
    ("Orthodontics", "SV-043", "Retainers (pair)", "مثبتات التقويم (زوج)", 1200, 1200, "per pair", 30, "1", ["DR-02"], False,
     "Not covered.", "Clear removable retainers."),
    ("Cosmetic", "SV-050", "In-clinic teeth whitening", "تبييض الأسنان في العيادة", 1800, 1800, "per session", 90, "1", ["DR-04", "DR-01"], True,
     "Not covered (cosmetic).", "Includes a take-home touch-up kit. Requires a check-up within the last 6 months."),
    ("Cosmetic", "SV-051", "Porcelain veneer", "قشرة البورسلين", 2500, 3500, "per tooth", 90, "2-3", ["DR-04"], False,
     "Not covered (cosmetic).", "Digital smile design preview before any tooth preparation."),
    ("Cosmetic", "SV-052", "Composite bonding", "الترميم التجميلي بالكومبوزيت", 900, 1400, "per tooth", 60, "1", ["DR-04"], False,
     "Not covered (cosmetic).", "Repairs chips and small gaps in a single visit."),
    ("Pediatric", "SV-060", "Kids check-up & cleaning", "فحص وتنظيف الأطفال", 300, 300, "per visit", 30, "1", ["DR-05"], True,
     "Usually covered.", "Friendly first visit for children; includes a fluoride varnish."),
    ("Pediatric", "SV-061", "Fissure sealant", "سد الشقوق", 200, 200, "per tooth", 15, "1", ["DR-05"], False,
     "Often covered for children.", "Protective coating on back teeth."),
    ("Pediatric", "SV-062", "Baby tooth filling", "حشوة للأسنان اللبنية", 350, 600, "per tooth", 30, "1", ["DR-05"], False,
     "Usually covered.", "Tooth-coloured filling for children."),
    ("Emergency", "SV-070", "Emergency dental visit", "زيارة طوارئ أسنان", 400, 400, "per visit", 30, "1", ["DR-01", "DR-03", "DR-06"], True,
     "Usually covered.", "Same-day pain relief appointment. Treatment beyond pain relief is charged separately."),
]

INSURANCE = {
    "direct_billing": ["Daman", "AXA / GIG Gulf", "Sukoon (Oman Insurance)", "Bupa Global", "Cigna",
                       "MetLife", "NAS", "Nextcare", "Neuron"],
    "not_accepted_for_direct_billing": ["Dubai Health Insurance (Saada) basic plans", "Mednet", "Now Health",
                                        "Aetna International", "Allianz Care"],
    "notes": [
        "Bring your Emirates ID and insurance card to every visit. We verify cover before treatment.",
        "Dental cover depends on your plan, not on the insurer. Many basic Dubai plans (Essential Benefits Plan) do not include routine dental.",
        "Treatments other than consultations and check-ups usually need pre-approval from the insurer. We submit the request for you; approval usually takes 1 to 3 working days.",
        "Co-payment (usually 10-20%) is paid at the clinic on the day.",
        "If we are not in your network, we can give you an itemised invoice and medical report so you can claim a reimbursement from your insurer.",
        "Cosmetic treatments (whitening, veneers, bonding, aligners for cosmetic reasons) are not covered by insurance.",
    ],
}

POLICIES = [
    {"policy_id": "POL-BOOK", "title": "Booking appointments",
     "text": "Appointments can be booked by phone, WhatsApp or online. New patients should arrive 15 minutes early to complete registration. We need the patient's full name, mobile number, date of birth, Emirates ID or passport number, and insurance details if they want to use insurance. Children under 18 must attend with a parent or legal guardian."},
    {"policy_id": "POL-CANCEL", "title": "Cancellation and rescheduling",
     "text": "Please cancel or reschedule at least 24 hours before the appointment. Late cancellations (less than 24 hours) and no-shows for regular appointments may be charged AED 150. For long specialist or surgical appointments (60 minutes or more) the late-cancellation fee is AED 300. The first late cancellation is waived once per year. Reminders are sent by SMS and WhatsApp 48 hours and 3 hours before each appointment."},
    {"policy_id": "POL-LATE", "title": "Arriving late",
     "text": "If a patient arrives more than 15 minutes late, we will try to still see them, but the treatment may be shortened or the appointment rescheduled to the next free slot."},
    {"policy_id": "POL-PAY", "title": "Payment",
     "text": "We accept cash (AED), all major debit and credit cards, Apple Pay and Google Pay. Payment is due on the day of treatment. Prices are in UAE dirhams (AED) and exclude 5% VAT, which is added where it applies (for example to cosmetic treatments). For treatments over AED 5,000, 0% instalment plans of 3, 6 or 12 months are available with participating UAE bank credit cards. A deposit of 30% is required to book implant, veneer and orthodontic treatments."},
    {"policy_id": "POL-QUOTE", "title": "Price quotes",
     "text": "Prices on the price list are ranges. The exact price is confirmed in writing after the dentist examines the patient. The receptionist can give the price range but cannot promise a final price over the phone."},
    {"policy_id": "POL-EMERG", "title": "Dental emergencies",
     "text": "During opening hours we keep same-day emergency slots for severe pain, swelling, a knocked-out tooth, a broken tooth or bleeding after treatment. Outside opening hours, patients of the clinic can call the on-call dentist on +971 50 555 0199. If there is difficulty breathing or swallowing, swelling spreading to the eye or neck, a high fever with facial swelling, uncontrolled bleeding, or a serious face or jaw injury, call 998 for an ambulance or go to the nearest hospital emergency department immediately."},
    {"policy_id": "POL-KNOCKED", "title": "Knocked-out adult tooth (first aid)",
     "text": "Pick the tooth up by the crown, not the root. If it is dirty, rinse it briefly with milk or saline, do not scrub it. If possible, put it back in the socket and bite on a clean cloth; otherwise keep it in milk. Come to the clinic or an emergency department within 30 to 60 minutes."},
    {"policy_id": "POL-PRIVACY", "title": "Privacy and medical records",
     "text": "Patient information is kept confidential under UAE health data laws and DHA rules. We only discuss appointment or treatment details with the patient, or with a parent or guardian for children. Calls may be recorded for quality and training. Medical records and X-rays can be requested in writing and are released within 5 working days."},
    {"policy_id": "POL-MINORS", "title": "Children and consent",
     "text": "Patients under 18 need a parent or legal guardian present to give consent for treatment. Dr. Maryam Rahimi sees children from 1 year old. Orthodontic assessments are recommended from age 7."},
    {"policy_id": "POL-COMPLAINT", "title": "Feedback and complaints",
     "text": "We welcome feedback by email to hello@pearlcoastdental.example or by asking for the clinic manager. Complaints are acknowledged within 2 working days. Patients may also contact the Dubai Health Authority if they are not satisfied with our response."},
    {"policy_id": "POL-RECEPTIONIST", "title": "What the AI receptionist can and cannot do",
     "text": "The AI receptionist can answer questions about the clinic, check availability, book, reschedule and cancel appointments, and explain prices and policies. It cannot diagnose, give medical advice, prescribe medication or confirm insurance cover decisions. It transfers the call to a human receptionist when the caller asks for a person, when the caller is upset, for billing disputes, or for any clinical question. For an emergency it gives the emergency guidance immediately."},
]

AFTERCARE = [
    {"topic": "After a tooth extraction", "text": "Bite on the gauze for 30 to 45 minutes. Do not rinse, spit forcefully, smoke or drink through a straw for 24 hours. Eat soft, cool food. Mild pain and swelling for 2 to 3 days is normal. Call us if bleeding does not stop, pain gets worse after day 3, or you have a fever."},
    {"topic": "After a filling", "text": "Wait until the numbness wears off (about 2 hours) before eating, so you do not bite your cheek. Some sensitivity to cold for a few days is normal."},
    {"topic": "After teeth whitening", "text": "For 48 hours avoid coffee, tea, red sauces, curry, cola and smoking. Some sensitivity for 1 to 2 days is normal."},
    {"topic": "After implant surgery", "text": "Use ice packs for the first day, sleep with your head raised, take medication as prescribed, and do not smoke. Stitches are reviewed after 7 to 10 days."},
]

FAQS = [
    ("en", "booking", "How do I book an appointment?", "You can book by calling +971 4 555 0142, on WhatsApp at +971 50 555 0142, or online at pearlcoastdental.example. I can also book it for you now on this call."),
    ("en", "hours", "Are you open on Friday?", "Yes. On Fridays we open from 2 PM to 9 PM, after Friday prayer. Saturday to Thursday we are open from 9 AM to 9 PM."),
    ("en", "hours", "Are you open on Saturday and Sunday?", "Yes, we are open Saturday and Sunday from 9 AM to 9 PM."),
    ("en", "hours", "What are your hours during Ramadan?", "During Ramadan we are open Saturday to Thursday from 10 AM to 4 PM and again from 8 PM to 11 PM, and Friday from 8 PM to 11 PM."),
    ("en", "location", "Where are you located?", "We are at Villa 27, Al Wasl Road, Jumeirah 2, opposite Jumeirah Park Pavilion. There is free parking in front of the villa."),
    ("en", "insurance", "Do you accept my insurance?", "We bill directly with Daman, AXA / GIG Gulf, Sukoon, Bupa Global, Cigna, MetLife, NAS, Nextcare and Neuron. Cover depends on your plan, so we check it with your insurer before treatment. Please bring your Emirates ID and insurance card."),
    ("en", "insurance", "Does insurance cover teeth whitening or veneers?", "No. Whitening, veneers and other cosmetic treatments are not covered by insurance."),
    ("en", "pricing", "How much is a check-up and cleaning?", "A check-up with scaling and polishing is AED 450 if you pay yourself. With insurance, you usually only pay the co-payment."),
    ("en", "pricing", "How much do dental implants cost?", "A single implant with its crown is usually between AED 7,500 and 9,800. The exact price is confirmed after a consultation and a 3D scan. A specialist consultation is AED 350."),
    ("en", "pricing", "How much do braces or clear aligners cost?", "Metal braces are AED 12,000 to 16,000, ceramic braces AED 15,000 to 19,000, and clear aligners AED 14,000 to 22,000, depending on the case. Instalment plans are available."),
    ("en", "pricing", "Do you offer payment plans?", "Yes. For treatments over AED 5,000 we offer 0% instalments over 3, 6 or 12 months with participating UAE bank credit cards."),
    ("en", "kids", "Do you treat children?", "Yes. Dr. Maryam Rahimi is our pediatric dentist and sees children from 1 year old. A parent or guardian must come with the child."),
    ("en", "doctors", "Do you have a female dentist?", "Yes. Dr. Layla Haddad (general dentist), Dr. Sofia Petrova (cosmetic and prosthodontics) and Dr. Maryam Rahimi (children) are female dentists."),
    ("en", "doctors", "Do you have an Arabic-speaking dentist?", "Yes. Dr. Layla Haddad, Dr. Omar Al Suwaidi and Dr. Maryam Rahimi speak Arabic."),
    ("en", "emergency", "I have severe tooth pain. Can I be seen today?", "We keep same-day emergency slots. An emergency visit is AED 400. If you have swelling that is spreading to your eye or neck, or trouble breathing or swallowing, please call 998 or go to the nearest emergency department now."),
    ("en", "policy", "What is your cancellation policy?", "Please cancel or reschedule at least 24 hours before. Late cancellations and no-shows may be charged AED 150, or AED 300 for long specialist appointments. The first late cancellation each year is waived."),
    ("en", "payment", "What payment methods do you accept?", "Cash, debit and credit cards, Apple Pay and Google Pay. Prices exclude 5% VAT where it applies."),
    ("en", "services", "Do you offer sedation for anxious patients?", "Yes. IV sedation is available with Dr. Omar Al Suwaidi for surgery and longer treatments. It costs AED 1,500 and needs a pre-assessment and an adult to take you home."),
    ("ar", "booking", "كيف أحجز موعداً؟", "يمكنك الحجز بالاتصال على ‎+971 4 555 0142‎ أو عبر واتساب على ‎+971 50 555 0142‎، ويمكنني أيضاً حجز الموعد لك الآن خلال هذه المكالمة."),
    ("ar", "hours", "هل العيادة مفتوحة يوم الجمعة؟", "نعم، نفتح يوم الجمعة من الساعة الثانية ظهراً حتى التاسعة مساءً بعد صلاة الجمعة، ومن السبت إلى الخميس من التاسعة صباحاً حتى التاسعة مساءً."),
    ("ar", "hours", "ما هي ساعات العمل في رمضان؟", "في رمضان نعمل من السبت إلى الخميس من العاشرة صباحاً حتى الرابعة عصراً، ومن الثامنة مساءً حتى الحادية عشرة ليلاً، ويوم الجمعة من الثامنة حتى الحادية عشرة ليلاً."),
    ("ar", "location", "أين تقع العيادة؟", "نحن في فيلا 27، شارع الوصل، جميرا 2، مقابل جميرا بارك بافيليون، ويوجد موقف سيارات مجاني أمام العيادة."),
    ("ar", "insurance", "هل تقبلون التأمين الصحي؟", "نعم، نتعامل مباشرة مع ضمان، وأكسا / جي آي جي الخليج، وسكون، وبوبا، وسيغنا، وميتلايف، وناس، ونكست كير، ونيورون. التغطية تعتمد على وثيقتك، لذلك نتحقق منها مع شركة التأمين قبل العلاج. يرجى إحضار الهوية الإماراتية وبطاقة التأمين."),
    ("ar", "pricing", "كم سعر الفحص والتنظيف؟", "سعر الفحص مع التنظيف والتلميع 450 درهماً للدفع الشخصي، ومع التأمين تدفع عادةً نسبة المشاركة فقط."),
    ("ar", "pricing", "كم تكلفة زراعة الأسنان؟", "تتراوح تكلفة الزرعة الواحدة مع التاج عادةً بين 7,500 و9,800 درهم، ويتم تأكيد السعر النهائي بعد الاستشارة والأشعة ثلاثية الأبعاد."),
    ("ar", "doctors", "هل يوجد طبيبة أسنان؟", "نعم، لدينا د. ليلى حداد، ود. صوفيا بيتروفا، ود. مريم رحيمي لطب أسنان الأطفال."),
    ("ar", "emergency", "عندي ألم شديد في السن، هل يمكنني الحضور اليوم؟", "نعم، لدينا مواعيد طوارئ في نفس اليوم، وسعر زيارة الطوارئ 400 درهم. إذا كان هناك تورم يمتد إلى العين أو الرقبة أو صعوبة في التنفس أو البلع، يرجى الاتصال بالإسعاف على 998 أو التوجه إلى أقرب قسم طوارئ فوراً."),
    ("ar", "policy", "ما هي سياسة إلغاء المواعيد؟", "يرجى الإلغاء أو تغيير الموعد قبل 24 ساعة على الأقل. قد يتم احتساب رسوم 150 درهماً عند الإلغاء المتأخر أو عدم الحضور، و300 درهم لمواعيد الأخصائيين الطويلة."),
]

# Example dialogues: useful later for prompt design and evaluation test cases.
SAMPLE_CONVERSATIONS = [
    {"id": "CONV-01", "intent": "book_appointment", "language": "en", "turns": [
        {"role": "caller", "text": "Hi, I'd like to book a cleaning for next Tuesday afternoon."},
        {"role": "agent", "text": "Of course. Are you an existing patient with us, and will you be using insurance?"},
        {"role": "caller", "text": "Yes, I'm a patient. I have Daman."},
        {"role": "agent", "text": "Thank you. Our hygienist Grace Santos has Tuesday slots at 2:00 PM and 4:30 PM. Which suits you better?"},
        {"role": "caller", "text": "4:30 please."},
        {"role": "agent", "text": "Done. You're booked for a check-up and cleaning on Tuesday at 4:30 PM with Grace Santos. Please bring your Emirates ID and Daman card. You'll get a WhatsApp confirmation shortly."}]},
    {"id": "CONV-02", "intent": "emergency_triage", "language": "en", "turns": [
        {"role": "caller", "text": "My face is really swollen on one side and it's hard to swallow."},
        {"role": "agent", "text": "I'm sorry you're dealing with that. Swelling with difficulty swallowing can be serious. Please call 998 or go to the nearest hospital emergency department now. Would you like me to stay on the line while you arrange that?"}]},
    {"id": "CONV-03", "intent": "price_question", "language": "ar", "turns": [
        {"role": "caller", "text": "السلام عليكم، كم سعر تبييض الأسنان؟"},
        {"role": "agent", "text": "وعليكم السلام. سعر تبييض الأسنان في العيادة 1,800 درهم بالإضافة إلى ضريبة القيمة المضافة، ويشمل مجموعة للاستخدام المنزلي. هل تريد أن أحجز لك موعداً؟"}]},
    {"id": "CONV-04", "intent": "handoff_to_human", "language": "en", "turns": [
        {"role": "caller", "text": "I was charged twice for my last visit and I want to speak to someone."},
        {"role": "agent", "text": "I understand, and I'm sorry about that. Billing issues are handled by our front-desk team, so I'm transferring you to a colleague now."}]},
]


# --------------------------------------------------------------------------
# Builders
# --------------------------------------------------------------------------

def services_as_dicts() -> list[dict]:
    keys = ["category", "service_id", "name", "name_ar", "price_aed_from", "price_aed_to", "price_unit",
            "duration_min", "visits", "provider_ids", "bookable_directly", "insurance_note", "description"]
    return [dict(zip(keys, s)) for s in SERVICES]


def faqs_as_dicts() -> list[dict]:
    return [{"faq_id": f"FAQ-{i:03d}", "language": lang, "topic": topic, "question": q, "answer": a}
            for i, (lang, topic, q, a) in enumerate(FAQS, 1)]


def price_text(s: dict) -> str:
    if s["price_aed_from"] == s["price_aed_to"]:
        return f"AED {s['price_aed_from']:,} {s['price_unit']}"
    return f"AED {s['price_aed_from']:,}-{s['price_aed_to']:,} {s['price_unit']}"


def doctor_names(ids: list[str]) -> str:
    by_id = {d["doctor_id"]: d["name"] for d in DOCTORS}
    return ", ".join(by_id[i] for i in ids)


def build_chunks() -> list[dict]:
    """Small, self-contained chunks. Each chunk repeats the clinic name and the
    subject so it still makes sense when retrieved on its own."""
    name = CLINIC["name"]
    chunks: list[dict] = []

    def add(cid, doc_type, section, text, lang="en", **meta):
        chunks.append({"chunk_id": cid, "doc_type": doc_type, "section": section, "language": lang,
                       "text": text, "metadata": {"clinic_id": CLINIC["clinic_id"], **meta},
                       "kb_version": KB_VERSION})

    a, c, g = CLINIC["address"], CLINIC["contact"], CLINIC["getting_here"]
    add("CH-CLINIC-ABOUT", "clinic_info", "about",
        f"{name} is a DHA-licensed multi-specialty dental clinic in {a['area']}, Dubai, open since {CLINIC['year_opened']}. "
        f"It offers family, cosmetic, pediatric, orthodontic, implant and emergency dentistry. "
        f"Languages spoken: {', '.join(CLINIC['languages_spoken'])}. Facilities: {', '.join(CLINIC['facilities'])}.")
    add("CH-CLINIC-LOCATION", "clinic_info", "location",
        f"{name} is located at {a['line1']}, {a['area']}, {a['city']}. Landmark: {a['landmark']}. "
        f"Parking: {g['parking']} {g['metro']} Accessibility: {g['accessibility']}")
    add("CH-CLINIC-CONTACT", "clinic_info", "contact",
        f"Contact {name}: phone {c['phone']}, WhatsApp {c['whatsapp']}, email {c['email']}, website {c['website']}. "
        f"After-hours emergency line for patients: {c['emergency_after_hours']}.")

    reg = "; ".join(f"{d} {h}" for d, h in HOURS["regular"].items())
    add("CH-HOURS-REGULAR", "hours", "regular_hours",
        f"Opening hours of {name} ({HOURS['timezone']}): {reg}. " + " ".join(HOURS["notes"]))
    r = HOURS["ramadan"]
    add("CH-HOURS-RAMADAN", "hours", "ramadan_hours",
        f"Ramadan hours at {name}: Saturday to Thursday {r['Saturday-Thursday']}; Friday {r['Friday']}. {r['notes']}")
    hol = " ".join(f"{h['holiday']}: {h['hours']}." for h in HOURS["public_holidays"])
    add("CH-HOURS-HOLIDAYS", "hours", "public_holidays", f"Public holiday hours at {name}: {hol}")

    for d in DOCTORS:
        sched = "; ".join(f"{day} {t}" for day, t in d["schedule"].items())
        add(f"CH-DOC-{d['doctor_id']}", "doctor", "doctors",
            f"{d['name']}, {d['title']} at {name}. Specialty: {d['specialty']}. {d['years_experience']} years of experience. "
            f"Speaks {', '.join(d['languages'])}. Working days and hours: {sched}. {d['bio']}",
            doctor_id=d["doctor_id"])

    for s in services_as_dicts():
        add(f"CH-SVC-{s['service_id']}", "service", s["category"].lower(),
            f"{s['name']} at {name} ({s['category']}). Price: {price_text(s)}, excluding VAT where applicable. "
            f"Duration: about {s['duration_min']} minutes per visit; visits: {s['visits']}. "
            f"Provided by: {doctor_names(s['provider_ids'])}. Insurance: {s['insurance_note']} {s['description']} "
            f"{'Can be booked directly.' if s['bookable_directly'] else 'Usually booked after a consultation.'}",
            service_id=s["service_id"], price_aed_from=s["price_aed_from"], price_aed_to=s["price_aed_to"])

    add("CH-INS-ACCEPTED", "insurance", "accepted",
        f"{name} offers direct billing with: {', '.join(INSURANCE['direct_billing'])}. "
        f"Not available for direct billing: {', '.join(INSURANCE['not_accepted_for_direct_billing'])}.")
    add("CH-INS-RULES", "insurance", "rules", f"Insurance rules at {name}: " + " ".join(INSURANCE["notes"]))

    for p in POLICIES:
        add(f"CH-{p['policy_id']}", "policy", p["title"].lower(), f"{p['title']} ({name}): {p['text']}",
            policy_id=p["policy_id"])
    for i, ac in enumerate(AFTERCARE, 1):
        add(f"CH-AFTERCARE-{i:02d}", "aftercare", ac["topic"].lower(), f"{ac['topic']} ({name}): {ac['text']}")
    for f in faqs_as_dicts():
        add(f"CH-{f['faq_id']}", "faq", f["topic"], f"Q: {f['question']}\nA: {f['answer']}", lang=f["language"],
            faq_id=f["faq_id"])
    return chunks


def render_markdown() -> dict[str, str]:
    name = CLINIC["name"]
    a, c, g = CLINIC["address"], CLINIC["contact"], CLINIC["getting_here"]
    header = f"<!-- Generated by data/scripts/generate_knowledge_base.py (v{KB_VERSION}). Edit the script, not this file. -->\n"
    synthetic = "> Synthetic demo data for a fictional clinic. Not a real business.\n\n"

    md_clinic = header + f"# {name} ({CLINIC['name_ar']})\n\n" + synthetic + \
        f"{CLINIC['tagline']}. DHA facility licence {CLINIC['dha_facility_license']}, open since {CLINIC['year_opened']}.\n\n" \
        f"## Location\n\n{a['line1']}, {a['area']}, {a['city']}, {a['country']}\n\n- Landmark: {a['landmark']}\n" \
        f"- Parking: {g['parking']}\n- Metro: {g['metro']}\n- Taxi: {g['taxi']}\n- Accessibility: {g['accessibility']}\n\n" \
        f"## Contact\n\n- Phone: {c['phone']}\n- WhatsApp: {c['whatsapp']}\n- After-hours emergency (patients): {c['emergency_after_hours']}\n" \
        f"- Email: {c['email']}\n- Website: {c['website']}\n\n## Opening hours ({HOURS['timezone']})\n\n| Day | Hours |\n|---|---|\n" + \
        "".join(f"| {d} | {h} |\n" for d, h in HOURS["regular"].items()) + "\n" + \
        "".join(f"- {n}\n" for n in HOURS["notes"]) + \
        f"\n### Ramadan\n\n- Saturday-Thursday: {HOURS['ramadan']['Saturday-Thursday']}\n- Friday: {HOURS['ramadan']['Friday']}\n- {HOURS['ramadan']['notes']}\n\n" \
        "### Public holidays\n\n" + "".join(f"- **{h['holiday']}**: {h['hours']}\n" for h in HOURS["public_holidays"]) + \
        f"\n## Languages\n\n{', '.join(CLINIC['languages_spoken'])}\n\n## Facilities\n\n" + \
        "".join(f"- {f}\n" for f in CLINIC["facilities"])

    md_doctors = header + f"# Doctors at {name}\n\n" + synthetic
    for d in DOCTORS:
        md_doctors += f"## {d['name']} ({d['doctor_id']})\n\n{d['title']}. {d['specialty']}. {d['years_experience']} years of experience.\n\n" \
                      f"- Languages: {', '.join(d['languages'])}\n- Schedule: " + \
                      "; ".join(f"{k} {v}" for k, v in d["schedule"].items()) + f"\n\n{d['bio']}\n\n"

    md_services = header + f"# Services and prices at {name}\n\n" + synthetic + \
        "Self-pay prices in AED, excluding 5% VAT where it applies. Final prices are confirmed after examination.\n\n"
    cat = None
    for s in services_as_dicts():
        if s["category"] != cat:
            cat = s["category"]
            md_services += f"\n## {cat}\n\n| ID | Service | Price | Duration | Visits | Provider(s) |\n|---|---|---|---|---|---|\n"
        md_services += f"| {s['service_id']} | {s['name']} ({s['name_ar']}) | {price_text(s)} | {s['duration_min']} min | {s['visits']} | {doctor_names(s['provider_ids'])} |\n"
    md_services += "\n## Service notes\n\n" + "".join(
        f"- **{s['name']}**: {s['description']} Insurance: {s['insurance_note']}\n" for s in services_as_dicts())

    md_policies = header + f"# Policies at {name}\n\n" + synthetic + "".join(
        f"## {p['title']}\n\n{p['text']}\n\n" for p in POLICIES) + \
        "## Insurance\n\nDirect billing: " + ", ".join(INSURANCE["direct_billing"]) + ".\n\nNot available for direct billing: " + \
        ", ".join(INSURANCE["not_accepted_for_direct_billing"]) + ".\n\n" + "".join(f"- {n}\n" for n in INSURANCE["notes"]) + \
        "\n## Aftercare\n\n" + "".join(f"### {ac['topic']}\n\n{ac['text']}\n\n" for ac in AFTERCARE)

    md_faq = header + f"# Frequently asked questions: {name}\n\n" + synthetic
    for lang, title in [("en", "English"), ("ar", "العربية (Arabic)")]:
        md_faq += f"## {title}\n\n"
        for f in faqs_as_dicts():
            if f["language"] == lang:
                md_faq += f"**{f['question']}**\n\n{f['answer']}\n\n"
    return {"clinic_profile.md": md_clinic, "doctors.md": md_doctors, "services_and_prices.md": md_services,
            "policies.md": md_policies, "faq.md": md_faq}


def main() -> None:
    struct = KB_DIR / "structured"
    docs = KB_DIR / "documents"
    struct.mkdir(parents=True, exist_ok=True)
    docs.mkdir(parents=True, exist_ok=True)
    meta = {"kb_version": KB_VERSION, "last_updated": LAST_UPDATED, "synthetic": True}

    files = {
        "clinic.json": {**meta, "clinic": CLINIC, "hours": HOURS},
        "doctors.json": {**meta, "doctors": DOCTORS},
        "services.json": {**meta, "currency": "AED", "vat_note": "Prices exclude 5% VAT where applicable.",
                          "services": services_as_dicts()},
        "insurance.json": {**meta, **INSURANCE},
        "policies.json": {**meta, "policies": POLICIES, "aftercare": AFTERCARE},
        "faqs.json": {**meta, "faqs": faqs_as_dicts()},
        "sample_conversations.json": {**meta, "conversations": SAMPLE_CONVERSATIONS},
    }
    for fname, obj in files.items():
        (struct / fname).write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for fname, text in render_markdown().items():
        (docs / fname).write_text(text, encoding="utf-8")
    chunks = build_chunks()
    with (KB_DIR / "kb_chunks.jsonl").open("w", encoding="utf-8") as f:
        for ch in chunks:
            f.write(json.dumps(ch, ensure_ascii=False) + "\n")
    print(f"Wrote {len(files)} JSON files, {len(render_markdown())} markdown docs and {len(chunks)} chunks to {KB_DIR}")


if __name__ == "__main__":
    main()
