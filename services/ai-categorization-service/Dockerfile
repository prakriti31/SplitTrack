# syntax=docker/dockerfile:1.7
FROM python:3.12-slim AS builder
WORKDIR /build
COPY services/ai-categorization-service/requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

FROM python:3.12-slim
RUN addgroup --system app && adduser --system --group app
WORKDIR /app
COPY --from=builder /install /usr/local
COPY services/ai-categorization-service/app ./app
COPY shared ./shared
ENV PYTHONPATH=/app PYTHONUNBUFFERED=1
USER app
EXPOSE 8004
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request,sys; urllib.request.urlopen('http://localhost:8004/health').read(); sys.exit(0)" || exit 1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8004"]
