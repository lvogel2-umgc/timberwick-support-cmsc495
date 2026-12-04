# Author: Jacob Wills-Brennan
# Production image for Timberwick Support: one process serves the API and the web UI.
#   docker build -t timberwick-support .
#   docker run -p 8000:8000 --env-file .env timberwick-support

FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first, so code changes do not reinstall them.
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY alembic.ini ./
COPY migrations ./migrations
COPY data ./data
COPY app ./app

# Run as an unprivileged user. /app/var holds the SQLite file when no DATABASE_URL is set.
RUN useradd --create-home --uid 10001 timberwick \
    && mkdir -p /app/var \
    && chown -R timberwick:timberwick /app/var
USER timberwick

ENV DATABASE_URL=sqlite:////app/var/support.db
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"

CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
