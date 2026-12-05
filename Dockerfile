FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PRILAVOK_ENV_FILE=
COPY requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock
COPY app ./app
COPY scripts ./scripts
COPY demo_feeds ./demo_feeds
RUN useradd --system prilavok && mkdir -p data docs/results docs/screens voice_assets     && chown prilavok data docs/results docs/screens voice_assets
USER prilavok
EXPOSE 18990
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3     CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:18990/readyz', timeout=4).status == 200 else 1)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "18990", "--proxy-headers", "--no-access-log", "--timeout-graceful-shutdown", "20"]
