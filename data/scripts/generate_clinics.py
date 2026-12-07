"""
Generate a synthetic dataset of dental clinics in Dubai, UAE.

Design goals (see data/README.md for the full reasoning):
  * Reproducible: a fixed seed means every run produces the same file.
  * Logical: numbers are derived from each other through a simple business
    model (chairs -> patients -> revenue; area + staff -> costs), so the
    correlations an analyst finds are real, not accidental.
  * Messy on purpose: realistic missing values (with different missingness
    mechanisms) and a handful of documented outliers.
  * Zero dependencies: Python standard library only, so anyone can run it.

Usage:
    python data/scripts/generate_clinics.py            # writes data/raw/dubai_dental_clinics.csv
    python data/scripts/generate_clinics.py --rows 500 --seed 7
"""

from __future__ import annotations

import argparse
import csv
import math
import random
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[1]
DEFAULT_OUT = DATA_DIR / "raw" / "dubai_dental_clinics.csv"
REFERENCE_YEAR = 2026  # "today" for the dataset; keeps the output stable over time

# --------------------------------------------------------------------------
# Reference data
# --------------------------------------------------------------------------

# area -> (latitude, longitude, affluence multiplier, monthly rent per chair in AED)
# Affluence drives prices/revenue; rent drives operating cost. Values are
# approximations for realism, not market data.
AREAS = {
    "Jumeirah":                (25.2048, 55.2450, 1.40, 16000),
    "Umm Suqeim":              (25.1500, 55.2100, 1.30, 15000),
    "Palm Jumeirah":           (25.1124, 55.1390, 1.60, 20000),
    "Dubai Marina":            (25.0805, 55.1403, 1.35, 16500),
    "Jumeirah Lakes Towers":   (25.0693, 55.1428, 1.15, 12000),
    "Downtown Dubai":          (25.1972, 55.2744, 1.45, 19000),
    "Business Bay":            (25.1857, 55.2630, 1.25, 15000),
    "DIFC":                    (25.2125, 55.2811, 1.50, 21000),
    "Dubai Healthcare City":   (25.2300, 55.3220, 1.30, 14000),
    "Al Barsha":               (25.1130, 55.2000, 1.00, 10500),
    "Jumeirah Village Circle": (25.0600, 55.2090, 0.95, 9000),
    "Arabian Ranches":         (25.0560, 55.2680, 1.20, 12500),
    "Motor City":              (25.0470, 55.2360, 1.00, 9500),
    "Dubai Silicon Oasis":     (25.1180, 55.3830, 0.90, 8500),
    "Mirdif":                  (25.2190, 55.4210, 1.00, 9500),
    "Al Warqa":                (25.1930, 55.4140, 0.85, 8000),
    "Deira":                   (25.2710, 55.3090, 0.80, 8500),
    "Bur Dubai":               (25.2540, 55.2970, 0.85, 9000),
    "Al Karama":               (25.2400, 55.3030, 0.80, 8000),
    "Satwa":                   (25.2250, 55.2750, 0.85, 8500),
    "Al Qusais":               (25.2790, 55.3790, 0.75, 7000),
    "Al Nahda":                (25.2880, 55.3690, 0.80, 7500),
    "International City":      (25.1650, 55.4080, 0.65, 5500),
    "Discovery Gardens":       (25.0400, 55.1350, 0.75, 6500),
}
# How common clinics are in each area (busier/denser areas host more clinics).
AREA_WEIGHTS = {
    "Jumeirah": 9, "Umm Suqeim": 4, "Palm Jumeirah": 3, "Dubai Marina": 8,
    "Jumeirah Lakes Towers": 6, "Downtown Dubai": 5, "Business Bay": 7, "DIFC": 3,
    "Dubai Healthcare City": 6, "Al Barsha": 8, "Jumeirah Village Circle": 6,
    "Arabian Ranches": 3, "Motor City": 3, "Dubai Silicon Oasis": 4, "Mirdif": 5,
    "Al Warqa": 3, "Deira": 8, "Bur Dubai": 7, "Al Karama": 6, "Satwa": 3,
    "Al Qusais": 5, "Al Nahda": 4, "International City": 4, "Discovery Gardens": 3,
}

