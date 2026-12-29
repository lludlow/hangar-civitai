FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HF_HOME=/tmp/hf HF_HUB_DISABLE_XET=1 HF_HUB_DISABLE_TELEMETRY=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --timeout 100 --no-cache-dir -r requirements.txt \
    && install -d -m 0700 -o 65532 -g 65532 /state /stage /run/civitai-keys
COPY *.py index.html LICENSE ./
USER 65532:65532
EXPOSE 8080
HEALTHCHECK --interval=30s --start-period=10s --timeout=5s CMD ["python","-c","import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health')"]
CMD ["python", "app.py"]
