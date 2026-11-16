FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt requirements-media.txt ./
# The Docker image is where audio/video runs: the hosted free tier installs only
# requirements.txt and reports those modalities as unavailable via /meta/capabilities.
RUN pip install --no-cache-dir -r requirements.txt -r requirements-media.txt
COPY . .

ENV PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]