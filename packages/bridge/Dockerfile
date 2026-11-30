FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY bridge/ bridge/

EXPOSE 8030
CMD ["python", "-m", "bridge", "--host", "0.0.0.0"]
