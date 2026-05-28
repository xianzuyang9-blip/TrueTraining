FROM python:3.12-slim

WORKDIR /app

# System deps for psycopg2/asyncpg native extensions
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY services/pipeline-orchestrator/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy shared library
COPY shared/ /app/shared/

# Copy service source
COPY services/pipeline-orchestrator/ /app/

EXPOSE ${SERVICE_PORT:-8011}

CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${SERVICE_PORT:-8011} --reload"]
