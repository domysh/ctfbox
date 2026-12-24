FROM oven/bun AS frontend

WORKDIR /app
COPY frontend/package.json frontend/bun.lock ./
RUN bun install --frozen-lockfile
COPY frontend/ .
RUN bun run build


FROM public.ecr.aws/docker/library/python:3.12-slim

WORKDIR /app
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/ .
COPY --from=frontend /app/dist /app/frontend

# One process: the limit on the failed logins is kept in memory.
CMD ["gunicorn", "--threads", "8", "--bind", "0.0.0.0:4040", "app:app"]
