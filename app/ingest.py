"""Reads every file in the data room into chunks that each carry a citation and the metadata that decides authority.

One reader per kind of file. A file that cannot be read becomes an 'unreadable' chunk, so the assistant can say so
instead of guessing. OCR and speech results are cached by file hash, so a changed file is always read again."""
import csv, glob, hashlib, io, os, re, zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime

import numpy as np
import openpyxl
import pymupdf as fitz
import pytesseract
from PIL import Image

import llm
from config import DOCS

CLAIM = re.compile(r"CL-?26-?\s?(\d{7})")
MONTHS = "January February March April May June July August September October November December".split()
DATE = re.compile(r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(MONTHS) + r")\s+(\d{4})")
BOILER = re.compile(r"^(Fictional document created.*|LaneSure General Insurance (Limited|is not a real company\.).*|Page \d+ of \d+|"
                    r"General Insurance is not a real company\.|Insurance is not a real company\.|"
                    r"(Policy wording|Add-on wording|Guideline|Policy|Brochure) LS-[\w-]+( [\w]+)?)\s*$")


@dataclass
class Chunk:
    file: str
    locator: str
    text: str
    doc_type: str = "other"      # wording, addon, manual, sop, circular, bulletin, rates, faq, brochure, claim_file, ...
    version: str = ""            # wording version: v3, v4, v5
    start: date | None = None    # effective from
    end: date | None = None      # effective until
    status: str = "in_force"     # in_force, draft, proposed, withdrawn, superseded, lapsed, unreadable
    region: str = ""
    insurer: str = "LaneSure"
    access: str = "public"       # public, staff, claim (that claim's file), manager
    claim_no: str = ""
    kind: str = "text"           # text, scan, image, audio, spreadsheet, word
    refs: list = field(default_factory=list)
    context: str = ""            # what the paragraph relies on, searched and shown with it but not cited
    id: int = -1

    @property
    def cite(self):
        return f"{self.file}, {self.locator}" if self.locator else self.file


def parse_date(text):
    m = DATE.search(text or "")
    return date(int(m[3]), MONTHS.index(m[2]) + 1, int(m[1])) if m else None


def all_dates(text):
    return [date(int(y), MONTHS.index(m) + 1, int(d)) for d, m, y in DATE.findall(text)]


def claims_in(text):
    return ["CL-26-" + n for n in dict.fromkeys(CLAIM.findall(re.sub(r"(?<=-)\s*\n\s*|(?<=CL)-\s+", "", text)))]


def flat(text):
    return re.sub(r"\s+", " ", text).strip()


# ---------- readers ----------

def _no_rules(img):
    """Whiten the ruled lines of a table, which otherwise stop Tesseract from reading the cells."""
    g = np.array(img.convert("L"))
    dark = g < 190
    for axis in (0, 1):
        d = dark if axis == 0 else dark.T
        out = g if axis == 0 else g.T
        for y in np.nonzero(d.sum(1) > 0.3 * d.shape[1])[0]:
            # only long unbroken runs are rules; a line of text is full of gaps
            row = np.concatenate(([0], d[y].view(np.int8), [0]))
            edge = np.flatnonzero(np.diff(row))
            for s, e in zip(edge[::2], edge[1::2]):
                if e - s > 0.15 * d.shape[1]:
                    out[max(0, y - 1):y + 2, s:e] = 255
    return Image.fromarray(g)


def _ocr(png, table=False):
    """Tesseract reads the page and says how sure it is. That score decides whether a page can be read at all."""
    img = Image.open(io.BytesIO(png))
    img = _no_rules(img) if table else img
    cfg = "--psm 6" if table else ""
    d = pytesseract.image_to_data(img, config=cfg, output_type=pytesseract.Output.DICT)
    conf = [float(c) for c, t in zip(d["conf"], d["text"]) if t.strip() and float(c) >= 0]
    return {"tesseract": pytesseract.image_to_string(img, config=cfg), "confidence": round(sum(conf) / len(conf), 1) if conf else 0,
            "sure_share": round(sum(c >= 70 for c in conf) / len(conf), 2) if conf else 0, "words": len(conf)}


def _figures(text):
    """Figures that can be compared between two readings. Tesseract reads a rupee sign as a digit or a symbol, so amounts
    are compared by their ending only."""
    return re.findall(r"\d+(?=\s*%)", text), {m[-6:] for m in re.findall(r"\d[\d,]*,\d{3}", text)}


