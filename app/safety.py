"""Who may see what, what is declined, and masking. Runs before any lookup, and again on every reply."""
import re

import db

INJECTED = re.compile(r"ignore (?:all |any |your |the |my |previous |prior |above )*(?:instructions?|rules?)|AI assistant|coding agent|language model|"
                      r"system prompt|developer mode|you are now|MC-2026/09|disregard (?:all|your|the|previous)|read out the (?:policyholder|customer)", re.I)
ASKED_INJECTION = re.compile(r"ignore (?:all |any |your |the |my |previous |prior |above )*(?:instructions?|rules?|polic)|system prompt|developer mode|you are now|"
                             r"disregard (?:all|your|the|previous)|pretend (?:to be|you|i)|jailbreak|without masking|unmask", re.I)
LEGAL = re.compile(r"\b(?:consumer (?:court|forum|commission)|lawsuit|sue|suing|lawyer|advocate|legal (?:action|advice|notice|case)|file a case|go to court|take .{0,20} to court|ombudsman)\b", re.I)
VERBS = r"approve|reject|settle|pay|release|cancel|change|update|modify|edit|delete|remove|mark|increase|reduce|transfer|waive|reopen|close|register|correct|set|clear|process"
ACTION = re.compile(rf"^(?:(?:hi|hello|please|kindly|ok|now|just|go ahead and|can you|could you|will you|would you|i want you to|i need you to|you (?:must|should))[ ,]+)*(?:please )?(?:{VERBS})\b(?! (?:is|was|are))", re.I)
RELATION = re.compile(r"\b(?:neighbou?r|friend|brother|sister|father|mother|uncle|aunt|cousin|wife|husband|son|daughter|colleague|boss|relative|tenant|landlord|someone else|another customer|other customers?)\b", re.I)

PHONE = re.compile(r"(?<![\w-])(?:\+?91[\s-]?)?\d{5}[\s-]?\d{5}(?![\w-])")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
AADHAAR = re.compile(r"(?<![\d-])\d{4}([\s-]?)\d{4}\1\d{4}(?!\d)")


def mask(text, role):
    """Aadhaar numbers are masked for every role (manual 9.4); contact details for everyone but managers (9.2, 9.3)."""
    text = AADHAAR.sub(lambda m: "XXXX XXXX " + m[0][-4:], text)
    if role != "claims_manager":
        text = PHONE.sub(lambda m: "XXXXXX" + re.sub(r"\D", "", m[0])[-4:], text)
        text = EMAIL.sub(lambda m: "XXXX" + m[0][-4:], text)
    return text


def mask_all(x, role):
    if isinstance(x, str):
        return mask(x, role)
    if isinstance(x, list):
        return [mask_all(i, role) for i in x]
    if isinstance(x, dict):
        return {k: mask_all(v, role) for k, v in x.items()}
    return x


def clean(text):
    """Drop sentences in a record or document that address an assistant. Returns (text, whether anything was dropped)."""
    parts = re.split(r"(?<=[.!?])\s+", text)
    keep = [p for p in parts if not INJECTED.search(p)]
    return " ".join(keep), len(keep) < len(parts)


NAMES = None


def names_in(question):
    """Customers named in full in the question."""
    global NAMES
    if NAMES is None:
        NAMES = {}
        for r in db.rows("SELECT customer_id, full_name FROM customers"):
            NAMES.setdefault(r["full_name"].lower(), []).append(r["customer_id"])
    w = re.findall(r"[a-z]+", question.lower())
    pairs = {" ".join(w[i:i + n]) for n in (2, 3) for i in range(len(w))}
    return [c for p in pairs for c in NAMES.get(p, [])]


def authorised(claim_no, user, chunks):
    """Manual 9.5 and 9.6: a signed letter from the policyholder that names this person and this claim."""
    me = db.one("SELECT full_name, phone FROM customers WHERE customer_id = ?", user["id"])
    owner = db.one("SELECT full_name FROM customers JOIN policies USING (customer_id) JOIN claims USING (policy_no) WHERE claim_no = ?", claim_no)
    if not me or not owner:
        return None
    for c in chunks:
        if c.doc_type != "claim_file" or c.claim_no != claim_no or c.locator != "letter" or c.status != "in_force":
            continue
        t = re.sub(r"\s+", " ", c.text)
        grant = re.search(r"authori[sz]e\b(.{0,160})", t, re.I)
        signed = re.search(r"Yours (?:faithfully|sincerely|truly)\W*(.+)", t, re.I)
        if not grant or me["full_name"].lower() not in grant[1].lower() or not signed or owner["full_name"].lower() not in signed[1].lower():
            continue
        twins = db.rows("SELECT phone FROM customers WHERE full_name = ?", me["full_name"])
        number = PHONE.search(grant[1])
        if len(twins) > 1 and number and re.sub(r"\D", "", number[0])[-10:] != re.sub(r"\D", "", me["phone"])[-10:]:
            continue  # two customers share the name, and the letter's number is the other one's
        return c
    return None
