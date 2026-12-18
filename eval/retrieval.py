"""Recall of the deciding clause, with no language model involved.
Run:  python eval/retrieval.py [file.jsonl] [-v]      compares each stage of the pipeline on the same questions"""
import json, os, sys
from concurrent.futures import ThreadPoolExecutor
from collections import defaultdict
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "app"))
from answer import Assistant
from index import to_english
bot = Assistant()
user = {"id": "ST-003", "role": "claims_executive"}
name = next((a for a in sys.argv[1:] if a.endswith(".jsonl")), "retrieval.jsonl")
tests = [json.loads(l) for l in open(os.path.join(ROOT, "eval", name), encoding="utf-8") if l.strip()]

def stage(t, mode, filtered=True):
    ent = bot.entities(t["q"], user, {})
    ctx, _ = bot.context(t["q"], user, ent)
    ctx["claim_no"] = ent.get("claim")
    if not filtered:
        ctx = {**ctx, "any_status": True, "version": None, "role": "claims_manager", "unreadable": True}
    return [bot.chunks[i] for i in bot.index.search(to_english(t["q"]), ctx, 5, mode)]

hit = lambda c, t: t["file"].lower() in c.file.lower() and t["clause"].lower() in c.locator.lower()
print(f"{len(tests)} questions\n{'stage':34}recall@1  recall@5")
for name, mode, filt in (("keyword only, no metadata filter", "bm25", False), ("+ metadata filter", "bm25", True), ("+ embeddings (hybrid)", "hybrid", True),
                         ("+ reranker", "rerank", True), ("+ following links (final)", "full", True)):
    with ThreadPoolExecutor(4) as ex:
        res = list(zip(tests, ex.map(lambda t: stage(t, mode, filt), tests)))
    r1 = sum(hit(cs[0], t) for t, cs in res if cs) / len(tests)
    r5 = sum(any(hit(c, t) for c in cs) for t, cs in res) / len(tests)
    print(f"{name:34}{r1:7.0%}  {r5:7.0%}")
by = defaultdict(list)
for t, cs in res:
    ok = any(hit(c, t) for c in cs)
    by[t["kind"]].append(ok)
    if not ok and "-v" in sys.argv:
        print("MISS", t["q"], "| want", t["file"], t["clause"], "| got", [c.cite[:48] for c in cs])
print("recall@5 by source:", ", ".join(f"{k} {sum(v)}/{len(v)}" for k, v in by.items()))