def read_scan(png, key, table=False):
    """Two independent readings. The vision model handles handwriting, strike-through and the rupee sign; Tesseract checks
    its figures, because a vision model can invent a plausible table. On a page that Tesseract reads well, a vision
    reading whose figures disagree is thrown away."""
    hit = llm.cache_get("ocr", key)
    if hit:
        return hit
    out = _ocr(png, table)
    out["model"], out["vision"] = llm.read_image(png)
    if out["vision"]:
        (p1, a1), (p2, a2) = _figures(out["vision"]), _figures(out["tesseract"])
        out["figures_agree"] = p1 == p2 and (not table or a1 == a2)
        if not out["figures_agree"] and out["confidence"] >= 70 and out["sure_share"] >= 0.7:
            out["rejected_vision"], out["vision"] = out["vision"], None
        llm.cache_put("ocr", key, out)
    return out


def scan_text(o):
    return o["vision"] or o["tesseract"]


def _pdf(path, key):
    """Returns (pages, kind, note). A text layer behind a full-page picture is not trusted: the page is read again."""
    doc = fitz.open(path)
    if doc.needs_pass and not doc.authenticate(os.environ.get("SIU_PDF_PASSWORD", "")):
        raise PermissionError("password-protected")
    pages, kind, ocr = [], "text", None
    for n, page in enumerate(doc):
        area = max((fitz.Rect(i["bbox"]).get_area() for i in page.get_image_info()), default=0) / page.rect.get_area()
        text = page.get_text()
        if area > 0.6 or (area > 0.05 and len(doc) == 1) or len(text.strip()) < 20:
            kind = "scan" if area > 0.6 else "image"
            table = area <= 0.6  # a picture set inside a typed page is usually a table: read it alone, enlarged
            clip = max((fitz.Rect(i["bbox"]) for i in page.get_image_info()), key=lambda r: r.get_area()) if table and page.get_image_info() else None
            ocr = read_scan(page.get_pixmap(dpi=300 if clip else 150, clip=clip).tobytes("png"), f"{key}_{n}", bool(clip))
            seen = scan_text(ocr)
            covered = sum(w in seen for w in text.split()) >= 0.9 * len(text.split())
            text = seen if area > 0.6 or covered else text + "\n" + seen
        pages.append(text)
    return pages, kind, ocr


def _clean(pages):
    return "\n".join(l for p in pages for l in p.split("\n") if l.strip() and not BOILER.match(l.strip()))


def clause_chunks(text, name, base):
    """Wordings, guidelines and policies: a clause number alone on a line starts a chunk, and so does a schedule."""
    out, cur, part = [], None, ""
    def close():
        if cur and cur[0].startswith("Schedule"):
            t = flat(" ".join(cur[1]))
            t = re.sub(r" (\d+%|Nil|₹[\d,]+)(?= [A-Z0-9])", r": \1;", t)
            out.append(Chunk(name, cur[0], t, **base))
        elif cur and cur[1]:
            out.append(Chunk(name, cur[0], (part + ". " if part and cur[0].startswith("clause") else "") + cur[0] + ": " + flat(" ".join(cur[1])), **base))
    for line in text.split("\n"):
        s = line.strip()
        if re.fullmatch(r"[A-Z]\d{1,2}[A-Z]?", s):
            close(); cur = [f"clause {s}", []]
        elif re.match(r"Schedule [A-Z]:", s):
            close(); part = s; cur = [s.split(":")[0], [s]]
        elif re.match(r"(Part|Section) [A-Z][.:]|.{5,60}\(code \w+\)$", s):
            close(); cur = None; part = s
        elif cur:
            cur[1].append(s)
        else:
            cur = ["introduction", [s]]
    close()
    return out


