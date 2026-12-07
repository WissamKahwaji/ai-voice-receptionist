# Data: Dubai dental clinics dataset and flagship clinic knowledge base

Everything in this folder is **synthetic**. Clinic names, phone numbers, licence numbers, doctors and prices are invented for a learning project. Do not present them as real businesses.

```
data/
├── raw/dubai_dental_clinics.csv        # 300 clinics, 31 columns (market dataset for analysis)
├── knowledge_base/                     # what the AI receptionist knows about ONE clinic
│   ├── structured/*.json               # source of truth: clinic, hours, doctors, services, insurance, policies, FAQs
│   ├── documents/*.md                  # human-readable versions, rendered from the same data
│   └── kb_chunks.jsonl                 # 83 ready-to-embed chunks with metadata (for RAG)
└── scripts/
    ├── generate_clinics.py             # builds the CSV (fixed seed 42)
    ├── generate_knowledge_base.py      # builds the knowledge base
    └── validate_data.py                # profiles the CSV and checks the KB is consistent
```

## How to reproduce

Python 3.10+ and the standard library only (no `pip install`, no local AI tools).

```bash
python data/scripts/generate_clinics.py            # same output every run (seed 42)
python data/scripts/generate_knowledge_base.py
python data/scripts/validate_data.py               # should end with "All consistency checks passed."
```

Never edit the generated files by hand. Change the script and re-run it, so the data and the code that produced it never drift apart.

## Why two different datasets?

They answer different questions, so they are built differently.

| | Clinics dataset (CSV) | Knowledge base (KB) |
|---|---|---|
| Purpose | Analysis: the Dubai market, pricing, where call handling is weak (the business case for an AI receptionist) | Grounding: the facts the receptionist says on a call |
| Shape | One row per clinic, one table | Nested JSON + markdown + chunks |
| Messiness | Deliberately messy (missing values, outliers) | Deliberately clean and consistent; wrong facts here become wrong answers to patients |

The flagship clinic, **Pearl Coast Dental Clinic** (`DXB-DC-0001`, Jumeirah 2), appears in both, and `validate_data.py` checks that its name, hours, chairs and insurers agree across the two.

## Clinics dataset: data dictionary

