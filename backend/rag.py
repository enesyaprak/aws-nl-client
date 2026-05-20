"""
RAG (Retrieval-Augmented Generation) modülü.

Akış:
  user_query
    -> KendraRetriever.retrieve(query)        # Kendra'dan top-K passage çek
    -> build_context(passages)                # LLM'e verilecek context bloğunu hazırla
    -> LLM(system_prompt + context + query)   # cevap + atıflar
    -> response + sources                     # frontend'e döner

Kendra index ID env var'ından (KENDRA_INDEX_ID) ya da request başında parametrik gelir.
Index yoksa retrieve() bir uyarı sözlüğü döner, RAG modu graceful olarak kapanır.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from aws_tools import kendra_retrieve

KENDRA_INDEX_ID = os.getenv("KENDRA_INDEX_ID", "")

# Demo modu: KENDRA_INDEX_ID="demo" iken gerçek Kendra'ya gitmek yerine
# sahte passage'lar döner. RAG akışını Kendra index'i açmadan test etmek için kullanılır.
DEMO_INDEX_SENTINEL = "demo"

_DEMO_PASSAGES: list[dict] = [
    {
        "Id": "demo-1",
        "DocumentTitle": "AWS S3 Bucket Politikası",
        "DocumentURI": "s3://corp-docs/policies/s3-bucket-policy.pdf",
        "Content": (
            "Amazon S3 bucket'ları için 'least privilege' (en az ayrıcalık) prensibi "
            "uygulanmalıdır. Her bucket'a yalnızca belirli IAM rolleri/kullanıcılar "
            "erişebilmeli. Public access varsayılan olarak kapalıdır. Encryption-at-rest "
            "tüm production bucket'lar için SSE-KMS ile zorunludur."
        ),
        "ScoreAttributes": {"ScoreConfidence": "VERY_HIGH"},
    },
    {
        "Id": "demo-2",
        "DocumentTitle": "IAM Best Practices (Internal)",
        "DocumentURI": "https://docs.corp.local/aws/iam-guide.md",
        "Content": (
            "IAM kullanıcıları için MFA zorunludur. Access key'ler 90 günde bir rotate "
            "edilmelidir. Root hesabıyla günlük işlem yapılmaz; yalnızca billing ve "
            "hesap kapama gibi sınırlı işler için kullanılır. Tüm rol-bazlı erişimlerde "
            "trust policy minimum yetki ile tanımlanır."
        ),
        "ScoreAttributes": {"ScoreConfidence": "HIGH"},
    },
    {
        "Id": "demo-3",
        "DocumentTitle": "Rate Limit Politikası v2",
        "DocumentURI": "https://wiki.corp.local/api/rate-limit",
        "Content": (
            "Public API'larımızda kullanıcı başına saatlik 1000 istek limiti vardır. "
            "Sınır aşıldığında HTTP 429 Too Many Requests döner. Premium hesaplar için "
            "limit saatlik 10.000'e çıkar. Sliding window algoritması Redis üzerinde "
            "tutulur, TTL 1 saattir."
        ),
        "ScoreAttributes": {"ScoreConfidence": "HIGH"},
    },
    {
        "Id": "demo-4",
        "DocumentTitle": "EC2 Cost Optimization Guide",
        "DocumentURI": "s3://corp-docs/finops/ec2-optimization.pdf",
        "Content": (
            "EC2 maliyetini düşürmek için: (1) Reserved Instance veya Savings Plan "
            "kullanın - %40-72'ye varan tasarruf sağlar. (2) Idle instance'ları "
            "Auto Scaling ile kapatın. (3) Üretim dışı ortamları gece otomatik durdurun. "
            "(4) Spot Instances batch işler için %90'a varan indirim sunar."
        ),
        "ScoreAttributes": {"ScoreConfidence": "MEDIUM"},
    },
]


@dataclass
class Passage:
    """Tek bir retrieve sonucu - LLM context'ine girer, frontend'e atıf olarak da gönderilir."""
    id: str
    title: str
    uri: str
    content: str
    confidence: str  # VERY_HIGH | HIGH | MEDIUM | LOW | NOT_AVAILABLE


@dataclass
class RetrievalResult:
    passages: list[Passage]
    error: str | None = None

    @property
    def is_empty(self) -> bool:
        return not self.passages

    @property
    def is_error(self) -> bool:
        return self.error is not None


def _demo_retrieve(query_text: str, top_k: int) -> RetrievalResult:
    """
    Demo modu: query_text'te geçen kelimelere göre en alakalı 2-3 passage'ı dön.
    Basit substring matching; gerçek Kendra ML ranking değil ama akışı göstermeye yeter.
    """
    q = query_text.lower()
    scored: list[tuple[int, dict]] = []
    for p in _DEMO_PASSAGES:
        text = (p["DocumentTitle"] + " " + p["Content"]).lower()
        # ortak kelime sayısı = skor
        score = sum(1 for w in q.split() if len(w) > 3 and w in text)
        scored.append((score, p))
    scored.sort(key=lambda t: t[0], reverse=True)
    selected = [p for s, p in scored if s > 0][:top_k]
    # Hiçbir match yoksa en azından ilk passage'ı dön (demo niyetine)
    if not selected:
        selected = _DEMO_PASSAGES[:1]

    passages = [
        Passage(
            id=p["Id"],
            title=p["DocumentTitle"],
            uri=p["DocumentURI"],
            content=p["Content"],
            confidence=p["ScoreAttributes"]["ScoreConfidence"],
        )
        for p in selected
    ]
    return RetrievalResult(passages=passages)


def retrieve(query_text: str, index_id: str | None = None, top_k: int = 5) -> RetrievalResult:
    """
    Kendra'dan ilgili passage'ları çek. Index yoksa ya da çağrı başarısızsa
    error alanı dolu döner; çağıran taraf RAG'i atlayıp normal akışa devam edebilir.

    Özel davranış: index_id == "demo" ise gerçek Kendra'ya gitmez, sahte passage'lar döner.
    """
    iid = index_id or KENDRA_INDEX_ID
    if not iid:
        return RetrievalResult(passages=[], error="KENDRA_INDEX_ID tanımlı değil (.env'de ayarla).")

    if iid == DEMO_INDEX_SENTINEL:
        return _demo_retrieve(query_text, top_k)

    result = kendra_retrieve(index_id=iid, query_text=query_text, top_k=top_k)
    if not result.get("ok"):
        return RetrievalResult(passages=[], error=result.get("error", "Kendra retrieve hatası"))

    data = result.get("data", {})
    passages = [
        Passage(
            id=p.get("Id") or "",
            title=p.get("DocumentTitle") or "Untitled",
            uri=p.get("DocumentURI") or "",
            content=p.get("Content") or "",
            confidence=p.get("ScoreConfidence") or "NOT_AVAILABLE",
        )
        for p in data.get("Passages", [])
    ]
    return RetrievalResult(passages=passages)


def build_context_block(passages: list[Passage], max_chars: int = 8000) -> str:
    """
    LLM'in system prompt'una eklenecek context bloğunu hazırla.
    Her passage [1], [2], ... ile etiketlenir; LLM'den bu numaralarla atıf yapması beklenir.
    """
    if not passages:
        return ""

    chunks: list[str] = ["=== KAYNAK DOKÜMANLAR ==="]
    total = 0
    for i, p in enumerate(passages, start=1):
        chunk = f"[{i}] {p.title}\nURI: {p.uri}\nİçerik: {p.content}\n"
        if total + len(chunk) > max_chars:
            chunks.append(f"... (alıntı {i} ve sonrası context'e sığmadı)")
            break
        chunks.append(chunk)
        total += len(chunk)
    chunks.append("=== KAYNAK SONU ===")
    chunks.append(
        "Bu dokümanları temel alarak cevap ver. Bilgi vermek için [1], [2] gibi atıflar kullan. "
        "Dokümanlarda bilgi yoksa 'kaynaklarda bu bilgi yok' de, uydurma."
    )
    return "\n".join(chunks)