def manual_chunks(text, name, base):
    """The manual: numbered sections, worked situations, questions and answers, and one chunk per endorsement."""
    body, annex = text.split("1. Definitions\n", 1)[-1], ""
    body = "1. Definitions\n" + body
    note = ""
    m = re.search(r"^Annexure [A-Z]: ", body, re.M)
    body, annex = (body[:m.start()], body[m.start():]) if m else (body, "")
    out, head, cur = [], "", None
    def close():
        if cur:
            out.append(Chunk(name, f"section {cur[0]}", f"{head}. {cur[0]} {flat(' '.join(cur[1]))}", **base))
    for line in body.split("\n"):
        s = line.strip()
        if re.fullmatch(r"\d{1,2}\.\d{1,2}", s):
            close(); cur = [s, []]
        elif re.match(r"\d{1,2}\. [A-Z]", s):
            close(); cur = None; head = s
        elif s.startswith("†"):
            note = s
        elif cur:
            cur[1].append(s)
    close()
    for c in out:  # a footnote belongs to the clause that carries its mark
        if note and c.text.endswith("†"):
            c.text += " Footnote: " + note[1:].strip()
    for block in re.split(r"(?=^Annexure [A-Z]: )", annex, flags=re.M):
        if not block.strip():
            continue
        label = block[:10]
        if "egister of endorsements" in block.split("\n")[0]:
            rows = re.split(r"(?=^E-\s*\n?\s*\d{2}\s*$)", block, flags=re.M)
            out.append(Chunk(name, label, flat(rows[0]), **base))
            for r in rows[1:]:
                t = flat(r.split("LaneSure General")[0]).replace("E- ", "E-")
                no = t[:4]
                eff = parse_date(t)
                st = "proposed" if re.search(r"Proposed|not approved", t) else "withdrawn" if "Withdrawn" in t else "in_force"
                target = re.search(r"E-\d{2} ([\d.]+)", t)
                out.append(Chunk(name, f"{label}, endorsement {no}", f"Endorsement {no} amends section {t[5:]}. Status: {st.replace('_', ' ')}.",
                                 **{**base, "start": eff, "status": st}, refs=[target[1]] if target else []))
        elif "Worked situations" in block:
            out += [Chunk(name, f"{label}, {p[:11]}", flat(p), **base) for p in re.split(r"(?=^Situation [A-Z]$)", block, flags=re.M)[1:]]
        elif "Questions" in block.split("\n")[0]:
            out += [Chunk(name, label, flat(p), **base) for p in re.split(r"(?=^Q\. )", block, flags=re.M)[1:]]
        elif "Documents by type" in block:
            rows = list(dict.fromkeys(flat(r) for r in re.split(r"(?=^(?:Collision|Flood,|Any)$)", block, flags=re.M)[1:]))
            for k in ("Collision", "Flood, body", "Flood, engine", "Any"):
                out.append(Chunk(name, label, f"Documents by type of claim, {k}: " + "; ".join(r[len(k):].strip() for r in rows if r.startswith(k)), **base))
        else:
            out.append(Chunk(name, label, flat(block), **base))
    return out


def circular_chunks(text, name, base):
    d = parse_date(text)
    no = re.search(r"LS/CL/\d{4}/\d+|NR-\d/\d{4}/\d+", text)
    sub = re.search(r"Subject:\s*(.+?)(?=\n\s*1\.|\n\n)", text, re.S)
    to = re.search(r"To:\s*(.+)", text)
    subject = flat(sub[1]) if sub else name
    region = "North-2" if "North-2" in (to[1] if to else "") or name.startswith("Memo_NR") else "West-3" if "West-3" in (to[1] if to else "") + subject else ""
    title = f"{'Regional memo' if 'Memo' in name else 'Circular'} {no[0] if no else name} of {d}, {subject}"
    status = "lapsed" if any(x < _today() for x in all_dates(" ".join(re.findall(r"lapses on [^.]+", text)))) else "in_force"
    paras = re.split(r"(?m)^\s*(?=\d{1,2}\. )", text)[1:]
    out = []
    for p in paras:
        p = flat(re.split(r"\n\s*(?:Head of Claims|Regional Claims Head)", p)[0])
        n = p.split(".")[0]
        eff = re.search(r"with effect from ([^,.]+)", p, re.I)
        out.append(Chunk(name, f"paragraph {n}", f"{title}. {p}", **{**base, "region": region, "status": status,
                   "start": parse_date(eff[1]) if eff and parse_date(eff[1]) else d}, refs=re.findall(r"LS/CL/\d{4}/\d+", p)))
    for c in out[1:]:  # "For these losses ..." means nothing without paragraph 1, which sets the scope
        if re.match(r"\d+\. (For these|This circular|From that|These|Where)", c.text[len(title) + 2:]):
            c.context = flat(out[0].text[len(title) + 2:])
    return out


