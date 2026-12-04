"""Hace preguntas reales al chat (con LLM si hay keys) sobre data/promos.json e imprime las respuestas.
python tools/smoke_chat.py  -> markdown para revisar a ojo (lo usa el workflow 'eval')."""
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from codito import chat  # noqa: E402
from codito.schema import Perfil, Promo  # noqa: E402

promos = [Promo.model_validate({k: v for k, v in p.items() if not k.startswith("_")})
          for p in json.loads((ROOT / "data" / "promos.json").read_text())["promos"]]
perfil = Perfil.model_validate({
    "instrumentos": [{"emisor": "galicia", "red": "visa", "tipo": "credito"},
                     {"emisor": "naranjax", "red": "visa", "tipo": "credito"}],
    "billeteras": ["modo", "mercadopago"], "membresias": ["clarin365", "sportclub", "osde"]})
PREGUNTAS = [
    "Voy a Coto el miércoles, gasto 100 mil, ¿con qué pago?",
    "mc donalds 15000",
    "¿qué descuentos tengo con SportClub?",
    "¿y con OSDE?",
    "quiero ir al cine el sábado",
    "cargo nafta en YPF, 40 lucas",
    "¿dónde conviene hacer el súper hoy?",
    "Megatone, una heladera de 900 mil",
]
print(f"## Smoke del chat ({'LLM' if chat.hay_llm() else 'reglas'}) · {len(promos)} promos\n")
for q in PREGUNTAS:
    try:
        r = chat.responder([{"role": "user", "content": q}], promos, perfil, date.today())
        print(f"**{q}**  \n_herramientas: {[h['nombre'] + ' ' + json.dumps(h['args'], ensure_ascii=False) for h in r['herramientas']]}_\n")
        print(r["respuesta"].strip() + "\n\n---\n")
    except Exception as e:
        print(f"**{q}** → ERROR {e}\n\n---\n")
