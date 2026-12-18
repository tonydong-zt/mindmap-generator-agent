ARG PYTHON_IMAGE=python:3.13-slim
FROM ${PYTHON_IMAGE}
ARG DEBIAN_MIRROR
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MINDMAP_DATA_DIR=/data
WORKDIR /app
RUN rm -f /etc/apt/sources.list.d/yarn.list \
    && if [ -n "$DEBIAN_MIRROR" ]; then \
        for source in /etc/apt/sources.list /etc/apt/sources.list.d/debian.sources; do \
            if [ -f "$source" ]; then \
                sed -i "s|http://deb.debian.org|$DEBIAN_MIRROR|g; s|http://security.debian.org|$DEBIAN_MIRROR|g" "$source"; \
            fi; \
        done; \
    fi \
    && apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng tesseract-ocr-chi-sim \
        libreoffice-impress-nogui libreoffice-writer-nogui fonts-crosextra-carlito fonts-wqy-zenhei \
    && rm -rf /var/lib/apt/lists/*
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/mindmap ./mindmap
CMD ["uvicorn", "mindmap.app:app", "--host", "0.0.0.0", "--port", "8000"]

