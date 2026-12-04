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
  ultima_vez TEXT NOT NULL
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
    return hashlib.sha256(p.model_dump_json().encode()).hexdigest()[:16]


def upsert_fuente(con: sqlite3.Connection, fuente: str, promos: Iterable[Promo]) -> dict[str, int]:
    """Reemplaza el snapshot de una fuente. Lo que no vino se marca inactivo."""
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
            con.execute("INSERT INTO promos VALUES (?,?,?,?,?,?,?,1,?,?)",
                        (p.id, fuente, p.comercio, p.rubro.value, str(p.vigencia_hasta or ""), p.model_dump_json(), h, ahora, ahora))
        else:
            if previos[p.id] != h:
                stats["cambios"] += 1
            con.execute("UPDATE promos SET payload=?, hash=?, ultima_vez=?, comercio=?, rubro=?, vigencia_hasta=? WHERE id=?",
                        (p.model_dump_json(), h, ahora, p.comercio, p.rubro.value, str(p.vigencia_hasta or ""), p.id))
    bajas = set(previos) - vistos
    for pid in bajas:
        con.execute("UPDATE promos SET activa=0, ultima_vez=? WHERE id=?", (ahora, pid))
    stats["bajas"] = len(bajas)
    con.commit()
    return stats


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
