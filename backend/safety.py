"""
Tehlikeli AWS action'ları için onay katmanı.

LLM tool_call ürettiğinde:
- Tool destructive değilse: direkt çalıştır.
- Destructive ise: pending_action olarak kaydet, kullanıcıya onay sor.
- Kullanıcı "evet/confirm/onayla" yazarsa çalıştır; "hayır/iptal" derse düşür.
"""
from __future__ import annotations

import os
import uuid
from dataclasses import dataclass, field
from typing import Any

from aws_tools import DESTRUCTIVE_TOOLS, TOOL_REGISTRY

ALLOW_UNSAFE = os.getenv("ALLOW_UNSAFE", "false").lower() == "true"


@dataclass
class PendingAction:
    id: str
    tool: str
    args: dict[str, Any]


@dataclass
class SessionState:
    """Per-session konuşma & bekleyen action state'i."""
    messages: list[dict] = field(default_factory=list)
    pending: PendingAction | None = None


def is_destructive(tool_name: str) -> bool:
    return tool_name in DESTRUCTIVE_TOOLS and not ALLOW_UNSAFE


def queue_pending(state: SessionState, tool: str, args: dict) -> str:
    action_id = uuid.uuid4().hex[:8]
    state.pending = PendingAction(id=action_id, tool=tool, args=args)
    return (
        f"[ONAY GEREKLİ] Çalıştırmak üzere olduğum işlem: "
        f"`{tool}({args})`. Devam etmek için 'evet' veya 'onayla' yaz; "
        f"iptal için 'hayır' yaz."
    )


CONFIRM_WORDS = {"evet", "onayla", "confirm", "yes", "y", "ok", "tamam", "devam"}
CANCEL_WORDS = {"hayır", "hayir", "iptal", "cancel", "no", "n", "vazgec", "vazgeç"}


def resolve_pending(state: SessionState, user_text: str) -> str | None:
    """Kullanıcı metnini pending action ile eşleştir. None dönerse pending yok ya da kullanıcı onay dilinde konuşmuyor."""
    if not state.pending:
        return None
    text = user_text.strip().lower()
    if any(w in text.split() for w in CONFIRM_WORDS) or text in CONFIRM_WORDS:
        action = state.pending
        state.pending = None
        fn = TOOL_REGISTRY[action.tool]
        result = fn(**action.args)
        return f"[ONAYLANDI] `{action.tool}` çalıştırıldı. Sonuç: {result}"
    if any(w in text.split() for w in CANCEL_WORDS) or text in CANCEL_WORDS:
        cancelled = state.pending
        state.pending = None
        return f"[İPTAL] `{cancelled.tool}` çalıştırılmadı."
    return None