def _docx(path):
    xml = zipfile.ZipFile(path).read("word/document.xml").decode("utf-8")
    tracked = bool(re.search(r"<w:(ins|del) ", xml))
    xml = re.sub(r"<w:ins [^>]*>.*?</w:ins>", "", xml, flags=re.S).replace("w:delText", "w:t")  # the text as issued
    paras = re.split(r"</w:p>", xml)
    return [flat(re.sub(r"<[^>]+>", "", "".join(re.findall(r"<w:t(?: [^>]*)?>.*?</w:t>", p, re.S)))).replace("&amp;", "&") for p in paras], tracked


def sop_chunks(path, name):
    paras, tracked = _docx(path)
    draft = tracked or any("under review" in p for p in paras[:4])
    base = dict(doc_type="sop", access="staff", kind="word", status="draft" if draft else "in_force")
    out, head, buf = [], None, []
    for p in paras + ["99. end"]:
        m = re.match(r"(\d{1,2})\. (.+)", p)
        if m:
            if head and buf:
                out.append(Chunk(name, f"section {head[0]}", f"SOP {head[1]}: " + " ".join(buf), **base))
            head, buf = (m[1], m[2]), []
        elif head and p:
            buf.append(p)
    return out


class Sheet:
    """Evaluates the few formulas a rate card uses: ROUND, arithmetic and references to other, even hidden, sheets."""
    def __init__(self, path):
        self.wb = openpyxl.load_workbook(path)

    def value(self, ws, v, depth=0):
        if not (isinstance(v, str) and v.startswith("=")) or depth > 20:
            return v
        def ref(m):
            s = self.wb[(m[1] or m[2]).strip("'")] if (m[1] or m[2]) else ws
            x = self.value(s, s[m[3].replace("$", "")].value, depth + 1)
            return repr(x if x is not None else 0)
        expr = re.sub(r"(?:('[^']+')!|(\w+)!)?(\$?[A-Z]{1,2}\$?\d+)\b", ref, v[1:])
        return calc(re.sub(r"\bROUND\(", "round(", expr))


def calc(expr):
    """Arithmetic on numbers only."""
    import ast, operator as op
    ops = {ast.Add: op.add, ast.Sub: op.sub, ast.Mult: op.mul, ast.Div: op.truediv, ast.USub: op.neg}
    fns = {"round": lambda x, n=0: int(x * 10**int(n) + 0.5) / 10**int(n), "min": min, "max": max}
    def ev(n):
        if isinstance(n, ast.Expression): return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)): return n.value
        if isinstance(n, ast.BinOp): return ops[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp): return ops[type(n.op)](ev(n.operand))
        if isinstance(n, ast.Call) and n.func.id in fns: return fns[n.func.id](*map(ev, n.args))
        raise ValueError("not arithmetic")
    r = ev(ast.parse(expr, mode="eval"))
    return int(r) if float(r).is_integer() else r


def xlsx_chunks(path, name):
    s, out = Sheet(path), []
    for ws in s.wb:
        rows = [[s.value(ws, c.value) for c in r] for r in ws.iter_rows()]
        rows = [r for r in rows if any(x is not None for x in r)]
        wide = [r for r in rows if sum(x is not None for x in r) > 1]
        if not wide:
            continue
        head = wide[0]
        old = "superseded" in ws.title.lower() or any("superseded" in str(x).lower() for r in rows if r not in wide for x in r if x)
        base = dict(doc_type="garages" if "garage" in name.lower() else "rates", kind="spreadsheet",
                    access="staff" if "Rate_Card" in name else "public", status="superseded" if old else "in_force")
        lines = ["; ".join(f"{h}: {x}" for h, x in zip(head, r) if x is not None) for r in wide[1:]]
        if len(lines) > 30:  # a register is looked up by rules.py, not searched row by row
            lines = lines[:0] + [f"{flat(str(rows[0][0]))}. Register with {len(lines)} rows and columns {', '.join(map(str, head))}."]
        out.append(Chunk(name, f"sheet {ws.title}", f"{ws.title.replace('_', ' ')}. " + " | ".join(lines), **base))
    return out


