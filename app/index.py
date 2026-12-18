"""Hybrid retrieval: metadata filter, then BM25 and dense search merged by reciprocal rank fusion, then a
cross-encoder reranker, then the links that lead from a clause to the rule in force (endorsements, circulars, definitions)."""
import os, re

import numpy as np
import onnxruntime as ort
from rank_bm25 import BM25Okapi
from tokenizers import Tokenizer

from config import APP, TODAY
from ingest import all_dates

STOP = set("a an the of to in on is are was were be by for and or what which how does do did can could will would should my me i it its "
           "lanesure this that with under at as from has have had any there if".split())
CANON = {"depreciated": "depreciation", "zero": "nil", "dep": "depreciation", "zd": "nil", "rc": "registration", "report": "intimate",
         "reported": "intimate", "reporting": "intimate", "intimated": "intimate", "intimation": "intimate", "intimating": "intimate", "tow": "towing", "towed": "towing",
         "hauled": "towing", "flatbed": "towing", "ncb": "bonus", "photos": "photograph", "photo": "photograph", "fiberglass": "fibreglass",
         "tyre": "tire", "complaint": "grievance", "complain": "grievance"}
HINGLISH = {"kitna": "how much", "kitne": "how many", "katega": "deducted", "katenge": "deducted", "gaadi": "car", "gadi": "car", "milega": "paid",
            "mera": "my", "meri": "my", "mere": "my", "mein": "in", "pe": "on", "par": "on", "kya": "what", "agar": "if", "din": "days",
            "paisa": "amount", "paise": "amount", "kab": "when", "kaise": "how", "toofan": "storm", "paani": "water", "pani": "water",
            "nahi": "not", "hai": "is", "ka": "of", "ki": "of", "ke": "of", "tak": "until", "dena": "give", "chahiye": "needed"}


# The documents speak insurance; people do not. Each clause is indexed with the everyday words for its terms.
GLOSS = [(r"intimat", "report, tell, inform or notify LaneSure after an accident or crash"), (r"deductible", "excess, the fixed amount the customer bears"),
         (r"No Claim Bonus|NCB", "no claim discount"), (r"Registration Certificate", "RC book, registration papers"), (r"onstructive total loss", "write-off"),
         (r"IDV", "insured value of the car"), (r"[Tt]owing", "recovery truck, flatbed, breakdown"), (r"Night-time loss|night-time loss", "accident late at night or at 2 am"),
         (r"intimated on time", "days allowed to report"), (r"[Cc]onsumables", "engine oil, coolant, nuts, bolts, clips")]
MINOR = ("faq", "brochure", "bulletin", "transcript", "notice", "it_export", "garages")


TERMS = [(r"\bRC(?: book| card)?\b", "Registration Certificate"), (r"\b(?:nil|zero) ?dep\b", "Nil Depreciation"), (r"\bNCB\b", "No Claim Bonus"),
         (r"\b(?:write[- ]off|totalled)\b", "constructive total loss"), (r"\bexcess\b", "deductible"), (r"\bDL\b", "driving licence")]


def plain_to_terms(q):
    for p, t in TERMS:
        q = re.sub(p, t, q, flags=re.I)
    return q


def gloss(text):
    return text + "".join(f" ({g})" for p, g in GLOSS if re.search(p, text))


def words(text):
    out = []
    for w in re.findall(r"[a-z]+-?\d+[a-z]?|\d+(?:\.\d+)+|[a-z]+|\d+", text.lower().replace(",", "")):
        if w in STOP:
            continue
        w = CANON.get(w, w)
        out.append(re.sub(r"(?<=[a-z]{3})(ies|es|s|ing|ed)$", "", w) if w.isalpha() else w)
    return out


def to_english(q):
    toks = re.findall(r"\w+|\W+", q)
    hits = sum(t.lower() in HINGLISH for t in toks)
    return "".join(HINGLISH.get(t.lower(), t) for t in toks) if hits >= 2 else q