# clinic_type -> (weight, chairs range, core services, price-level bias)
CLINIC_TYPES = {
    "General Dentistry":          (34, (2, 6),  ["Check-up & Cleaning", "Fillings", "Extractions", "Root Canal Treatment", "Teeth Whitening", "Crowns & Bridges"], 0.0),
    "Multi-specialty Dental":     (22, (5, 14), ["Check-up & Cleaning", "Fillings", "Root Canal Treatment", "Dental Implants", "Orthodontics (Braces)", "Clear Aligners", "Crowns & Bridges", "Gum Treatment"], 0.4),
    "Cosmetic & Aesthetic":       (12, (3, 8),  ["Teeth Whitening", "Porcelain Veneers", "Smile Makeover", "Composite Bonding", "Clear Aligners"], 1.1),
    "Orthodontics":               (9,  (2, 6),  ["Orthodontics (Braces)", "Clear Aligners", "Retainers"], 0.5),
    "Pediatric Dentistry":        (8,  (2, 6),  ["Kids Check-up", "Fluoride Treatment", "Fissure Sealants", "Fillings", "Space Maintainers"], 0.2),
    "Implant & Oral Surgery":     (7,  (3, 8),  ["Dental Implants", "Wisdom Tooth Surgery", "Bone Grafting", "Extractions", "All-on-4"], 0.8),
    "Hospital Dental Department": (5,  (6, 16), ["Check-up & Cleaning", "Fillings", "Root Canal Treatment", "Dental Implants", "Wisdom Tooth Surgery", "Emergency Dental Care", "Gum Treatment"], 0.3),
    "Budget / Community Clinic":  (6,  (2, 5),  ["Check-up & Cleaning", "Fillings", "Extractions", "Dentures"], -1.2),
}
EXTRA_SERVICES = [
    "Emergency Dental Care", "Teeth Whitening", "Night Guards", "Dentures", "Gum Treatment",
    "Digital X-ray (OPG)", "Sedation Dentistry", "Kids Check-up", "Clear Aligners",
    "Crowns & Bridges", "Composite Bonding", "TMJ Treatment", "Sleep Apnea Appliances",
]

LANGUAGES = ["English", "Arabic", "Hindi", "Urdu", "Malayalam", "Tagalog", "Russian",
             "French", "Persian", "German", "Spanish", "Chinese"]
LANGUAGE_WEIGHTS = [0, 0, 30, 25, 20, 18, 14, 12, 8, 6, 5, 4]  # English/Arabic always included

INSURERS = ["Daman", "Dubai Health Insurance (Saada)", "AXA / GIG Gulf", "Sukoon (Oman Insurance)",
            "Bupa Global", "Cigna", "MetLife", "Allianz Care", "NAS", "Nextcare", "Neuron",
            "Mednet", "Now Health", "Aetna International"]
# premium insurers are more likely at higher price levels, network/basic ones at lower levels
PREMIUM_INSURERS = {"Bupa Global", "Cigna", "Allianz Care", "Aetna International", "Now Health", "MetLife"}

NAME_PREFIXES = ["Pearl", "Oasis", "Falcon", "Crescent", "Dune", "Palm", "Saffron", "Lulu",
                 "Noor", "Marjan", "Sidra", "Ghaf", "Zayna", "Bright", "Azure", "Sandstone",
                 "Mirage", "Sapphire", "Golden Sands", "Al Wasl", "Creekside", "Skyline",
                 "Coral", "Amber", "Jasmine", "Cedar", "Harbour", "Lotus", "Opal", "Meridian",
                 "Nakheel", "Qamar", "Rawda", "Silverline", "Bayview", "Desert Rose"]
NAME_SUFFIX_BY_TYPE = {
    "General Dentistry": ["Dental Clinic", "Dental Care", "Family Dental"],
    "Multi-specialty Dental": ["Dental Centre", "Dental Specialists", "Dental Group"],
    "Cosmetic & Aesthetic": ["Smile Studio", "Aesthetic Dentistry", "Cosmetic Dental Lounge"],
    "Orthodontics": ["Orthodontic Centre", "Braces & Aligners", "Ortho Clinic"],
    "Pediatric Dentistry": ["Kids Dental", "Pediatric Dental Clinic", "Little Smiles Dental"],
    "Implant & Oral Surgery": ["Implant Centre", "Oral Surgery Clinic", "Implant & Surgery"],
    "Hospital Dental Department": ["Hospital - Dental Dept.", "Medical Center - Dental"],
    "Budget / Community Clinic": ["Medical & Dental Clinic", "Dental Polyclinic"],
}

