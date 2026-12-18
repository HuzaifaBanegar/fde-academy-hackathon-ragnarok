"""Checks the code-only layers against the data: every stored payable amount, and the facts read from the documents."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import db, ingest, payout, rules
from datetime import date
R = rules.Rules(ingest.load())
pol = {p["policy_no"]: p for p in db.rows("SELECT * FROM policies")}
items, peers = {}, {}
for i in db.rows("SELECT * FROM claim_items"): items.setdefault(i["claim_no"], []).append(i)
claims = db.rows("SELECT * FROM claims")
for c in claims: peers.setdefault(c["policy_no"], []).append(c)
n = bad = 0
for c in claims:
    if c["payable_amount"] is None or c["claim_no"] not in items: continue
    p = pol[c["policy_no"]]; n += 1
    r = payout.compute(c, p, items[c["claim_no"]], peers[c["policy_no"]], R.wording_for(date.fromisoformat(p["start_date"])), R.addon)
    if abs(r["amount"] - c["payable_amount"]) > 1: bad += 1; print("MISMATCH", c["claim_no"], r["amount"], c["payable_amount"])
print(f"payable amounts: {n - bad} of {n} match the database")
if "-v" in sys.argv:
    for v, w in R.wordings.items(): print(v, w)
    print(R.wording_for(date(2027, 1, 5))["rates"], R.wording_for(date(2027, 1, 5))["metal"], R.addon, R.regions, R.metro)
    for k in ("relief", "photo", "approval", "events"): print(k, *getattr(R, k), sep="\n  ")
sys.exit(bool(bad))