def focus(q):
    """Drop what the metadata filter has already used: record numbers and the policy's start date. Left in, they pull up
    documents about versions and dates instead of the rule that was asked for."""
    d = r"(?:\d{1,2}(?:st|nd|rd|th)? [A-Z][a-z]+ \d{4}|today|[A-Z][a-z]+ \d{4})"
    out = re.sub(r"\b(?:CL|LS-PC)-26-\d+\b", "", q)
    out = re.sub(rf"(?:\b(?:on|for|under|with)\s+)?(?:\b(?:a|an|any|my|the|whose|private car|new|car)\s+)*\b(?:policy|policies)\s+(?:that\s+)?(?:will\s+)?(?:start|beg[ia]n|commenc)\w*\s+(?:on |from )?(?:or after )?{d}[,.]?", " ", out, flags=re.I)
    out = re.sub(r"\b(?:I am|I'm) the (?:policy ?holder|holder|owner) (?:of|on)\W*", " ", out, flags=re.I)
    out = re.sub(r"\s+", " ", out).strip(" ,.")
    return out if len(words(out)) >= 2 else q


class Model:
    def __init__(self, folder, max_len):
        self.tok = Tokenizer.from_file(os.path.join(APP, "models", folder, "tokenizer.json"))
        self.tok.enable_truncation(max_len)
        self.tok.enable_padding()
        o = ort.SessionOptions()
        o.intra_op_num_threads = min(4, os.cpu_count() or 1)
        self.s = ort.InferenceSession(os.path.join(APP, "models", folder, "model.onnx"), o, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.s.get_inputs()}

    def run(self, batch):
        e = self.tok.encode_batch(batch)
        feed = {"input_ids": [x.ids for x in e], "attention_mask": [x.attention_mask for x in e], "token_type_ids": [x.type_ids for x in e]}
        return self.s.run(None, {k: np.array(v, dtype=np.int64) for k, v in feed.items() if k in self.inputs})[0]


