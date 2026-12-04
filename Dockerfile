# Web (Render / Cloud Run). No incluye Playwright: el crawl corre aparte.
FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir fastapi uvicorn pydantic pyyaml httpx litellm pypdf
COPY . .
# La base se arma en el build desde data/promos.json (lo actualiza el crawler).
# CODITO_DEMO=1 suma los datos sintéticos para mostrar el producto completo.
ARG CODITO_DEMO=1
RUN python -m codito.ingest.run --importar data/promos.json $( [ "$CODITO_DEMO" = "1" ] && echo --demo )
ENV PORT=8080
CMD ["sh", "-c", "uvicorn codito.api:app --host 0.0.0.0 --port ${PORT}"]
