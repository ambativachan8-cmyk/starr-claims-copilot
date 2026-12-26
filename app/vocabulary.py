"""Words hospitals use. Extend this file for a new layout or claim type, not the parser."""

import re
from difflib import get_close_matches

# Longest spelling first inside each label so "patient name" wins over "patient".
LABELS = {
    "patient_name": r"name of (?:the )?(?:patient|insured|member)|(?:patient|insured|member)(?:'s)? name|patient|insured|member|name",
    "age": r"aged?(?:\s*(?:/|&|and)\s*(?:sex|gender))?",
    "admission_date": r"(?:date|dt\.?) of (?:admission|admn?\b\.?)|admission date|date admitted|admission|admitted(?: on)?|d\.?o\.?a\b\.?",
    "discharge_date": r"(?:date|dt\.?) of (?:discharge|disch?\b\.?)|discharge date|date discharged|discharged(?: on)?|discharge|d\.?o\.?d\b\.?",
    "diagnosis": r"(?:(?:provisional|final|primary|principal|&|and)\s+)*diagnosis(?: (?:at|on) discharge)?|d/?x|imp(?:ression)?",
    "procedure": r"rx (?:done|given)|(?:procedure|surgery|operation)(?: done| performed)?(?:\s*/\s*(?:procedure|(?:line of )?treatment))?|treatment given",
    "history": r"history",
    "bill_number": r"(?:bill|invoice|memo)\s*(?:number|no\b\.?|ref\b\.?|serial(?: no\b\.?)?|#)|(?:bill|invoice)(?=\s*:?\s*[a-z]{2,}[-/][\w/-]*\d)",
    "dob": r"date of birth|d\.?o\.?b\b\.?",
    "policy": r"policy(?:\s*(?:number|no\b\.?))?",
    "plan": r"plan",
    "insured_sum": r"sum insured",
}
# Labels we do not extract, but which end the previous value in a two-column header.
OTHER_LABELS = r"(?:sample|bill|invoice|report|collect\w*)\s*(?:date|dt)|(?:reg|mr|ins)\w*\.?\s*(?:no|co)\b\.?|collected|date|sex|gender|room(?: (?:type|category|tariff))?|ward|uhid[^:]*|ipd? (?:no\.?|number)|hospital (?:no\.?|number)|icd(?:\W?1[01])?(?: code)?|department|consultant|doctor|mobile|address"
# These phrases are unmistakable, so an ID card may print them without a colon.
NO_COLON_NEEDED = r"name of (?:the )?(?:patient|insured|member)|(?:patient|insured|member) name|date of (?:admission|discharge|birth)|(?:policy|bill|invoice) (?:number|no\b\.?)|sum insured|dx(?!\.)|(?:final |provisional )?diagnosis(?: (?:at|on) discharge)?|(?:procedure|surgery|operation)\s*/\s*(?:line of )?treatment"

# A doctor's short form for the diagnosis. In a scan report it means something else.
SHORT_DIAGNOSIS = r"d/?x|imp(?:ression)?"

SUMMARY_TITLE = r"discharge (?:summary|card|certificate|record|note|sheet|slip|letter)|summary (?:at|of|on) (?:discharge|(?:the )?(?:hospital )?stay)"
# What else can stand under that title when no illness does.
NOT_AN_ILLNESS = r"\b(?:hospital|department|dept|division|unit|ward|clinic|centre|center|copy|original|duplicate|confidential|road|nagar|general (?:medicine|surgery))\b"

# An annexure repeats charges of the bill, and an estimate comes before it. Counting either
# would pay them twice.
NOT_CHARGED = r"break-?\s?up only|items are already included|\bestimated?\b|quotation|pro-?\s?forma"
# Money the patient paid in advance. It names the bill but charges nothing.
ADVANCE_RECEIPT = r"\breceipt\b.*\b(?:advance|deposit)\b"
# First match wins. A bill mentions discharge dates and a summary mentions prescriptions.
PAGE_KINDS = [
    ("other", r"break-?\s?up only|items are already included"),
    (
        "bill",
        r"final bill|hospital(?:i[sz]ation)? bill|in-?patient bill|bill of supply|statement of [a-z ]*charges|\bbill ref|\binvoice\b|\bbill (?:no|number)|grand total|(?:particulars|description).*(?:amount|\bqty\b|\brate\b)"
        # "IPD BILL", "Bill: SFG/2026-9917", and "BilNo. 1162" as OCR may read it.
        r"|\b(?:ipd?|credit|cash|patient|treatment|interim|day-?wise) bill\b|\bcash memo\b|\bmemo no\b|\bbil+\s?no\b|\bbill\s*: ?[a-z]{2,}[-/]",
    ),
    (
        "discharge",
        # The title may be white on a dark band that OCR could not read.
        rf"{SUMMARY_TITLE}|diagnosis\s*:|condition (?:at|on) discharge|hospital course|course in hospital",
    ),
    ("id", r"sum insured|member id|starr health insurance"),
    ("other", r"laboratory|\blab\b|diagnostics lab|reference range|haemoglobin"),
    ("prescription", r"prescription|\brx\b|m\.?b\.?b\.?s|\b(?:tab|cap|syp|inj)\b"),
]

