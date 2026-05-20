"""
FastAPI giriş noktası.

Endpoints:
  GET  /              -> frontend
  POST /api/chat      -> { session_id, message } -> { reply, tool_trace }
  POST /api/reset     -> { session_id } -> yeni boş state
  GET  /api/health    -> ollama ping
"""
from __future__ import annotations

import os
import uuid
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

# .env'i en başta yükle (diğer modüller env var'larına güveniyor).
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from llm_client import OLLAMA_HOST, OLLAMA_MODEL, chat_once  # noqa: E402
from safety import SessionState, resolve_pending  # noqa: E402

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

app = FastAPI(title="AWS NL Client", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Basit in-memory session store. Production'da Redis/SQLite'e taşı.
SESSIONS: dict[str, SessionState] = {}


def _get_session(sid: str | None) -> tuple[str, SessionState]:
    if not sid or sid not in SESSIONS:
        sid = uuid.uuid4().hex
        SESSIONS[sid] = SessionState()
    return sid, SESSIONS[sid]


class ChatRequest(BaseModel):
    session_id: str | None = None
    message: str
    rag_enabled: bool = False  # frontend toggle'ından gelir; True ise Kendra retrieve devreye girer


class ChatResponse(BaseModel):
    session_id: str
    reply: str
    tool_trace: list[dict] = []
    sources: list[dict] = []  # RAG açıkken Kendra'dan dönen passage'lar
    pending: bool = False


class ResetRequest(BaseModel):
    session_id: str | None = None


@app.get("/api/health")
async def health():
    async with httpx.AsyncClient(timeout=5.0) as client:
        try:
            r = await client.get(f"{OLLAMA_HOST}/api/tags")
            r.raise_for_status()
            tags = [m["name"] for m in r.json().get("models", [])]
            return {
                "ok": True,
                "ollama_host": OLLAMA_HOST,
                "model": OLLAMA_MODEL,
                "model_loaded": OLLAMA_MODEL in tags,
                "available_models": tags,
            }
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "ollama_host": OLLAMA_HOST, "error": str(e)}


@app.post("/api/chat", response_model=ChatResponse)
async def chat(req: ChatRequest):
    sid, state = _get_session(req.session_id)

    # Önce pending destructive action var mı, kullanıcı ona cevap mı veriyor?
    pending_reply = resolve_pending(state, req.message)
    if pending_reply is not None:
        return ChatResponse(session_id=sid, reply=pending_reply, tool_trace=[])

    try:
        result = await chat_once(state, req.message, rag_enabled=req.rag_enabled)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"Ollama error: {e}")

    return ChatResponse(
        session_id=sid,
        reply=result["reply"],
        tool_trace=result["tool_trace"],
        sources=result.get("sources", []),
        pending=state.pending is not None,
    )


@app.post("/api/reset")
async def reset(req: ResetRequest):
    sid, _ = _get_session(req.session_id)
    SESSIONS[sid] = SessionState()
    return {"session_id": sid, "ok": True}


@app.get("/")
async def index():
    idx = FRONTEND_DIR / "index.html"
    if idx.exists():
        return FileResponse(idx)
    return {"message": "frontend not built yet. use /api/chat directly."}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host=os.getenv("APP_HOST", "0.0.0.0"),
        port=int(os.getenv("APP_PORT", "8000")),
        reload=True,
    )