def md_chunks(path, name, archive):
    text = open(path, encoding="utf-8").read()
    out = []
    if name.startswith("bulletin"):
        d = date.fromisoformat(name[9:19])
        for n, item in enumerate(re.findall(r"^- (.+)", text, re.M), 1):
            out.append(Chunk(name, f"item {n}", f"Weekly bulletin of {d}: {item}", doc_type="bulletin", access="staff", start=d,
                             refs=re.findall(r"LS/CL/\d{4}/\d+", item)))
    elif "Transcript" in name:
        for block in re.split(r"(?=^## )", text, flags=re.M)[1:]:
            c = claims_in(block)
            out.append(Chunk(name, block.split("\n")[0][3:].split(",")[0], flat(block), doc_type="claim_file" if c else "transcript",
                             access="claim" if c else "staff", claim_no=c[0] if c else ""))
    else:
        for q, a in re.findall(r"^\*\*(.+?)\*\*\n(.+)", text, re.M):
            out.append(Chunk(name, q, f"FAQ. {q} {a}", doc_type="faq", status="superseded" if archive else "in_force"))
    return out


def csv_chunks(path, name):
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "cp1252"):
        try:
            text = raw.decode(enc); break
        except UnicodeDecodeError:
            pass
    rows = list(csv.DictReader(io.StringIO(text), delimiter=";" if text[:200].count(";") > text[:200].count(",") else ","))
    out = []
    for n, r in enumerate(rows, 2):
        line = "; ".join(f"{k}: {v}" for k, v in r.items())
        if re.search(r"password", line, re.I):
            continue  # a credential never enters the index
        c = claims_in(line)
        out.append(Chunk(name, f"row {n}", line, doc_type="claim_file" if c else "it_export", access="claim" if c else "staff", claim_no=c[0] if c else ""))
    return out


def _today():
    from config import TODAY
    return TODAY


def unreadable(name, why, text=""):
    c = claims_in(text + " " + name)
    words = re.sub(r"[_\-.]+", " ", name)
    return [Chunk(name, "", f"The file {words} ({flat(text)[:160]}) is on record but could not be read: {why}. Its contents are unknown.",
                  doc_type="unreadable", status="unreadable", access="claim" if c else "staff", claim_no=c[0] if c else "", kind="scan")]


def read_file(path):
    name, rel = os.path.basename(path), os.path.relpath(path, DOCS)
    key = hashlib.sha256(open(path, "rb").read()).hexdigest()[:24]
    ext = name.rsplit(".", 1)[-1].lower()
    archive = rel.startswith("_archive")
    if archive and name.lower().startswith("readme"):
        return []  # a note about the folder, not a LaneSure rule
    if ext == "xlsx":
        return xlsx_chunks(path, name)
    if ext == "docx":
        return sop_chunks(path, name)
    if ext == "csv":
        return csv_chunks(path, name)
    if ext == "md":
        return md_chunks(path, name, archive)
    if ext in ("wav", "mp3", "m4a", "ogg", "flac"):
        hit = llm.cache_get("stt", key) or {}
        text = hit.get("text") or llm.transcribe(open(path, "rb").read(), name)
        if not text:
            return unreadable(name, "the recording could not be transcribed")
        llm.cache_put("stt", key, {"file": name, "text": text})
        c = claims_in(text)
        return [Chunk(name, "recorded call", f"Recorded helpline call. {text}", doc_type="claim_file" if c else "transcript",
                      access="claim" if c else "staff", claim_no=c[0] if c else "", kind="audio")]
    if ext in ("png", "jpg", "jpeg"):
        o = read_scan(_png(path), key)
        text = scan_text(o)
        c = claims_in(text + " " + name)
        kind = "chat screenshot" if "chat" in name.lower() else "field note" if "note" in name.lower() else "image"
        return [Chunk(name, kind, f"{kind.capitalize()} for {', '.join(c)}. {text}", doc_type="claim_file", access="claim" if c else "staff",
                      claim_no=c[0] if c else "", kind="image")]
    if ext != "pdf":
        return []
    pages, kind, ocr = _pdf(path, key)
    text = _clean(pages)
    if kind == "scan" and ocr and (ocr["sure_share"] < 0.5 or text.lower().count("[illegible]") * 8 > len(text.split())):
        return unreadable(name, "the page is illegible", "\n".join(text.split("\n")[:4]))
    if not rel.startswith("_archive") and not re.search(r"LaneSure|NR-\d/", "\n".join(pages)) or "Other_Insurers" in rel:
        base = dict(doc_type="other_insurer", insurer="other", kind=kind, status="other_insurer")
        return clause_chunks(text, name, base)
    if archive or "DRAFT" in text[:400]:
        return clause_chunks(text, name, dict(doc_type="wording", version="draft", status="draft"))
    if "Circular" in name or "Memo" in name:
        return circular_chunks(text, name, dict(doc_type="circular" if "Circular" in name else "regional_memo", access="staff", kind=kind))
    if "Claims_Manual" in name:
        return manual_chunks("\n".join(pages), name, dict(doc_type="manual", start=parse_date("\n".join(pages))))
    if "SIU" in name:
        out = []
        for p in re.split(r"(?=CL-26-\d{7})", text):
            c = claims_in(p)
            if c:
                out.append(Chunk(name, f"case {c[0]}", "SIU case summary. " + flat(p), doc_type="siu", access="manager", claim_no=c[0]))
        return out
    if "Addendum" in name:
        eff = re.search(r"start on or after ([^.]+)", text)
        return [Chunk(name, "Revised Schedule A", flat(text), doc_type="rate_addendum", start=parse_date(eff[1]) if eff else None, kind=kind)]
    v = re.search(r"Policy wording.*? V(\d)|Version (\d)", "\n".join(pages))
    if "Policy_Wording" in name:
        ds = all_dates(text.split("A2")[0])
        rng = re.search(r"commence on or after (.+?)\.", flat(text))
        span = all_dates(rng[1]) if rng else ds[:1]
        base = dict(doc_type="wording", version=f"v{v[1] or v[2]}", start=span[0], end=span[1] if len(span) > 1 else None)
    elif "Addon" in name:
        base = dict(doc_type="addon")
    elif re.search(r"Brochure", name):
        return [Chunk(name, "brochure", flat(text), doc_type="brochure")]
    elif "Letter" in rel or claims_in(text):
        c = claims_in(text)
        return [Chunk(name, "letter", flat(text), doc_type="claim_file", access="claim", claim_no=c[0] if c else "", kind=kind)]
    else:
        base = dict(doc_type="grievance_policy" if "Grievance" in name else "guideline" if "Guideline" in name else "notice",
                    access="public" if "Grievance" in name else "staff", kind=kind)
    return clause_chunks(text, name, base)


