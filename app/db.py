"""Read-only access to the claims database. The user's role decides what exists before any query runs."""
import re, sqlite3

import sqlglot
from sqlglot import exp

from config import DB_PATH

TABLES = ("customers", "policies", "claims", "claim_items", "surveys", "payments", "garages", "staff", "grievances")


def rows(sql, *args):
    """Fixed, parameterised queries written in this repository."""
    c = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in c.execute(sql, args)]
    finally:
        c.close()


def one(sql, *args):
    r = rows(sql, *args)
    return r[0] if r else None


SCHEMA = """customers(customer_id, full_name, phone, email, city, preferred_language)
policies(policy_no, customer_id, start_date, end_date, wording_version 'v3'|'v4'|'v5', make, model, engine_cc, registration_no, registration_date, idv, voluntary_deductible, addons 'ZD','CON','EP' comma separated or '', ncb_pct, premium, channel)
claims(claim_no, policy_no, loss_date, intimation_date, cause 'collision'|'flood_body'|'flood_engine', loss_city, garage_id, mode 'cashless'|'reimbursement', status 'intimated'|'surveyed'|'assessed'|'approved'|'settled'|'rejected'|'referred', estimate_amount, payable_amount, approver_id, rejection_reason, fraud_flag 0|1, last_updated)
claim_items(item_id, claim_no, part_name, material, category, action, part_cost, labour_cost)
surveys(survey_id, claim_no, surveyor_id, survey_type 'physical'|'photo', survey_date, remarks)
payments(payment_id, claim_no, paid_on, amount, paid_to, reference)
garages(garage_id, name, city, city_tier, rating)
staff(staff_id, full_name, role 'claims_executive'|'claims_manager'|'head_of_claims'|'surveyor', city, email)
grievances(grievance_id, customer_id, claim_no, raised_on, channel, text, status 'open'|'resolved')"""


def _scope(c, user):
    """Temporary views take the tables' names, so a generated query can only ever see what this user may see."""
    mask = lambda col, n=4: f"CASE WHEN {col} IS NULL THEN NULL ELSE 'XXXXXX' || substr({col}, -{n}) END AS {col}"
    full = user["role"] == "claims_manager"
    cid = "'" + re.sub(r"[^\w-]", "", user["id"]) + "'"
    own = user["role"] not in ("claims_manager", "claims_executive")
    cols = {t: [r[1] for r in c.execute(f"PRAGMA main.table_info({t})")] for t in TABLES}
    where = {"customers": f"customer_id = {cid}", "policies": f"customer_id = {cid}", "grievances": f"customer_id = {cid}", "staff": "0", "garages": "1"}
    mine = f"claim_no IN (SELECT claim_no FROM main.claims JOIN main.policies USING (policy_no) WHERE customer_id = {cid})"
    for t in TABLES:
        sel = [mask(k) if k in ("phone", "email") and not full else k for k in cols[t] if not (k == "fraud_flag" and not full)]
        c.execute(f"CREATE TEMP VIEW {t} AS SELECT {', '.join(sel)} FROM main.{t}" + (f" WHERE {where.get(t, mine)}" if own else ""))


def run_generated(sql, user, limit=50):
    """Validate, then run a model's SQL: one SELECT, known tables only, on views scoped to the user, with a step limit."""
    tree = sqlglot.parse(sql, read="sqlite")
    if len(tree) != 1 or not isinstance(tree[0], (exp.Select, exp.Union)):
        raise ValueError("only one SELECT is allowed")
    t = tree[0]
    if any(t.find(k) for k in (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Command, exp.Pragma)):
        raise ValueError("read only")
    ctes = {x.alias for x in t.find_all(exp.CTE)}
    for tb in t.find_all(exp.Table):
        if tb.db or (tb.name not in TABLES and tb.name not in ctes):
            raise ValueError(f"table {tb.name} is not allowed")
    c = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        _scope(c, user)
        steps = [0]
        def tick():
            steps[0] += 1
            return steps[0] > 2000
        c.set_progress_handler(tick, 10000)
        cur = c.execute(t.sql(dialect="sqlite"))
        return [d[0] for d in cur.description], cur.fetchmany(limit), sorted({x.name for x in t.find_all(exp.Table)} - ctes)
    finally:
        c.close()
