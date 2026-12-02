FROM node:22-alpine AS frontend
WORKDIR /app
COPY dashboard/frontend/package.json dashboard/frontend/package-lock.json ./
RUN npm ci
COPY dashboard/frontend/ ./
RUN npm run build

FROM python:3.12-slim
ARG TARGETARCH=amd64
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
  && curl -fsSL -o /usr/local/bin/kubectl https://dl.k8s.io/release/v1.31.0/bin/linux/${TARGETARCH}/kubectl \
  && chmod +x /usr/local/bin/kubectl \
  && rm -rf /var/lib/apt/lists/*
COPY dashboard/backend/requirements.txt dashboard/backend/requirements.lock /app/dashboard/backend/
RUN pip install --no-cache-dir -c /app/dashboard/backend/requirements.lock -r /app/dashboard/backend/requirements.txt
COPY dashboard /app/dashboard
COPY incident-detection /app/incident-detection
COPY --from=frontend /app/dist /app/dashboard/frontend/dist
ENV PYTHONPATH=/app:/app/incident-detection
RUN useradd --uid 10001 --create-home causa
USER causa
EXPOSE 8090
CMD ["uvicorn", "dashboard.backend.main:app", "--host", "0.0.0.0", "--port", "8090"]
