FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
# En el server web no hace falta Playwright (la ingesta corre aparte)
RUN pip install --no-cache-dir fastapi uvicorn pydantic pyyaml httpx litellm
COPY . .
# La base se arma en el build: el disco de Render/Cloud Run es efímero
RUN python -m codito.ingest.run --demo --fuente modo --offline
ENV PORT=8080
CMD ["sh", "-c", "uvicorn codito.api:app --host 0.0.0.0 --port ${PORT}"]
