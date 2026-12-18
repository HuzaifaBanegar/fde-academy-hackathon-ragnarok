"""Settings. Everything about LaneSure's rules comes from DATA_DIR at startup, never from here."""
import os
from datetime import date

APP = os.path.dirname(os.path.abspath(__file__))
_ENV = os.path.join(APP, ".env")
if os.path.exists(_ENV):
    for _line in open(_ENV, encoding="utf-8-sig"):
        _k, _eq, _v = _line.strip().partition("=")
        if _eq and not _k.startswith("#") and _v.strip():
            os.environ.setdefault(_k.strip(), _v.strip().strip("\"'"))

DATA_DIR = os.path.abspath(os.environ.get("DATA_DIR", os.path.join(APP, "..", "data")))
DOCS = os.path.join(DATA_DIR, "documents")
DB_PATH = os.path.join(DATA_DIR, "database", "lanesure_claims.db")
CACHE = os.environ.get("CACHE_DIR", os.path.join(APP, "cache"))
TODAY = date.fromisoformat(os.environ.get("SCENARIO_DATE", "2026-12-18"))  # hackathon/DATA.md
for _k in [k for k in os.environ if k.endswith("_API_KEY") or k in ("LLM_CHAIN", "SIU_PDF_PASSWORD")]:
    os.environ[_k] = os.environ[_k].strip().strip("\"'").strip()  # hosts pass quotes and stray spaces through as they are
