# AWS NL Client

Doğal dil ile AWS'yi yöneten bir chat uygulaması. FastAPI + boto3 + Ollama (yerel LLM) + basit React UI.

## Özellikler

- **EC2**: instance listele, başlat, durdur (durdurma destructive → onay ister)
- **S3**: bucket listele, object listele, presigned URL üret, object sil (destructive → onay ister)
- **IAM**: kullanıcı/rol listele, kullanıcı policy'lerini göster (read-only)
- **Lambda**: fonksiyon listele, senkron invoke (response + log tail döner)
- **CloudWatch Logs**: Lambda log tail, pattern ile filtreli arama
- **Cost Explorer**: son N gün için servis bazında maliyet özeti ($)
- **Kendra**: index listele/describe, data source listele, Query/Retrieve API'leri
- **RAG modu**: UI toggle ile açılır; Kendra'dan retrieve → LLM context → kaynaklı cevap
- **Güvenlik katmanı**: destructive işlemler `pending` state'e girer, kullanıcı "evet/onayla" yazana kadar çalışmaz
- **Tool trace UI**: her LLM tool çağrısı frontend'de açılır detay olarak görünür
- **Yerel LLM**: Ollama ile sıfır API maliyeti
- **pytest + moto**: AWS'ye hiç bağlanmadan offline birim testleri
- **Docker compose**: tek komutla Ollama + app ayaklansın

## Mimari

```
user ──(chat)──► FastAPI /api/chat
                     │
                     ▼
                llm_client.py ──► Ollama (/api/chat, tools)
                     │ tool_calls
                     ▼
                safety.py (destructive? → pending)
                     │
                     ▼
                aws_tools.py (boto3)
                     │
                     ▼
                sonuç ──► LLM'e feed edilir ──► final cevap
```

## Kurulum

### 1. Ollama + model
```bash
# Ollama kur: https://ollama.com/download
ollama pull llama3.1:8b        # tool calling destekli
ollama serve                   # genelde sistem servisi olarak çalışır
```

> Alternatifler: `qwen2.5:7b`, `mistral-nemo`. Llama 3.2 3B hafif makinelerde çalışır.

### 2. AWS credentials
```bash
aws configure                  # veya ~/.aws/credentials hazırla
```

Önerilen: read-only bir IAM policy ile başlayıp sonra yazma izinlerini ekle. Minimum için
bu policy yeter:
```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Effect": "Allow", "Action": [
        "ec2:Describe*","ec2:StartInstances","ec2:StopInstances",
        "s3:List*","s3:GetObject","s3:DeleteObject",
        "iam:List*","iam:Get*",
        "lambda:ListFunctions","lambda:InvokeFunction","lambda:GetFunction",
        "logs:FilterLogEvents","logs:DescribeLogStreams","logs:GetLogEvents",
        "ce:GetCostAndUsage",
        "kendra:ListIndices","kendra:DescribeIndex","kendra:ListDataSources",
        "kendra:Query","kendra:Retrieve","kendra:StartDataSourceSyncJob"
      ], "Resource": "*" }
  ]
}
```

> Cost Explorer ilk kullanımdan önce AWS Console > Billing > Cost Explorer'dan
> etkinleştirilmelidir. Ayrıca CE API'si yalnızca `us-east-1`'de çalışır (kod otomatik
> oraya bağlanır). Her çağrı ≈$0.01.

### Kendra (opsiyonel)

Mimari ve kod Kendra'yı destekler ama varsayılan kurulumda **index açılmaz** çünkü
**Developer Edition ayda ~$810** sabit ücretlidir (30 gün free trial vardır).

Hazır bir index'in varsa:
1. IAM policy'sine Kendra izinlerini ekle (yukarıdaki JSON'da zaten var).
2. `.env` dosyasında `KENDRA_INDEX_ID` ve `KENDRA_REGION` doldur.
3. Konteyneri yeniden başlat: `docker compose up -d`.
4. **Tool'lar**: "Kendra index'lerimi listele", "abc-index'inde 'oauth' diye ara" vb.
5. **RAG modu**: UI'da üst sağdaki **📚 RAG modu** toggle'ını aç → soru sor → Kendra'dan
   getirilen passage'lar LLM'e context olarak verilir, cevabın altında **Kaynaklar**
   paneli açılır (her kaynak için title, URI, snippet ve confidence skoru).

Index yoksa: Kendra tool'ları çağrılırsa graceful hata döner; RAG modu kullanıcıyı
uyarır ve normal akış devam eder. Yani mimari "demo-ready", index açıldığında çalışır.