def _png(path):
    img = Image.open(path).convert("RGB")
    img.thumbnail((1400, 1400))
    b = io.BytesIO()
    img.save(b, "PNG")
    return b.getvalue()


def _safe(path):
    name = os.path.basename(path)
    try:
        return read_file(path)
    except PermissionError:
        return [Chunk(name, "", f"{name} is password-protected and has not been unlocked.", doc_type="siu" if "SIU" in name else "unreadable",
                      status="unreadable", access="manager" if "SIU" in name else "staff")]
    except Exception as e:
        print(f"ingest: {name}: {type(e).__name__}: {e}", flush=True)
        return unreadable(name, "the file is damaged")


def load():
    paths = sorted(p for p in glob.glob(f"{DOCS}/**/*", recursive=True) if os.path.isfile(p) and not os.path.basename(p).startswith("."))
    with ThreadPoolExecutor(4) as ex:
        chunks = [c for cs in ex.map(_safe, paths) for c in cs if c.text.strip()]
    chunks = list({(c.file, c.locator, c.text): c for c in chunks}.values())
    by_no = {}
    for c in chunks:
        m = re.match(r"Circular (LS/CL/\d{4}/\d+)", c.text)
        if m:
            by_no.setdefault(m[1], []).append(c)
    for c in chunks:  # resolve the circular chain: a withdrawn circular has no effect from the date given
        for no in re.findall(r"Circular (LS/CL/\d{4}/\d+)[^.]*? is withdrawn", c.text.split(". ", 1)[-1]) if c.doc_type == "circular" else []:
            for w in by_no.get(no, []):
                w.status, w.end = "withdrawn", c.start
    by_ver = sorted({(c.start, c.version) for c in chunks if c.doc_type == "wording" and c.status == "in_force" and c.start})
    for c in chunks:
        if c.doc_type == "wording" and c.status == "in_force" and not c.end:
            later = [s for s, v in by_ver if s > c.start]
            c.end = date.fromordinal(later[0].toordinal() - 1) if later else None
    for n, c in enumerate(chunks):
        c.id = n
    return chunks


if __name__ == "__main__":
    from collections import Counter
    cs = load()
    print(len(cs), Counter(c.doc_type for c in cs), Counter(c.status for c in cs))
    for c in cs:
        print(c.id, "|", c.cite, "|", c.doc_type, c.version, c.status, c.start, c.end, c.access, c.claim_no, "|", c.text[:int(os.environ.get("W", 130))])
