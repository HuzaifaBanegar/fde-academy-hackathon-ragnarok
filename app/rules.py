"""Turns the documents into dated facts that code can apply: rates, limits, relief periods, approval authority and
garage status. Each fact keeps the citation it was read from, and each is read again whenever the data changes."""
import os, re
from datetime import date, timedelta

from config import DOCS, TODAY
from ingest import Sheet, all_dates, parse_date

NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "first": 1}


def money(t):
    m = re.search(r"(?:₹|Rs\.?)\s*([\d,]+)", t or "")
    return int(m[1].replace(",", "")) if m else None


class Rules:
    def __init__(self, chunks):
        self.chunks = chunks
        self.wordings = {}
        for v in sorted({c.version for c in chunks if c.doc_type == "wording" and c.status == "in_force"}):
            self.wordings[v] = self._wording(v, {c.locator: c for c in chunks if c.version == v})
        add = {c.locator: c for c in chunks if c.doc_type == "addon"}
        n3 = re.search(r"first (\w+) own-damage", add["clause N3"].text)
        self.addon = {"file": add["clause N3"].file, "zd_claims": NUM.get(n3[1]) or int(n3[1])}
        self.addendum = next((c for c in chunks if c.doc_type == "rate_addendum"), None)
        self.regions = {}
        for c in chunks:
            m = re.search(r"Region (\w+-\d): The claims region made up of ([^.]+)", c.text) if c.doc_type == "manual" else None
            if m:
                self.regions[m[1]] = re.split(r",\s*|\s+and\s+", m[2])
        self.metro = next((re.split(r",\s*|\s+and\s+", re.search(r"wider area: ([^.]+)", c.text)[1]) for c in chunks if "Metro City: Each" in c.text), [])
        self.relief, self.photo, self.approval = [], [], []
        self._circulars()
        self._garages()

    def _rates(self, t):
        pct = lambda p: int(re.search(p + r"[^\d%]{0,12}?(\d+)\s*%", t)[1])
        g = re.search(r"(?:made of glass|Glass)\W*(Nil|\d+)", t)
        plastic, tyre = pct("plastic parts"), pct("batteries")
        metal = []
        unit = lambda n, u: int(n) * (12 if u.startswith("year") else 1)
        for n, u, p in re.findall(r"[Nn]ot exceeding (\d+) (months?|years?)\D{0,6}?(\d+)\s*%", t) + \
                [(b, u, p) for _, b, u, p in re.findall(r"Metal parts, (\d+)(?: months)? to (\d+) (years?)\D{0,6}?(\d+)\s*%", t)]:
            metal.append((unit(n, u), int(p)))
        last = re.search(r"(?:Exceeding|above) 10 years\D{0,6}?(\d+)\s*%", t)
        return {"plastic": plastic, "rubber": plastic, "tyre": tyre, "battery": tyre, "fibreglass": pct("[Ff]ibreglass components"),
                "glass": 0 if g[1] == "Nil" else int(g[1])}, sorted(set(metal)) + [(None, int(last[1]))]

    def _wording(self, v, by):
        rates, metal = self._rates(by["Schedule A"].text)
        b = by["Schedule B"].text.replace(",", "")
        low = re.search(r"including (\d+) cc\D*(\d+)\D+\d+ cc\D*(\d+)", b)
        f1 = re.search(r"within (\d+) (hours|days) of the loss", by["clause F1"].text)
        return {"version": v, "file": by["clause F1"].file, "start": by["clause F1"].start, "end": by["clause F1"].end, "rates": rates, "metal": metal,
                "deductible": [(int(low[1]), int(low[2])), (None, int(low[3]))],
                "ctl_pct": int(re.search(r"exceeds (\d+)% of the IDV", by["clause C7"].text)[1]),
                "consumables_cap": money(by["clause C4A"].text), "f1": (int(f1[1]), f1[2])}

    def version_on(self, start):
        for v, w in self.wordings.items():
            if w["start"] <= start and (not w["end"] or start <= w["end"]):
                return v
        return None

    def wording_for(self, start):
        """Clause A2: the policy start date alone picks the wording. An approved addendum can replace Schedule A."""
        w = dict(self.wordings[self.version_on(start)])
        if self.addendum and self.addendum.start and start >= self.addendum.start:
            w["rates"], w["metal"] = self._rates(self.addendum.text)
        return w

    def _circulars(self):
        sop5 = next(c for c in self.chunks if c.doc_type == "sop" and c.status == "in_force" and c.locator == "section 5")
        sop4 = next(c for c in self.chunks if c.doc_type == "sop" and c.status == "in_force" and c.locator == "section 4")
        ex = re.search(r"Executive approves[^₹]*(₹[\d,]+)", sop5.text); mg = re.search(r"Manager approves[^₹]*(₹[\d,]+)", sop5.text)
        self.sop_approval = {"executive": money(ex[1]), "manager": money(mg[1]), "cite": sop5.cite, "cities": None}
        self.sop_photo = {"limit": money(sop4.text), "cite": sop4.cite, "start": date.min, "end": None, "collision_only": False}
        docs = {}
        for c in self.chunks:
            if c.doc_type in ("circular", "regional_memo"):
                docs.setdefault(c.file, []).append(c)
        for cs in docs.values():
            whole = " ".join(c.text.split(". ", 1)[-1] for c in cs)
            region = next((r for r in self.regions if f"Region {r}" in cs[0].text or r == cs[0].region), None)
            for c in cs:
                m = re.search(r"intimated within (\d+) days", c.text)
                if m:
                    p = next((x for x in cs if re.search(r"between .* and .* in ", x.text)), c)
                    ds = all_dates(p.text.split("applies to", 1)[-1])
                    cities = re.split(r",\s*|\s+and\s+", re.search(r"\d{4} in ([A-Z][^.]+)\.", p.text)[1])
                    self.relief.append({"days": int(m[1]), "from": ds[0], "to": ds[1], "cities": cities, "cite": c.cite, "scope": p.cite, "status": c.status})
                m = re.search(r"on photographs when the garage estimate is up to (₹|Rs\.? ?)([\d,]+)", c.text)
                if m:
                    self.photo.append({"limit": int(m[2].replace(",", "")), "start": c.start, "end": c.end, "cite": c.cite, "collision_only": "collision claim" in c.text})
                m = re.search(r"Executive (?:approves|may approve) a payable amount up to\D*([\d,]+)", c.text)
                if m:
                    since = re.search(r"intimated on or after (" + r"\d+ \w+ \d{4})", whole)
                    until = re.search(r"before (\d+ \w+ \d{4})", whole)
                    self.approval.append({"executive": int(m[1].replace(",", "")), "manager": self.sop_approval["manager"], "cite": c.cite, "issued": c.start,
                                          "since": parse_date(since[1]) if since else None, "until": parse_date(until[1]) if until else None,
                                          "flood_only": bool(re.search("flood", whole)), "cities": self.regions.get(region), "region": region})

    def photo_limit(self, on=TODAY, cause="collision"):
        live = [p for p in self.photo if p["start"] <= on and (not p["end"] or on < p["end"]) and (cause == "collision" or not p["collision_only"])]
        return max(live, key=lambda p: p["start"]) if live else self.sop_photo

    def approver(self, amount, total_loss, claim, cities, on):
        a = self.sop_approval
        for r in self.approval:
            inti = date.fromisoformat(claim["intimation_date"])
            if on >= r["issued"] and (not r["flood_only"] or claim["cause"].startswith("flood")) and (not r["since"] or inti >= r["since"]) \
                    and (not r["until"] or inti < r["until"]) and (not r["cities"] or cities & set(r["cities"])):
                a = r
        who = "Head of Claims" if total_loss or amount > a["manager"] else "Claims Manager" if amount > a["executive"] else "Claims Executive"
        return who, a

    def relief_for(self, claim):
        d = date.fromisoformat(claim["loss_date"])
        return next((r for r in self.relief if r["from"] <= d <= r["to"] and claim["loss_city"] in r["cities"] and claim["cause"].startswith("flood")), None)

    def _garages(self):
        c = next((c for c in self.chunks if c.doc_type == "garages"), None)
        self.garage_list, self.events = {}, []
        self.list_date, self.list_cite = parse_date(c.text), c.cite
        for ws in Sheet(next(os.path.join(r, c.file) for r, _, fs in os.walk(DOCS) if c.file in fs)).wb:
            for r in ws.iter_rows(values_only=True):
                if r and re.fullmatch(r"G-\d+", str(r[0])):
                    self.garage_list[r[0]] = {"name": r[1], "city": r[2], "cashless": str(r[3]).lower() == "yes"}
        for c in sorted((c for c in self.chunks if c.doc_type == "bulletin"), key=lambda c: c.start):
            m = re.search(r"garage (G-\d+)", c.text)
            t = c.text.split(": ", 1)[1]
            if not m or not re.search(r"cashless network", t):
                continue
            on = not re.search(r"is suspended|has left|is removed", t)
            ds = all_dates(t)
            if "Correction" in t and len(ds) > 1:  # the correction replaces the date first reported
                for e in self.events:
                    if e["garage"] == m[1] and e["date"] == ds[1]:
                        e["date"], e["cite"], e["text"] = ds[0], c.cite, t
                continue
            self.events.append({"garage": m[1], "date": ds[0] if ds else c.start, "cashless": on, "cite": c.cite, "text": t})

    def cashless(self, gid, on):
        """(cashless?, citation, reason). The register is a snapshot; bulletins change it before and after."""
        ev = sorted((e for e in self.events if e["garage"] == gid), key=lambda e: e["date"])
        past = [e for e in ev if e["date"] <= on]
        if past and not (past[-1]["date"] <= self.list_date <= on and self.garage_list.get(gid, {}).get("cashless") != past[-1]["cashless"]):
            return past[-1]["cashless"], past[-1]["cite"], past[-1]["text"]
        later = [e for e in ev if e["date"] > on]
        if later and on < self.list_date:
            return not later[0]["cashless"], later[0]["cite"], "Status before this change: " + later[0]["text"]
        if gid in self.garage_list:
            g = self.garage_list[gid]["cashless"]
            return g, self.list_cite, f"The network register of {self.list_date:%-d %B %Y} lists it as {'cashless' if g else 'not cashless'} and no bulletin changes that."
        return None, None, None