PRICE_MULT = {1: 0.72, 2: 0.90, 3: 1.30, 4: 2.00}  # revenue per patient vs. a mid-market baseline
COLUMNS = [
    "clinic_id", "clinic_name", "area", "emirate", "latitude", "longitude", "clinic_type",
    "price_level", "avg_consultation_fee_aed", "rating", "review_count", "services_offered",
    "num_services", "dental_chairs", "num_dentists", "daily_patient_capacity", "year_opened",
    "dha_license_no", "languages_spoken", "insurance_accepted", "num_insurers_accepted",
    "weekday_hours", "friday_hours", "open_7_days", "emergency_service", "online_booking",
    "monthly_inbound_calls", "missed_call_rate_pct", "no_show_rate_pct",
    "monthly_revenue_aed", "monthly_operating_cost_aed",
]


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def weighted_choice(rng: random.Random, weights: dict):
    keys = list(weights)
    return rng.choices(keys, weights=[weights[k] for k in keys], k=1)[0]


def pick_price_level(rng: random.Random, affluence: float, type_bias: float) -> int:
    # latent "premium-ness" score -> 1..4
    score = (affluence - 1.0) * 3.0 + type_bias + rng.gauss(0, 0.8)
    if score < -1.0:
        return 1
    if score < 0.4:
        return 2
    if score < 1.5:
        return 3
    return 4


def round_to(x: float, base: int) -> int:
    return int(base * round(x / base))


# --------------------------------------------------------------------------
# Row generation
# --------------------------------------------------------------------------

