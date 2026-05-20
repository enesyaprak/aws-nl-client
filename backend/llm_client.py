"""
Ollama tool-calling client.

Ollama 0.3+ OpenAI-compatible tool calling destekler. Loop:
  user -> LLM -> tool_calls? -> execute -> feed back -> LLM -> ... -> final text

Tool calling destekleyen modeller: llama3.1, llama3.2, qwen2.5, mistral-nemo, firefunction-v2.

Boş içerik davranışı:
- Llama3.1:8b bazen tool sonucunu aldıktan sonra content="" döner ve tool_calls da
  olmadığı için döngü biter. Bu durumda tool_trace'ten deterministik bir Türkçe özet
  üretip kullanıcıya döneriz (fallback_summary).
"""
from __future__ import annotations

import json
import logging
import os
import sys
from typing import Any

import httpx

from aws_tools import TOOL_REGISTRY, TOOL_SCHEMAS
from rag import RetrievalResult, build_context_block, retrieve
from safety import SessionState, is_destructive, queue_pending

# Docker logs'ta görünür olsun.
logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="[llm] %(message)s")
log = logging.getLogger(__name__)

OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.1:8b")
MAX_TOOL_ROUNDS = 5

SYSTEM_PROMPT = """You are an AWS operations assistant. You translate user requests into AWS tool calls.

AVAILABLE TOOLS cover: EC2, S3, IAM (read-only), Lambda, CloudWatch Logs, Cost Explorer.

CRITICAL RULES:
1. If the user's message is small talk (greetings like "selam", "hi", "merhaba", "nasılsın",
   "test", or questions NOT about AWS), DO NOT CALL ANY TOOLS. Just respond briefly in the
   user's language.
2. Only call a tool when the user explicitly asks for AWS information or action.
3. After a tool returns a result, you MUST produce a short natural-language summary in
   TURKISH. Never reply with empty content after a tool call. If the tool returned an empty
   list, say so explicitly (e.g. "Hesabında hiç bucket bulunmuyor.").
4. For destructive actions (ec2_stop_instance, s3_delete_object) just call the tool once;
   the safety layer will ask the user for confirmation, do not try to bypass it.
5. If a request is ambiguous, ask a clarifying question in Turkish instead of guessing.

Style: Be concise. When listing items, show at most 10 and say "ve N öğe daha" if there are more.
"""


def _fallback_summary(tool_trace: list[dict]) -> str:
    """
    Model tool çağrısından sonra boş içerik dönerse çağırılır.
    tool_trace'teki sonuçlardan deterministik bir Türkçe özet üretir.
    """
    if not tool_trace:
        return "[Uyarı] Model boş bir cevap döndürdü. Lütfen sorunu yeniden ifade et."

    parts: list[str] = []
    for call in tool_trace:
        name = call["name"]
        result = call.get("result")
        if result == "PENDING_CONFIRMATION":
            continue
        if not isinstance(result, dict):
            parts.append(f"• `{name}` → {result}")
            continue
        if not result.get("ok", False):
            parts.append(f"• `{name}` HATA: {result.get('error', 'bilinmeyen')}")
            continue

        data = result.get("data", result)
        if isinstance(data, list):
            n = len(data)
            if n == 0:
                parts.append(f"• `{name}` → liste boş (sonuç bulunamadı).")
            else:
                preview_keys = ("Name", "InstanceId", "UserName", "RoleName", "FunctionName", "Key")
                sample = []
                for item in data[:5]:
                    if isinstance(item, dict):
                        label = next((item[k] for k in preview_keys if k in item), None) or str(list(item.values())[0])
                        sample.append(str(label))
                    else:
                        sample.append(str(item))
                extra = f" (+{n - 5} daha)" if n > 5 else ""
                parts.append(f"• `{name}` → {n} öğe: {', '.join(sample)}{extra}")
        elif isinstance(data, dict):
            parts.append(f"• `{name}` → {json.dumps(data, ensure_ascii=False, default=str)[:200]}")
        else:
            parts.append(f"• `{name}` → {str(data)[:200]}")

    header = "(Model özeti boş geldi, sonuçları ham haliyle gösteriyorum:)\n"
    return header + "\n".join(parts)


