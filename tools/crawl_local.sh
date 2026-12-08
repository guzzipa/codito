#!/usr/bin/env bash
# Crawl local: hace lo mismo que .github/workflows/crawl.yml pero en tu máquina (0 minutos de Actions).
#
#   tools/crawl_local.sh                 # fuentes que tocan hoy (diarias; semanales los lunes; mensuales el 1)
#   tools/crawl_local.sh --todas         # todas las P0
#   tools/crawl_local.sh --fuente bbva   # una sola
#   tools/crawl_local.sh --sin-push      # combina y deja el commit hecho, sin subir
#
# Las API keys se leen de .env (no se sube al repo). Al final hace commit + push de data/promos.json
# y Render redeploya solo, igual que con GitHub.
set -euo pipefail
cd "$(dirname "$0")/.."

PRIORIDAD=P0; MODO=hoy; FUENTE=""; PUSH=1; PARALELO="${CODITO_PARALELO:-3}"
while [ $# -gt 0 ]; do
  case "$1" in
    --todas) MODO=todas ;;
    --fuente) FUENTE="$2"; shift ;;
    --prioridad) PRIORIDAD="$2"; shift ;;
    --sin-push) PUSH=0 ;;
    -h|--help) sed -n 2,10p "$0"; exit 0 ;;
    *) echo "opción desconocida: $1"; exit 2 ;;
  esac; shift
done

# 1) entorno: venv propio + dependencias + chromium (solo la primera vez tarda)
if [ ! -d .venv ]; then python3 -m venv .venv; fi
# shellcheck disable=SC1091
source .venv/bin/activate
if [ ! -f .venv/.instalado ] || [ requirements.txt -nt .venv/.instalado ]; then
  pip install -q -r requirements.txt && python -m playwright install chromium && touch .venv/.instalado
fi
if [ -f .env ]; then set -a; source .env; set +a; else echo "Ojo: no hay .env (copiá .env.example y poné tus keys)"; fi
export PYTHONUNBUFFERED=1
# GitHub Models (gratis) como respaldo cuando se agota la cuota de Gemini: usa tu sesión de gh si no hay token en .env
if [ -z "${GITHUB_TOKEN:-}" ] && command -v gh >/dev/null 2>&1; then export GITHUB_TOKEN="$(gh auth token 2>/dev/null || true)"; fi
export CODITO_PAUSA_LLM="${CODITO_PAUSA_LLM:-2}" CODITO_PRESUPUESTO_SEG="${CODITO_PRESUPUESTO_SEG:-1500}"

# 2) traer lo último (otro crawl o cambios de código)
if [ "$PUSH" = 1 ]; then git pull -q --rebase --autostash; fi

# 3) qué fuentes correr
if [ -n "$FUENTE" ]; then FUENTES="$FUENTE"
else
  FLAG=""; [ "$MODO" = hoy ] && FLAG="--segun-frecuencia"
  FUENTES=$(python -m codito.ingest.run --listar-ids --prioridad "$PRIORIDAD" $FLAG | python -c 'import json,sys; print(" ".join(json.load(sys.stdin)))')
fi
echo "Fuentes: $FUENTES"

# 4) crawl en paralelo (de a $PARALELO, para no saturar los free tiers de LLM); cada una deja su parte
rm -rf partes logs_crawl && mkdir -p partes logs_crawl
printf '%s\n' $FUENTES | xargs -P "$PARALELO" -I{} sh -c \
  'python -m codito.ingest.run --fuente {} --parte partes/{}.json > logs_crawl/{}.log 2>&1 && echo "  ✓ {}" || echo "  ✗ {} (ver logs_crawl/{}.log)"'

# 5) combinar con las mismas guardas que en GitHub, tests y alertas
python -m codito.ingest.run --importar data/promos.json --combinar partes --exportar data/promos.json \
  --reporte reporte.md --historial data/historial_crawl.json --falla-si-todas-fallan
python tools/auditoria.py >> reporte.md 2>/dev/null || true
pytest -q
python tools/alertas.py --partes partes --promos data/promos.json || echo "Hubo alertas (ver arriba)"
cat reporte.md | head -40

# 6) commit (+ push) solo de datos
git add data/promos.json data/cache data/alertas_estado.json data/historial_crawl.json 2>/dev/null || true
if git diff --cached --quiet; then echo "Sin cambios en los datos"; exit 0; fi
git commit -qm "datos: crawl local $(date +%F)"
if [ "$PUSH" = 1 ]; then
  git pull -q --rebase -X theirs || { git rebase --abort; git pull -q --no-rebase -X ours; }
  git push -q && echo "Listo: subido, Render redeploya en unos minutos."
fi