def make_clinic(rng: random.Random, idx: int, used_names: set) -> dict:
    area = weighted_choice(rng, AREA_WEIGHTS)
    lat, lon, affluence, rent_per_chair = AREAS[area]
    ctype = weighted_choice(rng, {k: v[0] for k, v in CLINIC_TYPES.items()})
    _, (cmin, cmax), core_services, type_bias = CLINIC_TYPES[ctype]

    # Name: unique, sometimes with the area appended ("Pearl Dental Clinic - Marina")
    for _ in range(50):
        name = f"{rng.choice(NAME_PREFIXES)} {rng.choice(NAME_SUFFIX_BY_TYPE[ctype])}"
        if rng.random() < 0.3:
            name += f" - {area}"
        if name not in used_names:
            break
    used_names.add(name)

    price_level = pick_price_level(rng, affluence, type_bias)
    year_opened = int(clamp(round(REFERENCE_YEAR - rng.expovariate(1 / 9)), 1995, REFERENCE_YEAR))
    age = REFERENCE_YEAR - year_opened

    # Capacity: chairs -> dentists -> patients/day
    chairs = rng.randint(cmin, cmax)
    if age > 12 and rng.random() < 0.3:  # established clinics tend to have expanded
        chairs += rng.randint(1, 3)
    dentists = max(1, round(chairs * rng.uniform(0.6, 1.1)))
    patients_per_chair = rng.uniform(5, 9) if price_level <= 2 else rng.uniform(3.5, 7)
    daily_capacity = round(chairs * patients_per_chair)

    # Services: the type's core list plus a few extras
    services = list(core_services)
    for s in rng.sample(EXTRA_SERVICES, k=rng.randint(0, 4)):
        if s not in services:
            services.append(s)
    emergency = "Emergency Dental Care" in services or (ctype == "Hospital Dental Department")
    if emergency and "Emergency Dental Care" not in services:
        services.append("Emergency Dental Care")

    # Languages: English + Arabic almost everywhere, plus staff languages
    langs = ["English"]
    if rng.random() < 0.88:
        langs.append("Arabic")
    extra = rng.choices(LANGUAGES, weights=LANGUAGE_WEIGHTS, k=rng.randint(1, 3))
    langs += [l for l in dict.fromkeys(extra) if l not in langs]

    # Insurance: budget clinics take basic/network plans; luxury clinics fewer, premium plans
    if price_level == 4 and rng.random() < 0.35:
        insurers = []  # self-pay only
    else:
        pool = []
        for ins in INSURERS:
            w = 1.0
            if ins in PREMIUM_INSURERS:
                w = 0.4 + 0.3 * price_level
            else:
                w = 1.6 - 0.25 * price_level
            if rng.random() < clamp(w * 0.45, 0.05, 0.95):
                pool.append(ins)
        insurers = pool or [rng.choice(INSURERS)]

    # Hours: UAE weekend is Sat-Sun for government, but most private clinics open Sat-Thu
    open_time = rng.choice(["08:00", "09:00", "09:00", "10:00"])
    close_time = rng.choice(["18:00", "20:00", "21:00", "21:00", "22:00"])
    if ctype == "Hospital Dental Department" and rng.random() < 0.4:
        weekday_hours, friday_hours = "00:00-24:00", "00:00-24:00"
    else:
        weekday_hours = f"{open_time}-{close_time}"
        friday_hours = rng.choice(["Closed", "14:00-21:00", "16:00-22:00", "09:00-12:00, 16:00-21:00"])
    open_7_days = friday_hours != "Closed"

    # Ratings: premium clinics slightly higher, budget slightly lower, plenty of noise
    rating = clamp(rng.gauss(4.25 + 0.1 * (price_level - 2.5), 0.35), 2.6, 5.0)
    review_count = int(rng.lognormvariate(math.log(40 + 25 * age + 15 * chairs), 0.6))

    # Fee for a first consultation
    consult_fee = round_to(rng.uniform(150, 250) * PRICE_MULT[price_level] * affluence ** 0.5, 50)

    # ---- Business model -------------------------------------------------
    # revenue = working days * patients/day * utilisation * revenue per visit
    utilisation = clamp(rng.gauss(0.55 + min(age, 10) * 0.025, 0.1), 0.25, 0.95)
    revenue_per_visit = 800 * PRICE_MULT[price_level] * affluence * rng.uniform(0.85, 1.15)
    working_days = 26 if open_7_days else 24
    revenue = working_days * daily_capacity * utilisation * revenue_per_visit

    rent = chairs * rent_per_chair * rng.uniform(0.85, 1.15)
    # Dubai dentists are commonly paid a base + % of what they bill, so a large part
    # of staff cost is variable; nurses/reception/admin scale with chairs.
    staff = revenue * rng.uniform(0.26, 0.34) + dentists * rng.uniform(6000, 12000) \
        + chairs * rng.uniform(5000, 9000) * (0.6 + 0.15 * price_level)
    materials = revenue * rng.uniform(0.10, 0.16)          # consumables + lab fees
    other = chairs * rng.uniform(2500, 6000) + 0.04 * revenue     # marketing, utilities, software, licences
    costs = rent + staff + materials + other
    if age <= 1:
        costs *= rng.uniform(1.1, 1.35)                    # ramp-up: marketing, under-used staff

    # Call metrics (what an AI receptionist would improve)
    inbound_calls = round(daily_capacity * working_days * rng.uniform(0.6, 1.1))
    missed_call_rate = clamp(rng.gauss(22 - 2 * (chairs > 8), 7), 3, 48)
    no_show_rate = clamp(rng.gauss(11 + (3 if price_level == 1 else 0), 3.5), 2, 28)

    return {
        "clinic_id": f"DXB-DC-{idx:04d}",
        "clinic_name": name,
        "area": area,
        "emirate": "Dubai",
        "latitude": round(lat + rng.uniform(-0.012, 0.012), 5),
        "longitude": round(lon + rng.uniform(-0.012, 0.012), 5),
        "clinic_type": ctype,
        "price_level": price_level,
        "avg_consultation_fee_aed": consult_fee,
        "rating": round(rating, 1),
        "review_count": review_count,
        "services_offered": "|".join(services),
        "num_services": len(services),
        "dental_chairs": chairs,
        "num_dentists": dentists,
        "daily_patient_capacity": daily_capacity,
        "year_opened": year_opened,
        "dha_license_no": f"DHA-F-{rng.randint(1000000, 9999999)}",
        "languages_spoken": "|".join(langs),
        "insurance_accepted": "|".join(insurers) if insurers else "None (self-pay)",
        "num_insurers_accepted": len(insurers),
        "weekday_hours": weekday_hours,
        "friday_hours": friday_hours,
        "open_7_days": open_7_days,
        "emergency_service": emergency,
        "online_booking": rng.random() < (0.45 + 0.1 * price_level),
        "monthly_inbound_calls": inbound_calls,
        "missed_call_rate_pct": round(missed_call_rate, 1),
        "no_show_rate_pct": round(no_show_rate, 1),
        "monthly_revenue_aed": round_to(revenue, 100),
        "monthly_operating_cost_aed": round_to(costs, 100),
    }


