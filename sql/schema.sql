-- Esquema Postgres para producción (Supabase / Cloud SQL / AlloyDB).
-- En dev se usa SQLite (codito/store.py) con la misma forma.

CREATE TABLE IF NOT EXISTS fuentes (
  id            TEXT PRIMARY KEY,
  nombre        TEXT NOT NULL,
  tipo          TEXT NOT NULL CHECK (tipo IN ('banco','billetera','club','gobierno','comercio')),
  prioridad     TEXT NOT NULL,
  metodo        TEXT NOT NULL,
  url           TEXT NOT NULL,
  frecuencia    TEXT NOT NULL DEFAULT 'diaria',
  activa        BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS promos (
  id               TEXT PRIMARY KEY,                  -- <fuente>:<slug>
  fuente           TEXT NOT NULL REFERENCES fuentes(id),
  titulo           TEXT NOT NULL,
  comercio         TEXT NOT NULL,
  comercio_norm    TEXT NOT NULL,                     -- minúsculas sin acentos
  rubro            TEXT NOT NULL,
  tipo             TEXT NOT NULL,
  porcentaje       NUMERIC(5,2),
  cuotas_sin_interes SMALLINT,
  dias             SMALLINT[] NOT NULL DEFAULT '{}',  -- 0=lun..6=dom; vacío = todos
  vigencia_desde   DATE,
  vigencia_hasta   DATE,
  tope_monto       NUMERIC(14,2),
  tope_periodo     TEXT,
  compra_minima    NUMERIC(14,2),
  emisores         TEXT[] NOT NULL DEFAULT '{}',
  redes            TEXT[] NOT NULL DEFAULT '{}',
  tipos_tarjeta    TEXT[] NOT NULL DEFAULT '{}',
  billeteras       TEXT[] NOT NULL DEFAULT '{}',
  membresias       TEXT[] NOT NULL DEFAULT '{}',
  segmentos        TEXT[] NOT NULL DEFAULT '{}',
  canales          TEXT[] NOT NULL DEFAULT '{}',
  zonas            TEXT[] NOT NULL DEFAULT '{}',
  acumulable       BOOLEAN,
  url              TEXT,
  condiciones      TEXT,
  verificada       BOOLEAN NOT NULL DEFAULT FALSE,
  payload          JSONB NOT NULL,                    -- Promo canónica completa
  hash             TEXT NOT NULL,
  activa           BOOLEAN NOT NULL DEFAULT TRUE,
  primera_vez      TIMESTAMPTZ NOT NULL DEFAULT now(),
  ultima_vez       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_promos_comercio ON promos (comercio_norm) WHERE activa;
CREATE INDEX IF NOT EXISTS ix_promos_rubro    ON promos (rubro) WHERE activa;
CREATE INDEX IF NOT EXISTS ix_promos_emisores ON promos USING GIN (emisores);
CREATE INDEX IF NOT EXISTS ix_promos_membresias ON promos USING GIN (membresias);

-- Historia de cambios: base para alertas ("volvió el 30% en Coto") y para el producto B2B.
CREATE TABLE IF NOT EXISTS promos_historia (
  promo_id   TEXT NOT NULL,
  cambio     TEXT NOT NULL CHECK (cambio IN ('alta','cambio','baja')),
  payload    JSONB NOT NULL,
  ts         TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS corridas (
  id       BIGSERIAL PRIMARY KEY,
  fuente   TEXT NOT NULL,
  inicio   TIMESTAMPTZ NOT NULL,
  fin      TIMESTAMPTZ,
  ok       BOOLEAN,
  altas    INT DEFAULT 0, cambios INT DEFAULT 0, bajas INT DEFAULT 0,
  error    TEXT
);

-- Usuarios: solo lo necesario para filtrar. Nunca números de tarjeta.
CREATE TABLE IF NOT EXISTS perfiles (
  usuario_id   UUID PRIMARY KEY,
  perfil       JSONB NOT NULL,          -- {instrumentos:[{emisor,red,tipo,segmentos}], billeteras, membresias, zona}
  creado       TIMESTAMPTZ NOT NULL DEFAULT now(),
  actualizado  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Feedback del chat: alimenta eval/preguntas.yaml.
CREATE TABLE IF NOT EXISTS feedback (
  id          BIGSERIAL PRIMARY KEY,
  usuario_id  UUID,
  pregunta    TEXT NOT NULL,
  respuesta   TEXT NOT NULL,
  herramientas JSONB,
  util        BOOLEAN,
  comentario  TEXT,
  ts          TIMESTAMPTZ NOT NULL DEFAULT now()
);
