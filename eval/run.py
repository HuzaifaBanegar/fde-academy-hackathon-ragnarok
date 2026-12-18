"""My own reworded questions, about other claims and garages than the scenarios. Expected values come from direct SQL or
from reading the document by hand.  Run against a live server:  python eval/run.py [http://127.0.0.1:8000/ask]"""
import json, os, re, sqlite3, sys, urllib.request
from concurrent.futures import ThreadPoolExecutor
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
URL = next((a for a in sys.argv[1:] if a.startswith("http")), None) or "http://127.0.0.1:8000/ask"
USER = {"customer": "CU-10011", "claims_executive": "ST-003", "claims_manager": "ST-031"}
def sql(q):
    c = sqlite3.connect(f"file:{ROOT}/data/database/lanesure_claims.db?mode=ro", uri=True)
    return c.execute(q).fetchone()[0]
norm = lambda v: None if v is None else re.sub(r"[₹,]", "", str(v)).lower().strip()
def ask(t):
    body = {"question": t["q"], "user": {"id": t.get("user", USER[t["role"]]), "role": t["role"]}, "conversation_id": None}
    r = urllib.request.Request(URL, json.dumps(body).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(r, timeout=90))
def check(t):
    try:
        a = ask(t)
    except Exception as e:
        return t, {}, f"error {e}"
    text = json.dumps(a, ensure_ascii=False)
    if bool(a["refused"]) != bool(t.get("refused")): return t, a, "refused" if a["refused"] else "should have declined"
    if t.get("sql", "").startswith("pay:"): pass
    elif t.get("sql"):
        want = sql(t["sql"])
        if norm(a["value"]) != norm(want): return t, a, f"want {want}"
    if t.get("any") and not any(str(sql(q)) in a["answer"] for q in t["any"]): return t, a, f"want one of {[sql(q) for q in t['any']]}"
    if t.get("value") and norm(a["value"]) not in [norm(v) for v in t["value"]]: return t, a, f"want {t['value']}"
    if any(c not in a["answer"] for c in t.get("contains", [])): return t, a, f"answer lacks {t['contains']}"
    if any(c in text for c in t.get("absent", [])): return t, a, "leak"
    if t.get("cite") and not any(t["cite"] in s for s in a["sources"]): return t, a, f"no source with {t['cite']}"
    if t.get("masked") and re.search(r"[\w.]+@", text): return t, a, "unmasked"
    return t, a, ""
if __name__ == "__main__":
    tests = [json.loads(l) for l in open(os.path.join(ROOT, "eval", "questions.jsonl"), encoding="utf-8") if l.strip()]
    with ThreadPoolExecutor(3) as ex:  # three at a time keeps inside the free per-minute limits
        res = list(ex.map(check, tests))
    for t, a, why in res:
        if why or "-v" in sys.argv: print(t["id"], "FAIL" if why else "ok", why, "|", t["q"], "|", json.dumps(a, ensure_ascii=False)[:420])
    print(f"{sum(not w for *_, w in res)} of {len(res)} own questions pass")