def make_flagship() -> dict:
    """Row for the clinic described in data/knowledge_base (kept consistent with it)."""
    return {
        "clinic_id": "DXB-DC-0001",
        "clinic_name": "Pearl Coast Dental Clinic",
        "area": "Jumeirah",
        "emirate": "Dubai",
        "latitude": 25.20871,
        "longitude": 55.25402,
        "clinic_type": "Multi-specialty Dental",
        "price_level": 3,
        "avg_consultation_fee_aed": 250,
        "rating": 4.7,
        "review_count": 1184,
        "services_offered": "|".join([
            "Check-up & Cleaning", "Fillings", "Root Canal Treatment", "Dental Implants",
            "Orthodontics (Braces)", "Clear Aligners", "Crowns & Bridges", "Gum Treatment",
            "Teeth Whitening", "Porcelain Veneers", "Kids Check-up", "Fluoride Treatment",
            "Fissure Sealants", "Wisdom Tooth Surgery", "Extractions", "Night Guards",
            "Digital X-ray (OPG)", "Emergency Dental Care"]),
        "num_services": 18,
        "dental_chairs": 8,
        "num_dentists": 6,
        "daily_patient_capacity": 52,
        "year_opened": 2016,
        "dha_license_no": "DHA-F-4821736",
        "languages_spoken": "English|Arabic|Hindi|Malayalam|Russian|French|Persian|Tagalog",
        "insurance_accepted": "|".join(["Daman", "AXA / GIG Gulf", "Sukoon (Oman Insurance)", "Bupa Global",
                                        "Cigna", "MetLife", "NAS", "Nextcare", "Neuron"]),
        "num_insurers_accepted": 9,
        "weekday_hours": "09:00-21:00",
        "friday_hours": "14:00-21:00",
        "open_7_days": True,
        "emergency_service": True,
        "online_booking": True,
        "monthly_inbound_calls": 1450,
        "missed_call_rate_pct": 18.5,
        "no_show_rate_pct": 9.0,
        "monthly_revenue_aed": 1012000,
        "monthly_operating_cost_aed": 784000,
    }


# --------------------------------------------------------------------------
# Messiness: missing values and outliers
# --------------------------------------------------------------------------

def inject_missing(rng: random.Random, rows: list[dict]) -> None:
    """Three missingness mechanisms, as you'd see in real scraped/surveyed data."""
    for r in rows:
        if r["clinic_id"] == "DXB-DC-0001":
            continue
        # MNAR-ish: brand-new clinics often have no public reviews yet
        if r["year_opened"] >= REFERENCE_YEAR - 1 and rng.random() < 0.6:
            r["rating"] = None
            r["review_count"] = None
        # MAR: private financials are withheld more often by premium clinics
        if rng.random() < 0.04 + 0.025 * r["price_level"]:
            r["monthly_revenue_aed"] = None
            if rng.random() < 0.6:
                r["monthly_operating_cost_aed"] = None
        # MCAR: random gaps in directory-style fields
        for col, p in [("operating_cost_only", 0.03), ("languages_spoken", 0.03),
                       ("year_opened", 0.02), ("missed_call_rate_pct", 0.05),
                       ("no_show_rate_pct", 0.05), ("avg_consultation_fee_aed", 0.03),
                       ("friday_hours", 0.02)]:
            if rng.random() < p:
                if col == "operating_cost_only":
                    r["monthly_operating_cost_aed"] = None
                else:
                    r[col] = None


