FROM python:3.12-slim-trixie

WORKDIR /app

ENV TZ=America/Los_Angeles
ENV PYTHONDONTWRITEBYTECODE=1
ENV HOME=/tmp
ENV PIP_NO_CACHE_DIR=1
ENV PIP_ONLY_BINARY=:all:
ENV PIP_DISABLE_PIP_VERSION_CHECK=1
# Override in .env

RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends tzdata; \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/requirements.txt

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir --only-binary=:all: -r requirements.txt

RUN python -c "import PIL, numpy, scipy, pywt"

COPY README.md /app/
COPY src /app/src
COPY data /app/data

RUN addgroup --system app \
    && adduser --system --ingroup app app \
    && chown -R app:app /app

ENV PYTHONPATH=/app/src

USER app

CMD ["python", "-m", "discord_crypto_spam_destroyer.bot"]