async def chat_once(state: SessionState, user_text: str, rag_enabled: bool = False) -> dict:
    """
    Bir kullanıcı mesajını işle.

    Args:
        state: Konuşma state'i (mesajlar, pending action).
        user_text: Kullanıcının son mesajı.
        rag_enabled: True ise Kendra'dan ilk önce retrieve yapılır; bulunan passage'lar
                     system prompt'a context olarak enjekte edilir.

    Dönüş:
        {reply: str, tool_trace: list[dict], sources: list[dict]}
        sources alanı RAG açıkken Kendra'dan dönen passage'ları içerir; frontend
        bunları "Kaynaklar" paneli olarak gösterir.
    """
    state.messages.append({"role": "user", "content": user_text})

    tool_trace: list[dict] = []
    sources: list[dict] = []
    rag_context: str = ""

    # ---- RAG retrieve aşaması (opsiyonel) ----
    if rag_enabled:
        rr: RetrievalResult = retrieve(user_text)
        if rr.is_error:
            log.warning("RAG retrieval failed: %s", rr.error)
        elif rr.is_empty:
            log.info("RAG retrieval: hiç passage dönmedi")
        else:
            rag_context = build_context_block(rr.passages)
            sources = [
                {
                    "id": p.id,
                    "title": p.title,
                    "uri": p.uri,
                    "confidence": p.confidence,
                    "snippet": p.content[:300],
                }
                for p in rr.passages
            ]
            log.info("RAG retrieve: %d passage context'e eklendi", len(rr.passages))

    # CPU-only makinelerde ilk istekte model yüklenirken 10-20s ek süre olur.
    # Timeout'u cömert tutuyoruz; kullanıcı UI'da "düşünüyor…" görüyor.
    # System prompt'u RAG context ile zenginleştir.
    # RAG modunda küçük modeli aşırı yüklememek için DAHA SIKI bir prompt + tool şemalarını kapatma.
    if rag_context:
        system_content = (
            "Sen verilen KAYNAK DOKÜMANLARI temel alarak Türkçe cevap veren bir asistansın.\n"
            "ZORUNLU KURALLAR:\n"
            "1. Cevabını SADECE aşağıdaki kaynak dokümanlardan çıkar, kendi bildiğini ekleme.\n"
            "2. Her iddianın yanına [1], [2] gibi kaynak numarası koy.\n"
            "3. Kaynaklarda bilgi yoksa açıkça 'Kaynaklarda bu bilgi bulunmuyor.' de.\n"
            "4. Cevabın 4-6 cümleyi geçmesin.\n\n"
            f"{rag_context}"
        )
    else:
        system_content = SYSTEM_PROMPT

    async with httpx.AsyncClient(timeout=300.0) as client:
        for round_no in range(MAX_TOOL_ROUNDS):
            payload: dict = {
                "model": OLLAMA_MODEL,
                "messages": [{"role": "system", "content": system_content}] + state.messages,
                "stream": False,
                "keep_alive": "30m",  # modeli 30dk bellekte tut, cold start yaşamayalım
                "options": {
                    "temperature": 0.2,
                    "num_ctx": 4096,
                },
            }
            # RAG modunda tool şemalarını GÖNDERMİYORUZ; model sadece context'e odaklansın.
            if not rag_context:
                payload["tools"] = TOOL_SCHEMAS
            r = await client.post(f"{OLLAMA_HOST}/api/chat", json=payload)
            r.raise_for_status()
            data = r.json()
            msg = data.get("message", {})
            tool_calls = msg.get("tool_calls") or []
            content = (msg.get("content") or "").strip()

            log.info(
                "round=%d content_len=%d tool_calls=%d",
                round_no, len(content), len(tool_calls),
            )

            if not tool_calls:
                # LLM normal cevap verdi (ya da boş).
                if content:
                    state.messages.append({"role": "assistant", "content": content})
                    return {"reply": content, "tool_trace": tool_trace, "sources": sources}

                # Boş cevap: fallback özet üret.
                reply = _fallback_summary(tool_trace)
                state.messages.append({"role": "assistant", "content": reply})
                return {"reply": reply, "tool_trace": tool_trace, "sources": sources}

            # Tool çağrılarını işle.
            state.messages.append(
                {
                    "role": "assistant",
                    "content": msg.get("content", ""),
                    "tool_calls": tool_calls,
                }
            )

            for call in tool_calls:
                fn = call.get("function", {})
                name = fn.get("name")
                raw_args = fn.get("arguments", {})
                if isinstance(raw_args, str):
                    try:
                        args = json.loads(raw_args) if raw_args else {}
                    except json.JSONDecodeError:
                        args = {}
                else:
                    args = raw_args or {}

                log.info("tool_call name=%s args=%s", name, args)

                if name not in TOOL_REGISTRY:
                    result: Any = {"ok": False, "error": f"unknown tool: {name}"}
                elif is_destructive(name):
                    msg_to_user = queue_pending(state, name, args)
                    state.messages.append(
                        {
                            "role": "tool",
                            "name": name,
                            "content": json.dumps(
                                {"ok": False, "pending_confirmation": True}
                            ),
                        }
                    )
                    tool_trace.append(
                        {"name": name, "args": args, "result": "PENDING_CONFIRMATION"}
                    )
                    return {"reply": msg_to_user, "tool_trace": tool_trace, "sources": sources}
                else:
                    result = TOOL_REGISTRY[name](**args)

                tool_trace.append({"name": name, "args": args, "result": result})
                state.messages.append(
                    {
                        "role": "tool",
                        "name": name,
                        "content": json.dumps(result, default=str),
                    }
                )

        # MAX_TOOL_ROUNDS aşıldı.
        return {
            "reply": "[Hata] Model çok fazla tool turu kullandı, duruyorum.",
            "tool_trace": tool_trace,
            "sources": sources,
        }