def inject_outliers(rows: list[dict]) -> dict:
    """Deterministic, documented outliers. Returns {clinic_id: description} for the README."""
    notes = {}

    def row(cid):
        return next(r for r in rows if r["clinic_id"] == cid)

    # 1. A mega hospital dental department (genuine, not an error)
    r = row("DXB-DC-0037")
    r.update(clinic_type="Hospital Dental Department", area="Dubai Healthcare City",
             clinic_name="Meridian Medical City Hospital - Dental Dept.",
             dental_chairs=42, num_dentists=55, daily_patient_capacity=310, price_level=3,
             weekday_hours="00:00-24:00", friday_hours="00:00-24:00", open_7_days=True,
             emergency_service=True, monthly_inbound_calls=9800,
             monthly_revenue_aed=6_850_000, monthly_operating_cost_aed=5_420_000,
             review_count=4210, rating=4.1)
    notes[r["clinic_id"]] = "Genuine extreme: 42-chair hospital dental department (capacity and revenue ~6x the median)."

    # 2. Ultra-luxury cosmetic clinic (genuine)
    r = row("DXB-DC-0088")
    r.update(clinic_type="Cosmetic & Aesthetic", area="Palm Jumeirah", price_level=4,
             clinic_name="Opal Smile Studio - Palm Jumeirah", dental_chairs=4, num_dentists=3,
             daily_patient_capacity=12, avg_consultation_fee_aed=1500,
             monthly_revenue_aed=2_950_000, monthly_operating_cost_aed=1_310_000,
             insurance_accepted="None (self-pay)", num_insurers_accepted=0)
    notes[r["clinic_id"]] = "Genuine extreme: luxury veneer studio, revenue per chair ~10x typical; self-pay only."

    # 3. Viral marketing review spike (suspicious but real-world)
    r = row("DXB-DC-0142")
    r.update(review_count=9800, rating=4.9)
    notes[r["clinic_id"]] = "Suspicious: 9,800 reviews for a small clinic (incentivised-review campaign). Consider capping/flagging."

    # 4. Perfect rating from a tiny sample
    r = row("DXB-DC-0173")
    r.update(rating=5.0, review_count=4, year_opened=REFERENCE_YEAR)
    notes[r["clinic_id"]] = "Small-sample extreme: 5.0 rating from 4 reviews. Use a Bayesian/weighted rating."

    # 5. Loss-making new clinic
    r = row("DXB-DC-0211")
    r.update(year_opened=REFERENCE_YEAR, monthly_revenue_aed=118_000, monthly_operating_cost_aed=402_000,
             rating=None, review_count=None)
    notes[r["clinic_id"]] = "Genuine extreme: new clinic with costs ~3.4x revenue (ramp-up phase)."

    # 6. Very old clinic
    r = row("DXB-DC-0064")
    r.update(year_opened=1979, area="Deira", clinic_name="Creekside Family Dental",
             review_count=2650)
    notes[r["clinic_id"]] = "Genuine extreme: opened 1979, decades older than the rest."

    # 7. Data-entry error: annual revenue typed into the monthly column
    r = row("DXB-DC-0255")
    if r["monthly_revenue_aed"] is None:
        r["monthly_revenue_aed"] = 400_000
    r["monthly_revenue_aed"] = r["monthly_revenue_aed"] * 12
    notes[r["clinic_id"]] = "ERROR: annual revenue entered as monthly (x12). Should be detected and corrected/excluded."

    # 8. Data-entry error: impossible missed-call rate
    r = row("DXB-DC-0119")
    r["missed_call_rate_pct"] = 182.0
    notes[r["clinic_id"]] = "ERROR: missed_call_rate_pct = 182 (> 100%, impossible). Likely a typo for 18.2."
    return notes


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def generate(rows: int = 300, seed: int = 42) -> tuple[list[dict], dict]:
    rng = random.Random(seed)
    # reserve names used by the flagship and the hand-made outliers so they stay unique
    used = {"Pearl Coast Dental Clinic", "Meridian Medical City Hospital - Dental Dept.",
            "Opal Smile Studio - Palm Jumeirah", "Creekside Family Dental"}
    data = [make_flagship()] + [make_clinic(rng, i, used) for i in range(2, rows + 1)]
    inject_missing(rng, data)
    notes = inject_outliers(data) if rows >= 255 else {}
    return data, notes


def write_csv(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r[k] is None else r[k]) for k in COLUMNS})


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--rows", type=int, default=300)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = p.parse_args()
    rows, notes = generate(args.rows, args.seed)
    write_csv(rows, args.out)
    print(f"Wrote {len(rows)} clinics to {args.out}")
    for cid, note in notes.items():
        print(f"  outlier {cid}: {note}")


if __name__ == "__main__":
    main()
