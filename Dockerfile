FROM python:3.14-slim-trixie
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 STARR_STATE=/state POLICY_DIR=/policies
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr-eng tesseract-ocr libglib2.0-0t64 libgomp1 ca-certificates \
 && useradd --create-home --uid 10001 officer && mkdir /state && chown officer /state
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && python -c "import cv2,pymupdf,rapidocr"
COPY app ./app
COPY scripts/backfill.py scripts/check_reader.py ./scripts/
USER officer
EXPOSE 8080
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8080","--no-access-log","--no-proxy-headers"]