| Column | Type | Description |
|---|---|---|
| `clinic_id` | string | Unique ID, `DXB-DC-0001` to `DXB-DC-0300`. Primary key. |
| `clinic_name` | string | Fictional name, unique. |
| `area` | category | Dubai neighbourhood (24 areas, e.g. Jumeirah, Dubai Marina, Deira, Business Bay, JLT). |
| `emirate` | category | Always `Dubai` (kept so the schema can grow to other emirates). |
| `latitude`, `longitude` | float | Approximate point near the area centre (jittered). |
| `clinic_type` | category | General Dentistry, Multi-specialty Dental, Cosmetic & Aesthetic, Orthodontics, Pediatric Dentistry, Implant & Oral Surgery, Hospital Dental Department, Budget / Community Clinic. |
| `price_level` | int 1-4 | 1 = budget, 4 = luxury. Driven by area affluence + clinic type. |
| `avg_consultation_fee_aed` | int | First consultation fee in AED. |
| `rating` | float 1-5 | Public review rating. |
| `review_count` | int | Number of public reviews. Grows with clinic age and size. |
| `services_offered` | string list | Pipe-separated (`|`). Core services for the type + random extras. |
| `num_services` | int | Count of `services_offered`. |
| `dental_chairs` | int | Physical capacity. The main size driver. |
| `num_dentists` | int | Dentists on staff (0.6-1.1 per chair). |
| `daily_patient_capacity` | int | Max patients per day (chairs x patients per chair). |
| `year_opened` | int | 1979-2026. |
| `dha_license_no` | string | Fictional Dubai Health Authority facility licence (`DHA-F-#######`). |
| `languages_spoken` | string list | Pipe-separated. English almost always, Arabic in ~88%. |
| `insurance_accepted` | string list | Pipe-separated insurers, or `None (self-pay)`. |
| `num_insurers_accepted` | int | Count of insurers. |
| `weekday_hours` | string | Saturday-Thursday hours, `HH:MM-HH:MM`. `00:00-24:00` = 24 hours. |
| `friday_hours` | string | Friday hours or `Closed` (many clinics open after Jumu'ah prayer). |
| `open_7_days` | bool | True when open on Friday. |
| `emergency_service` | bool | Offers emergency dental care. |
| `online_booking` | bool | Has online booking. |
| `monthly_inbound_calls` | int | Phone calls received per month. |
| `missed_call_rate_pct` | float | % of calls not answered. **This is the problem the AI receptionist solves.** |
| `no_show_rate_pct` | float | % of booked appointments where the patient did not come. |
| `monthly_revenue_aed` | int | Monthly revenue in AED. |
| `monthly_operating_cost_aed` | int | Monthly costs in AED (rent, staff, materials, overheads). |

Profit is not stored on purpose: derive `profit = revenue - cost` and `margin = profit / revenue` yourself. Storing derived columns invites inconsistency when one input changes.

## How the numbers are generated (why they are "logical")

Every financial number comes from a small business model, so the correlations you find are real:

```
area        -> affluence multiplier, rent per chair
type + area -> price_level (1-4)
chairs      -> dentists, daily_patient_capacity
age         -> utilisation (older clinics are busier), review_count
revenue     = working_days x capacity x utilisation x revenue_per_visit(price_level, affluence)
costs       = rent(area, chairs) + staff(~30% of revenue + fixed per chair)
              + materials(10-16% of revenue) + overheads(+ ramp-up cost if opened in the last year)
```

Results: median monthly revenue about AED 500k, median margin about 21%, margins rising with price level (budget ~8%, luxury ~32%), and about 12% of clinics loss-making, mostly ones that opened in 2024-2026.

## Missing values (and why there are three kinds)

Real data is not missing at random, and the right fix depends on *why* it is missing. Each kind is planted on purpose:

| Mechanism | Columns | Story | Typical handling |
|---|---|---|---|
| **Structural / MNAR** (missing not at random) | `rating`, `review_count` | Clinics opened in 2025-2026 often have no reviews yet. | Don't impute a fake 4.3; add a `has_reviews` flag. |
| **MAR** (missing at random, depends on another column) | `monthly_revenue_aed`, `monthly_operating_cost_aed` | Premium clinics withhold financials more often (rate rises with `price_level`). | Impute within `price_level` / `clinic_type` groups, or model it. |
| **MCAR** (completely at random) | `languages_spoken`, `year_opened`, `missed_call_rate_pct`, `no_show_rate_pct`, `avg_consultation_fee_aed`, `friday_hours` | Random gaps from data entry. | Simple median/mode imputation is acceptable. |

Run `validate_data.py` to see the counts (about 2-11% per column).

## Outliers

Two kinds are planted: **genuine extremes** (real, keep them, but they will distort averages) and **errors** (fix or drop).

| clinic_id | Kind | What it is |
|---|---|---|
| DXB-DC-0037 | Genuine | 42-chair hospital dental department, revenue ~AED 6.9M/month. |
| DXB-DC-0088 | Genuine | Luxury veneer studio on the Palm: AED 1,500 consultation, revenue per chair ~10x typical, self-pay only. |
| DXB-DC-0064 | Genuine | Opened in 1979, decades older than the rest. |
| DXB-DC-0211 | Genuine | New clinic whose costs are ~3.4x revenue. Not caught by a per-column outlier test; you only see it in the **margin ratio**. |
| DXB-DC-0142 | Suspicious | 9,800 reviews and a 4.9 rating for a small clinic (incentivised reviews). |
| DXB-DC-0173 | Small sample | 5.0 rating from 4 reviews. Use a weighted rating, not the raw one. |
| DXB-DC-0255 | **Error** | Annual revenue typed into the monthly column (x12). |
| DXB-DC-0119 | **Error** | `missed_call_rate_pct = 182`, which is impossible (> 100%). |

`validate_data.py` also flags a few clinics that were *not* planted (for example DXB-DC-0132 and DXB-DC-0133, large luxury multi-specialty clinics in DIFC and Jumeirah). That is a useful lesson: a statistical outlier test finds unusual rows, but only domain knowledge tells you whether a row is wrong.

## Knowledge base design

**1. Structured JSON is the source of truth.** Facts that must be exactly right (prices, opening hours, which doctor works on Tuesday) live in JSON. Later, the agent will read them through tools (for example `get_service_price("SV-031")`, `get_doctor_schedule("DR-05")`) instead of having the LLM paraphrase a retrieved paragraph. LLMs are good at language and bad at reliably copying numbers, so we keep numbers out of their memory.

**2. RAG is for the soft knowledge.** Policies, FAQs, aftercare and "where do I park?" are free text, so they are retrieved by meaning. `kb_chunks.jsonl` is ready to embed. Each chunk:
- covers one topic (one service, one doctor, one policy, one FAQ), so retrieval returns a precise answer, not a page;
- repeats the clinic name and subject, so it makes sense on its own when retrieved without its neighbours;
- carries metadata (`doc_type`, `language`, `service_id`, `doctor_id`, `kb_version`) so we can filter, for example Arabic FAQs only, and trace which KB version an answer came from;
- stays under ~750 characters (well below typical embedding limits).

**3. Markdown is rendered, not written.** `documents/*.md` are generated from the same Python data, so the human version and the machine version can never disagree.

**4. Dubai-specific details** the agent must handle: Friday opening after Jumu'ah prayer, Ramadan hours, Eid closures, AED prices with 5% VAT on cosmetic work, Emirates ID, DHA licensing, local insurers and pre-approval, and emergency number 998 (ambulance).

**5. Safety boundaries are data too.** `POL-RECEPTIONIST` and `POL-EMERG` state what the agent may and may not do (no diagnosis, hand off billing disputes and upset callers, emergency guidance first). These will feed the system prompt and the evaluation tests.

**6. `sample_conversations.json`** holds four example calls (booking, emergency triage, an Arabic price question, a human handoff). They are seeds for prompt design and for the evaluation set later.

### Knowledge base contents

| File | Contents |
|---|---|
| `clinic.json` | Name (EN/AR), address, landmark, parking, metro, contact, licence, languages, facilities, regular / Ramadan / public-holiday hours |
| `doctors.json` | 6 dentists + 1 hygienist: specialty, languages, gender, weekly schedule, bio |
| `services.json` | 25 services in 7 categories: AED price range, unit, duration, number of visits, providers, bookable directly or after consultation, insurance note |
| `insurance.json` | Direct-billing insurers, insurers not billed directly, coverage rules |
| `policies.json` | Booking, cancellation (24 h, AED 150/300 fee), lateness, payment and instalments, quotes, emergencies, knocked-out tooth first aid, privacy, minors, complaints, receptionist scope; aftercare |
| `faqs.json` | 28 FAQs: 18 English, 10 Arabic |
| `sample_conversations.json` | 4 example calls |

## Ideas for analysis

- Does `missed_call_rate_pct` relate to `rating` or revenue? (It is generated independently, so a good analysis should find no strong effect. Don't invent one.)
- Revenue per chair by `price_level` and `area`.
- Which areas are under-served for pediatric or emergency care?
- How many monthly calls are missed across the market, and what is that worth in AED? That is the business case for the receptionist.