TOTAL = r"(?:e\W*[o0]\W*e\W+)?(?:grand |net |gross |final )?total(?: (?:bill|payable|amount|charges|of|this))*|gross amount|net (?:amount|payable|(?:hospital )?bill)(?: payable)?|amount billed|(?:gross |net |final )?(?:bill|invoice) (?:amount|total)|amount payable"
# Money already paid or given up. It is not an expense, and an officer must see it.
REDUCTION = r"discount|concession|rebate|waive|write-?\s?off"
DEDUCTION = rf"advance|\bless\b|deposit|refund|\breturn(?:s|ed)?\b|{REDUCTION}"
# "Private room 3 days" prints the length of the stay but no daily rate.
STAY_DAYS = r"(?<![\d.])([1-9]\d?)\s*(?:days?|nights?)\b"
SUBTOTAL = (
    r"taxable|value of supply|carried (?:forward|over|to)|brought forward|sub\s?-?total|\bc/f\b"
    r"|\bb/f\b|total for (?:the )?day|\bday(?:'s)? total|department(?:al)? total"
)

ICU = r"\bi?ccu\b|\bicu\b|intensive|critical care"

# "Companion bed" is no room of the patient and "relative meals" are no diet therapy.
ATTENDANT = r"attend[ae]nt|attender|bystander|companion|caretaker|\b(?:relative|visitor|guest)s?\b"
# The items clause 5.1 lists, and how hospitals print them. An item the policy adds later is
# matched by its own words, and one it drops is no longer excluded.
EXCLUDED_ITEMS = {
    "admission kit": r"(?:admission|welcome|patient|guest) kit",
    "toiletries": r"toiletr|hygiene|\bsoap\b|shampoo|tooth ?(?:brush|paste)",
    "attendant charges": ATTENDANT,
    "diet charges for attendant": ATTENDANT,
    "documentation charges": r"documentation|\bmrd\b|medical records?\b|record room|\b(?:case|patient) (?:file|paper)|\bfile charge|xerox|photo ?cop|stationery",
    "gloves": r"gloves?\b",
    "telephone charges": r"telephone|\bphone\b|\b(?:std|isd)\b|\blocal calls?\b",
    "cosmetic charges": r"cosmetic(?! surg)",
}
THEATRE = r"surg|theatre|operat|\bo\.?t\b"
STAFF = r"surgeon|doctor|\bfees?\b|nurs|visit|consult|ana?esthe"
GOODS = r"\b(?:implants?|blood tests?|x-?rays?|investigations?|lab(?:oratory)?(?: tests?)?|diagnostics?)\b"
# Policy treatment of an expense. Order matters: "diet charges for attendant" is not food
# therapy and "operation room" is not a bed.
EXPENSES = [
    # Goods stay goods wherever they were used, as in "Pharmacy - OT issues".
    (
        "covered",
        rf"^(?!.*(?:non-?\s?medical|{ATTENDANT}|glove)).*(?:pharmac|medicines\b|\bdrugs?\b|consumable|disposable)",
    ),
    ("excluded", rf"{'|'.join(EXCLUDED_ITEMS.values())}|non-?\s?medical"),
    # An implant or a test stays itself where the line also says when or where it was used, as
    # in "Implant (OT)" and "Pre-surgery investigations". "OT charges for implant" is the work,
    # and a line that names both, as in "Implant and surgery", is not taken apart here.
    (
        "covered",
        rf"^(?!.*(?:{STAFF}|\band\b|&|\+|\bwith\b|\bincl))"
        rf"(?:(?:(?!{THEATRE}).)*{GOODS}(?![\s/]+(?:{THEATRE}|remov|fix|insert))"
        rf"|\W*(?:pre|post)?\W*(?:{THEATRE})\w*\W*(?:theatre)?\W*{GOODS}\W*$)",
    ),
    (
        "linked",
        r"nurs|\bsisters?\b(?!.in.law)|doctor|consult|physician|\bvisit|surgeon|surgery|\bresident\b|\brmo\b|medical officer|\bdmo\b|\brounds?\b|intensivist|ana?esthe|\bo\.?t\b|theatre"
        # "Pre-operative blood tests" says when, not what.
        r"|(?<!pre)(?<!pre.)(?<!post)(?<!post.)(?<!peri)(?<!peri.)(?<!intra)(?<!intra.)operat",
    ),
    (
        "covered",
        r"pharma|medicin|drug|implant|\blens\b|stent|\bmesh\b|prosthe|consum|disposabl|diagnos|patholog|sonograph|endoscop|angiogra|investig|\blab|radiolog|x-?ray|\bscan|\bmri\b|ultraso|blood|syringe|cannula|infusion|\biv\b|dressing|oxygen|\b(?:inj|tab|cap|syp|syrup)\b|\btests?\b|electrolyte|\b(?:ct|ecg)\b|\becho|\bculture|microbiolog|ha?ematolog|biochem|serolog|\b(?:usg|hrct|cect|ncct|abg|eeg|tmt)\b|doppler|mammogra|biops|inject|catheter|sutur|nebuli[sz]|\bplates?\b|\bscrews?\b|\burine\b"
        # Implants and surgical goods by their own names.
        r"|femoral|tibial|polyethylene|bone cement|\bnails?\b|\bwires?\b|\bclips?\b|\bstaple|\bgraft\b|\bvalve\b|pacemaker|\biol\b|intra-?ocular|viscoelastic|\bphaco|\bdrapes?\b|\bblade|irrigation|ha?emosta|\bsponge|\bgauze|bandage|\bplaster\b|\bsplint|\bguide ?wire"
        # Medicines and blood by group, tests by short name.
        r"|antibiotic|analgesic|steroid|heparin|insulin|vaccin|inotrop|saline|dextrose|\bringer|\b(?:rl|ns|dns)\b|\d ?m[lg]\b|\btablet|\bcapsule|\bdrops?\b|ointment|\bvials?\b|ampoule|\bfluids?\b|platelet|\bplasma\b|\b(?:prbc|ffp)\b|\b(?:cbc|lft|kft|rft|crp|esr|ns1|igm)\b|\bcxr\b|biometry|troponin|coagulation|cross-?match|work-?up",
    ),
    # A bill may name only the category, as in "Semi-private 4 x 5,000".
    (
        "room",
        # "GST on room rent" is a tax, and no clause here says who pays it.
        rf"^(?!(?:\W|\d)*(?:[csui]{{0,2}}gst|tax)\b).*(?:\broom|accommodation|\bbed\b|\bward\b|\bcabin|{ICU}|^\W*(?:(?:semi\W?)?private|deluxe|twin\W?sharing)\W*$)",
    ),
]

