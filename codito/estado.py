"""Tablero de control del crawl (/estado): qué corrió, si corrió bien y si los números se ven raros.

Lee data/historial_crawl.json (cada corrida, de GitHub o local, suma una entrada) y compara las promos
de cada fuente contra su mediana de las corridas anteriores.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

import yaml

RAIZ = Path(__file__).resolve().parent.parent
HISTORIAL = RAIZ / "data" / "historial_crawl.json"
VENTANA = 7          # corridas previas contra las que se compara
CAIDA_ALERTA = 0.20  # cae más de 20% vs. la mediana -> amarillo
CAIDA_CRITICA = 0.50  # cae más de 50% (o queda en 0) -> rojo
HORAS_VIEJA = {"diaria": 36, "semanal": 8 * 24, "mensual": 32 * 24}


def _fuentes() -> list[dict]:
    d = yaml.safe_load((RAIZ / "sources.yaml").read_text(encoding="utf-8"))
    return d["fuentes"] if isinstance(d, dict) else d


def _horas(desde: str | None, ahora: datetime) -> float | None:
    if not desde:
        return None
    return (ahora - datetime.fromisoformat(desde)).total_seconds() / 3600


def analizar(hist: list[dict] | None = None, ahora: datetime | None = None) -> dict:
    hist = hist if hist is not None else (json.loads(HISTORIAL.read_text(encoding="utf-8")) if HISTORIAL.exists() else [])
    ahora = ahora or datetime.now(timezone.utc)
    fuentes = []
    for f in _fuentes():
        fid = f["id"]
        serie = [(h["fecha"], (h.get("publicadas") or {}).get(fid, 0)) for h in hist]
        corridas = [(h["fecha"], h["fuentes"][fid], h.get("origen")) for h in hist if fid in h.get("fuentes", {})]
        ultima = corridas[-1] if corridas else None
        ult_ok = next((c for c in reversed(corridas) if c[1].get("estado") in ("ok", "sin cambios")), None)
        actual = serie[-1][1] if serie else 0
        previas = [n for _, n in serie[:-1] if n > 0][-VENTANA:]
        ref = median(previas) if previas else None
        variacion = (actual - ref) / ref if ref else None
        fallas_seguidas = 0
        for _, c, _o in reversed(corridas):
            if c.get("estado") in ("ok", "sin cambios"):
                break
            fallas_seguidas += 1
        horas_ok = _horas(ult_ok[0], ahora) if ult_ok else None
        motivos, nivel = [], "ok"

        def subir(n: str, motivo: str):
            nonlocal nivel
            motivos.append(motivo)
            if n == "critico" or (n == "alerta" and nivel == "ok"):
                nivel = n
        if f.get("prioridad") == "P0":
            if actual == 0:
                subir("critico", "0 promos publicadas")
            elif variacion is not None and variacion <= -CAIDA_CRITICA:
                subir("critico", f"cayó {abs(variacion):.0%} vs. la mediana")
            elif variacion is not None and variacion <= -CAIDA_ALERTA:
                subir("alerta", f"cayó {abs(variacion):.0%} vs. la mediana")
            if fallas_seguidas >= 3:
                subir("critico", f"{fallas_seguidas} corridas seguidas sin datos nuevos")
            elif fallas_seguidas:
                subir("alerta", "la última corrida falló (se conservaron los datos previos)")
            limite = HORAS_VIEJA.get(f.get("frecuencia", "diaria"), 36)
            if horas_ok is None or horas_ok > limite:
                subir("alerta", "sin una corrida OK reciente" if horas_ok is None
                      else f"último OK hace {horas_ok / 24:.1f} días")
            if variacion is not None and variacion >= 1 and ref and ref >= 5:
                subir("alerta", f"subió {variacion:.0%}: revisar duplicados o datos raros")
        else:
            nivel = "inactiva" if actual == 0 else "ok"
        fuentes.append({
            "id": fid, "nombre": f.get("nombre", fid), "tipo": f.get("tipo"), "prioridad": f.get("prioridad"),
            "frecuencia": f.get("frecuencia", "diaria"), "metodo": f.get("metodo"),
            "publicadas": actual, "referencia": ref, "variacion": variacion,
            "ultima": {"fecha": ultima[0], "origen": ultima[2], **ultima[1]} if ultima else None,
            "ultimo_ok": ult_ok[0] if ult_ok else None, "fallas_seguidas": fallas_seguidas,
            "nivel": nivel, "motivos": motivos, "serie": [n for _, n in serie[-30:]],
        })
    orden = {"critico": 0, "alerta": 1, "ok": 2, "inactiva": 3}
    fuentes.sort(key=lambda x: (orden[x["nivel"]], x["prioridad"] or "P9", -x["publicadas"]))
    corridas = [{
        "fecha": h["fecha"], "origen": h.get("origen"), "total": h.get("total"), "reconstruido": h.get("reconstruido", False),
        "ok": sum(1 for c in h["fuentes"].values() if c.get("estado") == "ok"),
        "conservadas": sum(1 for c in h["fuentes"].values() if c.get("estado") == "conservada"),
        "errores": sum(1 for c in h["fuentes"].values() if c.get("estado") == "error"),
        "corridas": len(h["fuentes"]),
    } for h in hist[-40:]][::-1]
    totales = [h.get("total", 0) for h in hist]
    ref_total = median(totales[-VENTANA - 1:-1]) if len(totales) > 1 else None
    return {
        "generado": ahora.isoformat(timespec="seconds"),
        "resumen": {
            "corridas": len(hist), "ultima": hist[-1]["fecha"] if hist else None,
            "total": totales[-1] if totales else 0, "referencia_total": ref_total,
            "criticas": sum(f["nivel"] == "critico" for f in fuentes),
            "alertas": sum(f["nivel"] == "alerta" for f in fuentes),
            "ok": sum(f["nivel"] == "ok" for f in fuentes),
        },
        "totales": totales[-60:], "fuentes": fuentes, "corridas": corridas,
    }
