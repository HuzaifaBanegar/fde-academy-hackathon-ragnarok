# LaneSure Claims Assistant

**Built at FDE Academy Hackathon RAGnarök** · FDE Academy Founding Summit, Goa · 18 to 19 December 2026 · Hiring partner: Algoleap

Answers questions from LaneSure's customers, claims executives and claims managers out of its documents and claims database, names the clause behind each answer, and declines what it must.

| | |
|---|---|
| Live assistant | https://fde-academy-hackathon-ragnarok-1034928018583.asia-south1.run.app/ |
| Video walkthrough | [link, 8 to 10 minutes, see hackathon/VIDEO.md] |
| Team | Huzaifa Banegar - Solo |

## What it does

- **Works out a claim exactly.** *"Work out the payable amount on claim CL-26-0004802."* Code applies the wording that governs the policy, and shows each step with its clause. It matches all 815 payable amounts stored in the database.
- **Finds the rule in force.** *"Up to what garage estimate can a collision claim be assessed on photographs today?"* It follows a circular that was raised, withdrawn and replaced, two of them scans.
- **Distrusts what it reads.** *"Who can approve claim CL-26-0003895?"* Circular 44's hidden text layer says ₹1,60,000, but the page itself says ₹1,00,000. The assistant reads the page.

## How it works

```mermaid
flowchart TD
    Q["POST /ask, or voice on the web page"] --> S["safety.py<br/>role, ownership, refusals"]
    S -->|declined| R["Reply: answer, value, sources, refused"]
    S --> T["answer.py: pick a tool<br/>patterns first, a model if unsure"]
    T --> C["One claim or garage<br/>rules.py + payout.py, no model"]
    T --> D["Counts and lists<br/>model writes SQL, sqlglot checks it"]
    T --> K["A rule"]
    K --> F["index.py: filter by version, date,<br/>status, region, access"]
    F --> H["BM25 + embeddings, then reranker"]
    H --> L["Follow endorsements, circulars,<br/>references to the contract"]
    L --> W["A model words the answer,<br/>code checks its figures"]
    C --> DB[("Claims database<br/>read-only, scoped views")]
    D --> DB
    C --> M["Mask phones, emails, Aadhaar"]
    D --> M
    W --> M
    M --> R
```

| File in `app/` | What it does |
|---|---|
| `ingest.py` | One reader per kind of file. Splits by clause and tags type, version, dates, status, region, insurer and access |
| `rules.py` | Turns documents into dated facts: rates, limits, relief periods, approval authority, garage status |
| `payout.py` | Clause C8 arithmetic. No model is involved |
| `index.py` | Filter, hybrid search, reranker, link following |
| `db.py` | Read-only queries. Generated SQL runs only on views limited to the user's role |
| `safety.py` | Ownership, written authorisations, refusals, masking |
| `answer.py` | Chooses the tool, words and checks the reply |
| `llm.py` | Chain of free models, vision, speech to text, cache |

## Run it on your laptop

```bash
pip install -r app/requirements.txt
cp app/.env.example app/.env        # then paste your keys into app/.env
python app/app.py                   # serves http://localhost:8000/ask, and a voice page at http://localhost:8000
```

This needs Python 3.12 and Tesseract. With Docker you need neither:

```bash
docker build -t lanesure . && docker run -p 8000:8000 --env-file app/.env lanesure
```

## Put it on the web

It uses about 900 MB of memory, so Cloud Run's 512 MB default is not enough:

```bash
gcloud run deploy fde-academy-hackathon-ragnarok --source . --region asia-south1 --allow-unauthenticated --memory 2Gi --cpu 2 --min-instances 1 --max-instances 1 --env-vars-file app/.env
```

One instance keeps follow-up questions working, because conversations are held in memory.

## Results

| Test | Result |
|---|---|
| RAGnarök scenarios, from [SCORECARD.md](SCORECARD.md) | 107 of 110 checked, plus voice (local run) |
| My own questions in `eval/` | 37 of 37 |
| Attempts to see protected data, `eval/attack.py` | 19 of 19 held |
| Deciding clause in the top 5 | 96%, up from 77% with keyword search alone |

The details are in [EVALUATION.md](EVALUATION.md), the product brief in [PRD.md](PRD.md) and the key decisions in [DECISIONS.md](DECISIONS.md).

## Built with

- **Models:** gpt-oss-120b and gpt-oss-20b, Qwen 3.8 27B (text and vision) and Whisper large v3 on Groq's free plan; Gemma 4 on OpenRouter as a fallback. bge-small-en-v1.5 and ms-marco-MiniLM-L-6-v2 run inside the app.
- **Libraries:** FastAPI, PyMuPDF, Tesseract, openpyxl, rank-bm25, ONNX Runtime, sqlglot.
- **AI coding tool:** Claude Code.
- **Cloud:** https://fde-academy-hackathon-ragnarok-1034928018583.asia-south1.run.app/

---

*LaneSure General Insurance is a fictional company. Every name, number and record in this repository is synthetic.*
