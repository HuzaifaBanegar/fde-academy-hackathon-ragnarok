"""LaneSure claims assistant. POST /ask follows hackathon/API.md; GET / is a page that also listens and speaks.

Run:  pip install -r app/requirements.txt && python app/app.py
"""
import os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config  # noqa: E402  loads app/.env first
import llm  # noqa: E402
from answer import Assistant  # noqa: E402
from fastapi import FastAPI, File, HTTPException, UploadFile  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from pydantic import BaseModel  # noqa: E402

app = FastAPI(title="LaneSure Claims Assistant")
bot = Assistant()


class User(BaseModel):
    id: str
    role: str


class Ask(BaseModel):
    question: str
    user: User
    conversation_id: str | None = None


@app.post("/ask")
def ask(req: Ask):
    return bot.ask(req.question, req.user.model_dump(), req.conversation_id)


@app.post("/stt")
def stt(audio: UploadFile = File(...)):
    data = audio.file.read(10_000_001)
    if len(data) > 10_000_000:
        raise HTTPException(413, "Recording too long")
    text = llm.transcribe(data, audio.filename or "voice.webm")
    if not text:
        raise HTTPException(503, "Speech to text is not available right now")
    return {"text": text}


@app.get("/health")
def health():
    return {"ok": True, "chunks": len(bot.chunks), "dense": bot.index.embed is not None, "llm": llm.stats}


@app.get("/", include_in_schema=False)
def page():
    return FileResponse(os.path.join(config.APP, "static", "index.html"))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
