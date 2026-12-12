# Skill Up: standard-library Python server plus static web app.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    APEXHIRE_DB=/app/data/apexhire.db

WORKDIR /app
COPY . .
RUN pip install --no-cache-dir -r requirements-runtime.txt
RUN mkdir -p /app/data && useradd --system --uid 10001 skillup && chown -R skillup /app/data
USER skillup

# Hosts such as Cloud Run and Render set PORT; server.py reads it.
EXPOSE 8080
CMD ["python", "server.py"]
