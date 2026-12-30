FROM python:3.11-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements.txt \
    && python -m playwright install --with-deps chromium

COPY monitor.py web_dashboard.py banner.jpg ./

EXPOSE 8080
CMD ["sh", "-c", "python monitor.py & exec python web_dashboard.py"]
