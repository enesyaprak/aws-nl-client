# -------- 1) base image --------
# python:3.12-slim = küçük boyutlu, Debian tabanlı resmi Python imajı.
FROM python:3.12-slim

# -------- 2) sistem paketleri --------
# boto3'ün ihtiyacı yok ama curl (healthcheck için) güzel olur.
RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

# -------- 3) çalışma dizini --------
WORKDIR /app

# -------- 4) önce requirements, sonra kod --------
# Bu sıralama "layer cache" için kritik: requirements değişmediği sürece
# pip install katmanı cache'lenip yeniden kullanılır, build hızlanır.
COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

# -------- 5) uygulama kodu --------
COPY backend ./backend
COPY frontend ./frontend

# -------- 6) network + runtime --------
ENV APP_HOST=0.0.0.0 APP_PORT=8000
EXPOSE 8000

# healthcheck: Ollama kurulu mu, /api/health 200 mı?
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD curl -f http://localhost:8000/api/health || exit 1

# Başlangıç komutu: uvicorn ile FastAPI'yi çalıştır.
WORKDIR /app/backend
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