# "Acute kidney injury" is an illness, not an accident.
ACCIDENT = r"(?<!vascular )accident|traumatic|\btrauma\b|(?<!pathological )(?<!pathologic )fracture|(?<!kidney )(?<!liver )(?<!lung )\binjur|\bburns?\b|laceration|dislocation|\bfell\b|\bslipped (?:in|on|at|from|and|while)\b|\bgir ga?y|#\s?(?:nof|neck|shaft|femur|tibia|fibula|radius|ulna|humerus|clavicle|hip|rib|ankle|wrist|patella)\b|\bfall (?:from|at|on|down)|road traffic|\brta\b|\b(?:dog|snake) bite"
# A signature line repeats the hospital's name, as in "For Satguru Trauma Centre".
INSTITUTION = r"\b[a-z]+(?:\W+\w+)?\W+(?:centre|center|clinic|institute)\b|\b(?:trauma|accident|burns?|fracture|stone|cosmetic)\W+hospital\b"
# Care that clause 5.2 never covers.
EXCLUDED_CARE = r"(?<!non-)(?<!non )\bcosmetic\b|self[- ]?inflict|self[- ]?harm|suicid|outside india"
# Words that often mean clause 5.2 without saying so. They only send a claim to an officer,
# so they still help when the hosted model cannot be reached.
SUGGESTS_EXCLUDED = "|".join(
    [
        r"liposuction|tummy tuck|abdominoplasty|hair transplant|face ?lift|\brhinoplasty",
        r"breast augmentation|blepharoplasty|dermabrasion|tattoo|lip filler|fuller lips|\bbotox\b",
        r"\ba?esthetic (?:rhino|surg|proc|concern)|for appearance|younger look",
        r"(?<!food )(?<!blood )poison|pesticide|overdose|\bzeher\b|khudkushi|attempted hanging",
        r"intentional|deliberate|slashed own|\bcut (?:him|her)self|(?:wanted|wants|intent) to (?:die|end)",
        r"\b(?:dubai|abu dhabi|sharjah|singapore|bangkok|thailand|kathmandu|nepal)\b",
    ]
)
BOTH_EYES = r"\bbilateral\b|\bb/l\b|\bboth eyes?\b|\bou\b|(?=.*\b(?:right|re|rt)\b)(?=.*\b(?:left|le|lt)\b)"
CATARACT = r"cataract|\bmotiy?a ?bind|\bphaco(?!mor|ly|mat|ana)|\bpciol\b|\bsics\b"
# A new lens in the eye is nearly always for a cataract, even when no page says that word.
LENS_SURGERY = (
    r"\blens(?:es)? (?:\w+ ){0,2}(?:remov|extract|replac|exchang|implant|opaci|cloud)|lensectomy"
    r"|(?:remov\w*|extract\w*|replac\w*|implant\w*|opaci\w*|cloud\w*) (?:of )?(?:\w+ ){0,2}lens"
    r"|lenticular opaci|\biol\b|intra-?\s?ocular lens|\b[ei]cce\b"
)
LENS_BILLED = rf"{LENS_SURGERY}|\blens\b|intra-?\s?ocular"
ABOUT_EYES = r"\beyes?\b|ocular|vision|sight|ophthal|retina|cornea|glaucoma"
# The client's change request for 2027. A form may also print "Day care: No" or "N/A", and
# "Day Care Centre" is the name of a place.
DAY_CARE = (
    r"\bday\W{0,3}care\b(?!(?: procedure| case| patient)?\s*(?:[:?-]+\s*(?:no|nil)|\W*(?:n/a|na|not applicable))\b)"
    r"(?!(?: surgery| surgical)? (?:cent(?:re|er)|hospital|clinic|facility))"
)
# Also another visit, a stay that did not end as day care, and a list of services.
NOT_DAY_CARE = (
    r"\b(?:(?:not|never)(?: [a-z]+){0,4} |no |(?:shifted|converted) from "
    r"|(?:review|follow\W?up|next|previous)\b[^·]{0,30}\b|(?:icu|opd|ipd|emergency)\W{1,3})day\W{0,3}care\b"
)
DAY_CARE_TREATMENT = (
    rf"{CATARACT}|dialysis|\bchemo(?:\b|[- ]?therap)|lithotrip|\beswl\b|tonsil+ectom"
    r"|(?:endo|gastro|colono|broncho|cysto|hystero|arthro|uretero|sigmoido|duodeno)scop|\bercp\b"
)
DAY_CARE_ILLNESS = (
    r"(?:kidney|renal|ureter\w*) (?:stone|calcul)|tonsil|(?:renal|kidney) (?:failure|disease)"
    r"|\b(?:ckd|esrd)\b|cancer|carcinoma|malignan|lymphoma|leuka?emia"
)
SURGERY = r"surgeon|surgery|operat|\bo\.?t\b|theatre|procedure"
# Bill lines that only a day-care claim explains, beside the treatments above.
DAY_CARE_CHARGE = rf"{DAY_CARE}|{DAY_CARE_TREATMENT}|\bprocedure (?:charge|fee)"
# How a letterhead ends or begins.
HOSPITAL = r"\bhospitals?\b(?! road)|\bclinic\b|nursing home|\bcent(?:re|er)\b|\binstitute\b|medical college"
# Words that may stand between an organ and a stone, as in "renal lower calyceal calculus".
SIDE = r"(?:(?:left|right|lt|rt|both|bilateral|upper|lower|mid|distal|proximal|pelvic|calyceal|staghorn|junction|pole|the) ){0,3}"
# The treatments of clause 3.2, with the names and short forms hospitals use for them.
LISTED = {
    "cataract": CATARACT,
    # Lichtenstein's operation is for this hernia only. "Groin hernia" may be a femoral one.
    "inguinal hernia": r"inguinal herni|lichtenstein",
    "knee replacement": r"knee (?:joint )?(?:replacement|arthroplasty)|\btkr\b|\btka\b",
    "hysterectomy": r"hysterectomy|\bndvh\b|\btah\b|\btlh\b|\blavh\b"
    r"|removal of (?:the )?(?:uterus|womb)"
    r"|(?:bach+e?dani|garbhashay|बच्चेदानी|गर्भाशय) (?:\S+ )?(?:nikal|निकाल)",
    "kidney stones": r"(?:gurde|gurda|गुर्दे|गुर्दा) (?:ki|mein|me|की|में) (?:pathri|पथरी)"
    rf"|\b(?:kidney|renal|ureter\w*) {SIDE}(?:stone|calcul)"
    rf"|\b(?:stones?|calcul(?:us|i)) (?:(?:in|of|at) )?{SIDE}(?:kidney|ureter)"
    r"|nephrolith|urolith|\bpcnl\b|\brirs\b|\bursl\b",
}


