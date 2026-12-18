"""Claim arithmetic. No model is involved: rates come from the governing wording, inputs from the database."""
from datetime import date
from decimal import ROUND_HALF_UP, Decimal


def months_between(a, b):
    return (b.year - a.year) * 12 + b.month - a.month - (b.day < a.day)


def inr(n):
    s = str(abs(int(n)))
    head, tail = s[:-3], s[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return ("-" if n < 0 else "") + "₹" + ",".join(groups + [tail])


def metal_rate(table, months):
    for upto, pct in table:
        if upto is None or months <= upto:
            return pct


def compute(claim, policy, items, claims_on_policy, wording, addon):
    """Clause C8, in its own order. Returns the amount, the steps and the clauses that decided it."""
    w, a, f = wording, addon, wording["file"]
    addons = [x for x in (policy["addons"] or "").split(",") if x]
    clauses, steps = [], []
    comp = next(v for upto, v in w["deductible"] if upto is None or policy["engine_cc"] <= upto)
    vol = policy["voluntary_deductible"] or 0
    gross = sum(i["part_cost"] + i["labour_cost"] for i in items)
    if gross * 100 > w["ctl_pct"] * policy["idv"]:
        amount = max(0, policy["idv"] - comp - vol)
        steps.append(f"Repairs before depreciation are {inr(gross)}, above {w['ctl_pct']}% of the IDV of {inr(policy['idv'])}, so this is a constructive total loss (C7)")
        steps.append(f"IDV {inr(policy['idv'])} less compulsory deductible {inr(comp)} and voluntary deductible {inr(vol)}")
        return {"amount": amount, "total_loss": True, "steps": steps, "sources": [f"{f}, clause C7", f"{f}, Schedule B"], "rank": None}
    # The nth claim of the policy year, in order of intimation, rejected claims not counted (N3).
    peers = sorted((c for c in claims_on_policy if c["status"] != "rejected"), key=lambda c: (c["intimation_date"], c["claim_no"]))
    rank = next((n for n, c in enumerate(peers, 1) if c["claim_no"] == claim["claim_no"]), 1)
    nil_dep = "ZD" in addons and rank <= a["zd_claims"]
    age = months_between(date.fromisoformat(policy["registration_date"]), date.fromisoformat(claim["loss_date"]))
    parts = labour = consumables = Decimal(0)
    excluded = []
    for i in items:
        mat, cost = i["material"], Decimal(i["part_cost"])
        if claim["cause"] == "flood_engine" and i["category"] == "engine" and "EP" not in addons:
            excluded.append(i["part_name"])
            continue
        if mat == "consumable":
            if "CON" in addons:
                consumables += cost + i["labour_cost"]
            else:
                excluded.append(i["part_name"])
            continue
        rate = metal_rate(w["metal"], age) if mat == "metal" else w["rates"][mat]
        if nil_dep and mat not in ("tyre", "battery"):
            rate = 0
        parts += cost * (100 - rate) / 100
        labour += i["labour_cost"]
        steps.append(f"{i['part_name']}: {inr(i['part_cost'])} less {rate}% = {inr(cost * (100 - rate) / 100)}")
    if consumables:
        cap = w["consumables_cap"]
        paid = min(consumables, cap) if cap else consumables
        steps.append(f"Consumables add-on pays {inr(paid)}" + (f" (capped at {inr(cap)}, C4A)" if cap and paid < consumables else ""))
        consumables = paid
        clauses += [f"{a['file']}, clause K1", f"{f}, clause C4A"]
    if excluded:
        steps.append("Not payable: " + ", ".join(excluded))
        clauses += [f"{f}, clause C4"] if any(i["material"] == "consumable" and i["part_name"] in excluded for i in items) else []
        clauses += [f"{f}, clause E4"] if any(i["category"] == "engine" and i["part_name"] in excluded for i in items) else []
    if "ZD" in addons:
        clauses.append(f"{a['file']}, clause {'N1' if nil_dep else 'N3'}")
        steps.append(f"Nil Depreciation applies: this is claim {rank} of the policy year" if nil_dep else
                     f"Nil Depreciation does not apply: this is claim {rank} of the policy year and the add-on covers the first {a['zd_claims']} (N3)")
    total = parts + labour + consumables - comp - vol
    amount = max(0, int(total.quantize(Decimal(1), ROUND_HALF_UP)))
    steps.append(f"Parts {inr(parts)} + labour {inr(labour)}" + (f" + consumables {inr(consumables)}" if consumables else "") +
                 f" - compulsory deductible {inr(comp)} - voluntary deductible {inr(vol)} = {inr(amount)}")
    return {"amount": amount, "total_loss": False, "steps": steps, "rank": rank, "age_months": age,
            "sources": [f"{f}, clause C8", f"{f}, Schedule A", f"{f}, Schedule B"] + clauses}
