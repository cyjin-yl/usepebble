FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt ./
RUN apt-get update \
    && apt-get install -y --no-install-recommends libstdc++6 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements.txt
COPY webrtc.py ./
USER 65532:65532
EXPOSE 8040/tcp
ENTRYPOINT ["python", "-u", "webrtc.py"]
