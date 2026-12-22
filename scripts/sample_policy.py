"""Sample policies for the tests and the install check, in the sentences the rules know."""

from app.policy import terms

SENTENCES = {
    "1.1": "Hospitalisation means admission for at least 24 consecutive hours, except day "
    "care procedures listed in Annexure II.",
    "1.2": "Network hospital means a hospital empanelled with Starr Health.",
    "1.3": "Sum insured is the maximum amount payable in a policy year.",
    "2.1": "In-patient treatment: room rent, nursing, doctor and surgeon fees, OT charges, "
    "medicines, implants, consumables and diagnostics incurred during hospitalisation, "
    "subject to the limits in Section 4.",
    "3.1": "Expenses for any illness contracted within 30 days of the first policy start date "
    "are not payable. This does not apply to accidents.",
    "3.2": "Treatment of cataract, inguinal hernia, knee replacement, hysterectomy and kidney "
    "stones is payable only after 24 months of continuous coverage from the first policy "
    "start date.",
    "4.1": "Room rent is payable up to {room} per day for a normal room and {icu} per day for "
    "ICU.",
    "4.2": "If the insured stays in a room with rent above the limit in 4.1, room rent is paid "
    "up to the limit, and nursing charges, doctor visit charges, surgeon fees, anaesthetist "
    "fees and OT charges are paid in the same proportion as the room rent limit bears to the "
    "room rent actually charged. Pharmacy, implants, consumables and diagnostics are not "
    "reduced.",
    "4.3": "Cataract surgery is paid up to INR {cataract} per eye, inclusive of all charges, "
    "after other deductions.",
    "5.1": "The following are not payable: admission kit, toiletries, attendant charges, "
    "documentation charges, gloves, diet charges for attendant, telephone charges, cosmetic "
    "charges.",
    "5.2": "Cosmetic treatment, self-inflicted injury and treatment outside India are excluded.",
    "6.1": "{copay}",
    "7.2": "The company may seek further documents.",
    "7.4": "Claims supported by altered documents will be investigated.",
}
LIMITS = {
    "SMART": dict(
        room="1% of the sum insured",
        icu="2% of the sum insured",
        cataract="40,000",
        copay="A co-payment of 10% applies when the insured person is aged 61 or above at "
        "admission, after all other deductions and sub-limits.",
    ),
    "FAMILY": dict(
        room="INR 6,000",
        icu="INR 12,000",
        cataract="35,000",
        copay="No co-payment applies.",
    ),
    "SENIOR": dict(
        room="INR 5,000",
        icu="INR 10,000",
        cataract="30,000",
        copay="A co-payment of 20% applies to every admissible claim, after all other "
        "deductions and sub-limits.",
    ),
}


def clause_texts(plan):
    return {code: text.format(**LIMITS[plan]) for code, text in SENTENCES.items()}


def policy(plan="SMART", changes=()):
    """One plan. Changes replace the text of a clause, and None deletes it."""
    texts = clause_texts(plan) | dict(changes)
    clauses = {code: dict(page=1, text=text) for code, text in texts.items() if text}
    found, unfamiliar = terms(clauses)
    return dict(plan=plan, clauses=clauses, terms=found, unfamiliar=unfamiliar)