def waiting(listed):
    """A pattern for the treatments a policy lists. A new one is matched by its own name."""
    known = [LISTED.get(n, rf"\b{re.escape(n.removesuffix('s'))}") for n in listed]
    return "|".join(known) or r"(?!)"  # an empty list matches nothing


SPECIFIC_WAIT = waiting(LISTED)
# "Dengue, old TKR" and "renal stone ruled out" name a treatment that was not given now.
def hedged(pattern):
    return (
        rf"\b(?:post|s/p|old|past|previous|prior|after|following|h/o|k/c/o|history of|known case of|no|not|advised)[ /-]+(?:\w+[ /-]+){{0,2}}?(?:{pattern})"
        rf"|(?:{pattern})[^.,;·]{{0,30}}\b(?:ruled out|planned|scheduled|advised|deferred|postponed|ago|in (?:19|20)\d\d)\b"
    )


HEDGED = hedged(SPECIFIC_WAIT)


def treats_listed(text, listed=tuple(LISTED)):
    """Whether a clause 3.2 treatment is named as being given now, and not only as history."""
    pattern = waiting(listed)
    now = re.sub(hedged(pattern), " ", text, flags=re.I)
    return bool(re.search(pattern, now, re.I))


def listed_treatments(text, terms):
    """Whether the text names a clause 3.2 treatment at all, past or present."""
    return bool(re.search(waiting(terms.get("listed", ())), text, re.I))


