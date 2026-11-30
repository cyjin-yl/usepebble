FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -r -u 10001 airkvm
COPY airkvm_webhook ./airkvm_webhook
USER airkvm
EXPOSE 8031
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s CMD python -c 'import urllib.request; urllib.request.urlopen("http://127.0.0.1:8031/healthz", timeout=2).close()'
CMD ["uvicorn", "airkvm_webhook.app:app", "--host", "0.0.0.0", "--port", "8031", "--ws-max-size", "8192"]