class Index:
    def __init__(self, chunks):
        self.chunks = chunks
        self.texts = [gloss(f"{c.text} {c.context}".strip()) if c.doc_type not in MINOR else c.text for c in chunks]
        # The surveyor guideline's own table says what each part is made of, and the rates are set by material.
        self.parts = {}
        for c in chunks:
            if c.doc_type == "manual" and "parts reference" in c.text:
                for part, mat in re.findall(r"([A-Z][a-z][\w ,-]*?) (Plastic|Metal|Fibreglass|Glass|Tyre|Battery|Rubber|Consumable)\b", c.text.split("Material group (Surveyor Guidelines)")[-1]):
                    self.parts[part.strip().lower()] = mat.lower()
        self.bm25 = BM25Okapi([words(t + " " + c.file.replace("_", " ")) for c, t in zip(chunks, self.texts)])
        try:
            self.embed, self.rerank = Model("embed", 256), Model("rerank", 320)
            order = sorted(range(len(chunks)), key=lambda i: len(chunks[i].text))
            vec = [None] * len(chunks)
            for n in range(0, len(order), 32):
                ids = order[n:n + 32]
                for i, v in zip(ids, self._vec([self.texts[i] for i in ids])):
                    vec[i] = v
            self.vec = np.array(vec)
        except Exception as e:  # keyword search alone still works without the model files
            print("index: dense search off:", type(e).__name__, e, flush=True)
            self.embed = self.rerank = None
        self._link()

    def _vec(self, texts):
        v = self.embed.run(texts)[:, 0]
        return v / np.linalg.norm(v, axis=1, keepdims=True)

    def _link(self):
        """refs: what a clause points to. amended_by: what changes it, found by reading the links backwards."""
        at = {}
        for c in self.chunks:
            loc = c.locator.split()[-1] if c.locator else ""
            if c.doc_type == "manual":
                at.setdefault(("manual", loc), []).append(c.id)
                if c.locator.startswith("Annexure"):
                    at.setdefault(("manual", c.locator[:10]), []).append(c.id)
            elif c.doc_type == "sop" and c.status == "in_force":
                at.setdefault(("sop", loc), []).append(c.id)
            elif c.doc_type == "circular":
                at.setdefault(("circular", re.search(r"LS/CL/\d{4}/\d+", c.text)[0]), []).append(c.id)
            elif c.doc_type in ("wording", "addon"):
                at.setdefault((c.version or "addon", loc if loc != "A" or "Schedule" not in c.locator else "Schedule A"), []).append(c.id)
        self.refs, self.amended = {c.id: [] for c in self.chunks}, {c.id: [] for c in self.chunks}
        self.over = {c.id: [] for c in self.chunks}
        metro = [c.id for c in self.chunks if c.doc_type == "manual" and "Metro City: " in c.text and "1." in c.locator]
        for c in self.chunks:
            t = c.text
            out = []
            for n in re.findall(r"SOP\s+section (\d+)", t):
                out += at.get(("sop", n), [])
                if c.doc_type == "circular" and re.search(r"replaces the limit|approves a payable", t) and c.status == "in_force":
                    for s in at.get(("sop", n), []):
                        self.amended[s].append(c.id)
            if c.doc_type in ("manual", "circular"):
                for n in re.findall(r"(?<!SOP )(?:[Ss]ections?|under|definition|See|Manual|\() ?(\d{1,2}\.\d{1,2})", t):
                    out += at.get(("manual", n), [])
            for n in re.findall(r"LS/CL/\d{4}/\d+", t.split(". ", 1)[-1]):
                out += at.get(("circular", n), [])
            if c.doc_type in ("wording", "addon"):
                for n in re.findall(r"clause ([A-Z]\d+[A-Z]?)\b", t.split(": ", 1)[-1]) + re.findall(r"Schedule [A-Z]\b", t.split(": ", 1)[-1]):
                    out += at.get((c.version or "addon", n), [])
            if c.doc_type in ("addon", "manual", "guideline", "sop"):  # a rule that hands over to the contract: link every version, the filter picks one
                for n in re.findall(r"clause ([A-Z]\d[A-Z]?)(?: limit)? of the (?:policy |governing )?wording", t) + (["Schedule A"] if "Schedule A" in t else []):
                    self.over[c.id] += [j for v in ("v3", "v4", "v5", "v6", "v7") for j in at.get((v, n), [])]
            if c.locator.startswith(("Annexure B", "Annexure D")):  # an example or an FAQ in the manual is not the rule: go to the rule
                self.over[c.id] += out
            if c.doc_type == "manual" and "Metro City" in t and metro:
                out += metro
            for target in c.refs if "endorsement E-" in c.locator else []:
                for s in at.get(("manual", target), []):
                    self.amended[s].append(c.id)
            self.refs[c.id] = [i for i in dict.fromkeys(out) if i != c.id]

    def allowed(self, c, ctx):
        """Metadata first: who may read it, whose rule it is, and whether it is in force on the date that matters."""
        role, on = ctx.get("role"), ctx.get("on") or TODAY
        if c.access == "manager" and role != "claims_manager":
            return False
        if c.access == "staff" and role == "customer" and c.doc_type not in ("circular",):
            return False
        if c.access == "claim" and c.claim_no != ctx.get("claim_no"):
            return False
        if c.doc_type == "unreadable":
            return bool(ctx.get("unreadable"))
        if c.doc_type == "circular" and not ctx.get("any_status"):
            # In force on the date asked about. A relief circular reaches back to the losses it names, whenever it was issued.
            ds = all_dates(f"{c.text.split('. ', 1)[-1]} {c.context}") if " between " in f"{c.text} {c.context}" else []
            return ds[0] <= on <= ds[1] or on == TODAY and c.status == "in_force" if len(ds) > 1 else c.start <= on and (c.status == "in_force" or bool(c.end and on < c.end))
        if c.status != "in_force" and not ctx.get("any_status"):
            return False
        if c.doc_type == "regional_memo" and ctx.get("region") != c.region:
            return False
        if c.doc_type == "wording" and c.status == "in_force":
            return not ctx.get("version") or c.version == ctx["version"]
        if c.doc_type == "rate_addendum":
            return bool(ctx.get("policy_start") and c.start and ctx["policy_start"] >= c.start)
        return not (c.start and c.start > on and c.doc_type in ("manual", "circular", "bulletin")) or bool(ctx.get("any_status"))

    def expand(self, query):
        low = query.lower()
        mats = {m for p, m in self.parts.items() if any(w in low for w in {p, p.split()[-1]} if len(w) > 4)}
        return query + (" (" + ", ".join(sorted(mats)) + " parts)" if mats and re.search(r"deprec|cut|deduct|rate|reduc", low) else "")

    def search(self, query, ctx, k=5, mode="full"):
        if mode not in ("bm25", "hybrid"):
            query = self.expand(plain_to_terms(focus(query)))
        ids = [c.id for c in self.chunks if self.allowed(c, ctx)]
        if not ids:
            return []
        b = self.bm25.get_scores(words(query))
        kw = sorted(ids, key=lambda i: -b[i])[:30]
        if mode == "bm25" or not self.embed:
            return kw[:k]
        d = self.vec @ self._vec(["Represent this sentence for searching relevant passages: " + query])[0]
        dn = sorted(ids, key=lambda i: -d[i])[:30]
        rrf = {}
        for lst in (kw, dn):
            for r, i in enumerate(lst):
                rrf[i] = rrf.get(i, 0) + 1 / (60 + r)
        top = sorted(rrf, key=lambda i: -rrf[i])
        if mode == "hybrid":
            return top[:k]
        top = top[:24]
        s = self.rerank.run([(query, self.texts[i]) for i in top])[:, 0]
        # A summary page may repeat a rule, but the contract and the manual decide it.
        weight = {"faq": -2.5, "brochure": -3, "bulletin": -3, "other_insurer": -3, "notice": -2, "it_export": -4, "transcript": -2, "garages": -2, "wording": 0.8, "addon": 0.8, "rates": -0.5}
        rr = {i: float(x) + weight.get(self.chunks[i].doc_type, 0) - 2 * (self.chunks[i].locator == "introduction") for i, x in zip(top, s)}
        for i in top:
            if ctx.get("claim_no") and self.chunks[i].claim_no == ctx["claim_no"]:
                rr[i] += 4
        # Fuse the two opinions: the cross-encoder is strong on wording, the first stage on identifiers.
        a, z = sorted(top, key=lambda i: -rr[i]), top
        fused = {i: 1 / (10 + a.index(i)) + 0.5 / (10 + z.index(i)) for i in top}
        ranked = sorted(top, key=lambda i: -fused[i])
        out = ranked[:k] if mode == "rerank" else self.follow(ranked, ctx, k)
        # Each retriever's own first choice keeps a place, so one weak reranker score can't bury it.
        keep = [i for i in dict.fromkeys((kw[0], dn[0])) if i not in out and self.chunks[i].doc_type not in MINOR]
        return out[:k - len(keep)] + keep

    def follow(self, ranked, ctx, k):
        """Put the amendment in force right after the clause it amends, then what the best clauses refer to."""
        out, minor = [], 0
        for n, i in enumerate(ranked):
            c = self.chunks[i]
            if c.doc_type in MINOR:
                minor += 1
                if minor > 1:
                    continue
            near = [a for a in self.amended[i] if self.allowed(self.chunks[a], ctx)]
            near += [a for a in self.over[i] if self.allowed(self.chunks[a], ctx)][:2] if n < 3 else []
            for j in [i] + near:
                if j not in out:
                    out.append(j)
            if len(out) >= k:
                break
        return out[:k]

    def linked(self, ids, ctx, limit=3):
        out = []
        for i in ids[:3]:
            out += [j for j in self.refs[i] if j not in ids and j not in out and self.allowed(self.chunks[j], ctx)]
        return out[:limit]
