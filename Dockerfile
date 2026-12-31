FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml README.md alembic.ini ./
COPY astrodaily ./astrodaily
COPY alembic ./alembic
# pyswisseph has no prebuilt wheel for this platform, so it compiles from source: a C and C++ compiler are needed
# at build time only and is removed again to keep the image small.
RUN apt-get update \
 && apt-get install -y --no-install-recommends g++ libc6-dev \
 && pip install --no-cache-dir . \
 && apt-get purge -y --auto-remove g++ libc6-dev \
 && rm -rf /var/lib/apt/lists/*
ENV PORT=8000
# Apply database migrations when DATABASE_URL is set (if that fails the container stops, so new code never runs on an old
# schema), load the Sounds library from SOUNDS_IMPORT_URL when both are set
# (a failure there is only logged: the API still starts), then start the API.
CMD ["sh", "-c", "if [ -n \"$DATABASE_URL\" ]; then alembic upgrade head || exit 1; if [ -n \"$SOUNDS_IMPORT_URL\" ]; then python -m astrodaily.tools.import_sounds \"$SOUNDS_IMPORT_URL\" || echo 'sounds import failed'; fi; fi; exec uvicorn astrodaily.main:app --host 0.0.0.0 --port ${PORT}"]
