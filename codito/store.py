"""Persistencia. SQLite para desarrollo; el mismo modelo corre en Postgres
(ver sql/schema.sql). Guardamos el payload canónico como JSON + columnas
indexables, y llevamos historia para detectar altas/bajas/cambios.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from .schema import Promo

# Una promo se da de baja recién cuando falta en GRACIA corridas seguidas: el extractor LLM
# no siempre devuelve exactamente lo mismo de una página que no cambió.
GRACIA = int(os.environ.get("CODITO_GRACIA", "2"))

DB_PATH = Path(os.environ.get("CODITO_DB", Path(__file__).resolve().parent.parent / "data" / "codito.db"))

DDL = """
CREATE TABLE IF NOT EXISTS promos (
  id TEXT PRIMARY KEY,
  fuente TEXT NOT NULL,
  comercio TEXT NOT NULL,
  rubro TEXT NOT NULL,
  vigencia_hasta TEXT,
  payload TEXT NOT NULL,
  hash TEXT NOT NULL,
  activa INTEGER NOT NULL DEFAULT 1,
  primera_vez TEXT NOT NULL,
  ultima_vez TEXT NOT NULL,
  faltas INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_promos_comercio ON promos(comercio);
CREATE INDEX IF NOT EXISTS ix_promos_rubro ON promos(rubro);
CREATE TABLE IF NOT EXISTS corridas (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  fuente TEXT NOT NULL,
  inicio TEXT NOT NULL,
  fin TEXT,
  ok INTEGER,
  altas INTEGER DEFAULT 0, cambios INTEGER DEFAULT 0, bajas INTEGER DEFAULT 0,
  error TEXT
);
"""


def connect(path: Path | str = DB_PATH) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path))
    con.executescript(DDL)
    return con


def _hash(p: Promo) -> str:
    # "visto" cambia todos los días: no cuenta como cambio de la promo
    return hashlib.sha256(p.model_dump_json(exclude={"visto"}).encode()).hexdigest()[:16]


def upsert_fuente(con: sqlite3.Connection, fuente: str, promos: Iterable[Promo],
                  faltas_previas: dict[str, int] | None = None, gracia: int | None = None) -> dict[str, int]:
    """Actualiza el snapshot de una fuente. Lo que no vino suma una 'falta'; se da de baja
    al llegar a `gracia` faltas seguidas (gracia=1: baja inmediata, se usa al importar)."""
    gracia = GRACIA if gracia is None else gracia
    ahora = datetime.now(timezone.utc).isoformat()
    previos = {r[0]: r[1] for r in con.execute("SELECT id, hash FROM promos WHERE fuente=? AND activa=1", (fuente,))}
    vistos, stats = set(), {"altas": 0, "cambios": 0, "bajas": 0}
    for p in promos:
        h = _hash(p)
        vistos.add(p.id)
        if p.id not in previos:
            existe = con.execute("SELECT 1 FROM promos WHERE id=?", (p.id,)).fetchone()
            stats["altas"] += 1
            if existe:
                con.execute("UPDATE promos SET payload=?, hash=?, activa=1, ultima_vez=?, comercio=?, rubro=?, vigencia_hasta=? WHERE id=?",
                            (p.model_dump_json(), h, ahora, p.comercio, p.rubro.value, str(p.vigencia_hasta or ""), p.id))
                continue
            con.execute("INSERT INTO promos VALUES (?,?,?,?,?,?,?,1,?,?,?)",
                        (p.id, fuente, p.comercio, p.rubro.value, str(p.vigencia_hasta or ""), p.model_dump_json(), h, ahora, ahora,
                         (faltas_previas or {}).get(p.id, 0)))
        else:
            if previos[p.id] != h:
                stats["cambios"] += 1
            con.execute("UPDATE promos SET payload=?, hash=?, ultima_vez=?, comercio=?, rubro=?, vigencia_hasta=?, faltas=0 WHERE id=?",
                        (p.model_dump_json(), h, ahora, p.comercio, p.rubro.value, str(p.vigencia_hasta or ""), p.id))
    ausentes = set(previos) - vistos
    bajas = 0
    for pid in ausentes:
        (f,) = con.execute("SELECT faltas FROM promos WHERE id=?", (pid,)).fetchone()
        if f + 1 >= gracia:
            con.execute("UPDATE promos SET activa=0, faltas=?, ultima_vez=? WHERE id=?", (f + 1, ahora, pid))
            bajas += 1
        else:
            con.execute("UPDATE promos SET faltas=? WHERE id=?", (f + 1, pid))
    stats["bajas"] = bajas
    stats["en_gracia"] = len(ausentes) - bajas
    con.commit()
    return stats


def cargar_fuente(con: sqlite3.Connection, fuente: str) -> list[str]:
    return [r[0] for r in con.execute("SELECT id FROM promos WHERE fuente=? AND activa=1", (fuente,))]


def faltas(con: sqlite3.Connection) -> dict[str, int]:
    return dict(con.execute("SELECT id, faltas FROM promos WHERE activa=1 AND faltas>0").fetchall())


def cargar(con: sqlite3.Connection, incluir_demo: bool = True) -> list[Promo]:
    out = []
    for (payload,) in con.execute("SELECT payload FROM promos WHERE activa=1"):
        p = Promo.model_validate(json.loads(payload))
        if p.demo and not incluir_demo:
            continue
        out.append(p)
    return out


def registrar_corrida(con, fuente: str, inicio: str, ok: bool, stats: dict | None = None, error: str | None = None):
    stats = stats or {}
    con.execute("INSERT INTO corridas (fuente, inicio, fin, ok, altas, cambios, bajas, error) VALUES (?,?,?,?,?,?,?,?)",
                (fuente, inicio, datetime.now(timezone.utc).isoformat(), int(ok),
                 stats.get("altas", 0), stats.get("cambios", 0), stats.get("bajas", 0), error))
    con.commit()