# Printed words that OCR may damage, such as "Accomimouation" or "Froceaure:".
EXPENSE_WORDS = "accommodation anaesthesia anaesthetist attendant consultant consumables diagnostics disposables documentation implants investigations medicines nursing operation pathology pharmacy physician resident surgeon telephone theatre toiletries ultrasonography".split()
LABEL_WORDS = [
    "admission",
    "admitted",
    "diagnosis",
    "discharge",
    "patient",
    "performed",
    "procedure",
]


# "Past history: cataract surgery in 2019" is not what this claim is for.
PAST = r"\bpast\b|\bhistory of|\bh/o\b|years? ago|previous|\bno\b|\bin (?:19|20)\d\d\b"


def repair(text, words):
    """Correct long words that are one or two letters away from a known one."""

    def closest(match):
        found = get_close_matches(match[0].casefold(), words, n=1, cutoff=0.77)
        return found[0] if found else match[0]

    return re.sub(r"[A-Za-z]{6,}", closest, text)


def expense(label):
    """Which policy treatment applies to a bill line, or unknown."""
    for text in (label, repair(label, EXPENSE_WORDS)):
        for kind, pattern in EXPENSES:
            if re.search(pattern, text, re.I):
                return kind
    return "unknown"


def payable_kind(label, items):
    """The treatment of a bill line under the items this policy really lists in clause 5.1.
    None means the clause could not be read, so the usual items stand in."""
    kind = expense(label)
    if items is None:
        return kind
    for item in set(items) - set(EXCLUDED_ITEMS):
        # "Physiotherapy charges" in the policy is "PHYSIOTHERAPY - 3 sittings" on a bill.
        words = re.sub(r"\b(?:charges?|fees?|for|and|of|the|items?)\b", " ", item).split()
        if all(re.search(rf"\b{w.removesuffix('s')}", label, re.I) for w in words):
            return "excluded"
    dropped = set(EXCLUDED_ITEMS) - set(items)
    if kind == "excluded" and dropped:
        kept = [EXCLUDED_ITEMS[item] for item in items if item in EXCLUDED_ITEMS]
        if not re.search("|".join([*kept, r"non-?\s?medical"]), label, re.I):
            return "unknown"  # no longer excluded, and no clause says it is covered
    return kind
