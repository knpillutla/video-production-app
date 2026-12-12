FROM python:3.12-slim AS dependencies
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
RUN groupadd --gid 10001 studio && useradd --uid 10001 --gid studio --create-home studio && mkdir -p /media && chown studio:studio /media
COPY backend/pyproject.toml backend/requirements.lock ./
RUN python -c "import subprocess,tomllib; subprocess.check_call(['pip','install','-c','requirements.lock',*tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']])"
RUN pip install --no-cache-dir edge-tts

FROM dependencies AS media_dependencies
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core fonts-noto-core && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir opencv-python-headless

FROM media_dependencies AS base
COPY backend/src ./src
RUN pip install --no-deps .
COPY backend/alembic.ini ./
COPY backend/migrations ./migrations
USER studio

FROM base AS api
EXPOSE 8000
CMD ["uvicorn", "musicstudio.api:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]

FROM base AS worker
CMD ["celery", "-A", "musicstudio.tasks:celery", "worker", "--loglevel=INFO", "--concurrency=1", "-Q", "generation"]

FROM worker AS test
USER root
RUN pip install -c requirements.lock '.[test]'
COPY backend/tests ./tests
USER studio
CMD ["pytest", "-q"]
