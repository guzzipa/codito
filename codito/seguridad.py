"""Protecciones básicas para la API pública: límite por IP, tamaño de pedido y headers de seguridad.

En memoria (un solo proceso en Render free). Si algún día hay varias réplicas, pasar a Redis/Upstash.
"""
from __future__ import annotations

import os
import time
from collections import defaultdict, deque

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

# ruta -> [(ventana_seg, máximo)]
LIMITES = {
    "/api/chat": [(60, 15), (86_400, 200)],     # cada mensaje gasta cuota de IA
    "/api/resumen": [(60, 4), (86_400, 30)],    # PDF + IA
    "/api/cerca": [(60, 20)],
    "*": [(60, 120)],
}
MAX_BYTES = {"/api/resumen": 15_000_000}         # 10 MB de PDF en base64
MAX_BYTES_DEFAULT = 200_000

CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net",
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net",
    "img-src 'self' data: https://www.google.com https://*.gstatic.com https://tile.openstreetmap.org https://cdn.jsdelivr.net",
    "connect-src 'self' https://*.supabase.co wss://*.supabase.co https://cdn.jsdelivr.net "
    "https://overpass-api.de https://overpass.private.coffee https://maps.mail.ru",
    "frame-ancestors 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "object-src 'none'",
])
HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "geolocation=(self), camera=(), microphone=(), payment=()",
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "X-Frame-Options": "DENY",
}

_hits: dict[tuple[str, str, int], deque] = defaultdict(deque)


def ip_de(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    return (fwd.split(",")[0].strip() if fwd else "") or (request.client.host if request.client else "?")


def permitido(ip: str, ruta: str, ahora: float | None = None) -> tuple[bool, int]:
    ahora = ahora or time.time()
    reglas = LIMITES.get(ruta, LIMITES["*"])
    for ventana, maximo in reglas:
        q = _hits[(ip, ruta if ruta in LIMITES else "*", ventana)]
        while q and q[0] <= ahora - ventana:
            q.popleft()
        if len(q) >= maximo:
            return False, int(q[0] + ventana - ahora) + 1
    for ventana, _ in reglas:
        _hits[(ip, ruta if ruta in LIMITES else "*", ventana)].append(ahora)
    return True, 0


class Seguridad(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        ruta = request.url.path
        # con dominio propio configurado, las páginas de *.onrender.com redirigen (301) al dominio: un solo sitio para
        # Google y para los links compartidos. La API no se redirige (apps abiertas siguen funcionando).
        dominio = os.environ.get("CODITO_DOMINIO", "").strip().rstrip("/")
        host = request.headers.get("host", "")
        if dominio and host.endswith(".onrender.com") and not ruta.startswith("/api/") and request.method == "GET":
            from starlette.responses import RedirectResponse
            destino = f"https://{dominio}{ruta}" + (f"?{request.url.query}" if request.url.query else "")
            return RedirectResponse(destino, status_code=301)
        if ruta.startswith("/api/"):
            largo = int(request.headers.get("content-length") or 0)
            if largo > MAX_BYTES.get(ruta, MAX_BYTES_DEFAULT):
                return JSONResponse({"detail": "El pedido es demasiado grande."}, status_code=413)
            ok, espera = permitido(ip_de(request), ruta)
            if not ok:
                return JSONResponse({"detail": f"Demasiadas consultas seguidas. Probá de nuevo en {espera} s."},
                                    status_code=429, headers={"Retry-After": str(espera)})
        resp = await call_next(request)
        for k, v in HEADERS.items():
            resp.headers.setdefault(k, v)
        return resp