### 3. Python ortamı
```bash
cd aws-nl-client
python -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt
cp .env.example .env           # sonra düzenle
```

### 4. Çalıştır
```bash
cd backend
python main.py
# Tarayıcıdan http://localhost:8000 aç
```

## Örnek prompt'lar

- "Çalışan EC2 instance'larım neler?"
- "i-0abcd1234 numaralı instance'ı durdur" *(onay ister)*
- "my-logs bucket'ındaki dosyaları listele"
- "s3://my-logs/2024/error.log için 1 saatlik indirme linki üret"
- "IAM kullanıcı listesi ve her birinin policy'leri"
- "Lambda fonksiyonlarımı listele"
- "processOrders fonksiyonunu `{\"orderId\":42}` payload'u ile çalıştır"
- "processOrders son 30 dakikada ERROR içeren log atmış mı?"
- "Bu ay en çok para harcadığım 5 servisi göster"
- "Kendra index'lerimi listele"
- "developer-docs index'inde 'oauth refresh token nasıl çalışır' diye ara"
- (RAG modu açıkken) "Bizim ürünümüzde rate limit politikası nasıl?"

## Testler (pytest + moto)

```bash
pip install -r backend/requirements.txt
pytest                 # kök dizinden
```

`moto` AWS'ye hiç çağrı atmaz - her test bellekte bir "sahte AWS" ayaklandırır.
Yeni bir AWS tool'u eklediğinde `tests/test_<servis>.py` altında bir test yaz:

```python
from moto import mock_aws
import boto3

@mock_aws
def test_my_new_tool():
    # arrange: moto'da sahte kaynak yarat
    boto3.client("s3").create_bucket(Bucket="x", ...)
    # act: aws_tools'tan fonksiyonunu çağır
    import aws_tools
    r = aws_tools.my_new_tool(...)
    # assert
    assert r["ok"] is True
```

## Docker ile çalıştırma

```bash
# .env dosyasında AWS_ACCESS_KEY_ID vb. tanımla, sonra:
docker compose up -d
docker compose logs -f app        # app loglarını izle
# http://localhost:8000
```

İlk açılış Ollama imajını (~700 MB) + modeli (~4.7 GB llama3.1:8b için) indirir; biraz
sürer. `ollama_data` volume'unda saklanır, sonraki başlatmalarda anında açılır.

Durdurmak için:
```bash
docker compose down          # konteynerler gider, model volume'da kalır
docker compose down -v       # volume'ları da siler (modeli yeniden indirmek gerekir)
```

## Geliştirme notları

- `SESSIONS` dict şu an in-memory. Üretimde Redis veya SQLite kullan.
- Yeni servis eklemek için: `aws_tools.py`'ye fonksiyon yaz → `TOOL_SCHEMAS` ve
  `TOOL_REGISTRY`'ye ekle → destructive ise `DESTRUCTIVE_TOOLS`'a at.
- Tool calling'i olmayan modeller için `SYSTEM_PROMPT`'u JSON-şeması-zorlayan bir
  template'e çevirebilirsin, ama llama3.1/qwen2.5 ile gerek yok.
- Birim testler: `pytest` eklenmedi; aws_tools fonksiyonlarını `moto` ile mock'layıp
  test yazmak iyi bir sonraki adım.

## Güvenlik

- `.env` git'e **asla** commit edilmemelidir; `.gitignore` bunu zaten engelliyor.
- AWS access key'leri 90 günde bir rotate edin.
- Bu uygulamayı **yalnızca yerel makinede** çalıştırın; `0.0.0.0`'a açıp internete sermeyin.
- Auth katmanı yoktur; tek kullanıcılı yerel araç olarak tasarlandı.
- Bir credential leak'i şüpheniz varsa, AWS Console'dan ilgili access key'i hemen deactivate edin.

## Yol haritası

- [x] Lambda & CloudWatch Logs
- [x] Cost Explorer
- [x] pytest + moto
- [x] Dockerfile + docker-compose
- [x] Kendra tool'ları (list/describe/query/retrieve/sync)
- [x] RAG modu (UI toggle + kaynaklar paneli)
- [ ] Session store → Redis (şu an in-memory)
- [ ] Audit log: her tool_call'ı SQLite'a yaz
- [ ] Multi-profile: prod/staging hesapları arası switch
- [ ] GitHub Actions: push'ta otomatik pytest
