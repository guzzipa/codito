"""Descarga de páginas. La mayoría de los sitios de bancos/clubes son SPAs,
así que el default es Playwright (Chromium headless). Para PDFs de bases y
condiciones y feeds simples, httpx alcanza.

Cada descarga se guarda como snapshot (data/raw/<fuente>/<fecha>/...) para
poder re-extraer sin volver a pegarle al sitio y para auditar cambios.
"""
from __future__ import annotations

import re

import hashlib
from datetime import date
from pathlib import Path

RAW = Path(__file__).resolve().parents[2] / "data" / "raw"
UA = "Codito/0.1 (+https://github.com/guzzipa/codito)"
UA_NAVEGADOR = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0 Safari/537.36 Codito/0.1")


def _snapshot_path(fuente: str, url: str, ext: str) -> Path:
    h = hashlib.sha1(url.encode()).hexdigest()[:10]
    p = RAW / fuente / date.today().isoformat() / f"{h}.{ext}"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def fetch_simple(fuente: str, url: str, timeout: float = 30) -> str:
    import httpx
    r = httpx.get(url, headers={"User-Agent": UA}, timeout=timeout, follow_redirects=True)
    r.raise_for_status()
    ext = "pdf" if "pdf" in r.headers.get("content-type", "") else "txt"
    path = _snapshot_path(fuente, url, ext)
    if ext == "pdf":
        path.write_bytes(r.content)
        return pdf_a_texto(path)
    path.write_text(r.text, encoding="utf-8")
    return r.text


PALABRAS_PROMO = ("promo", "beneficio", "descuento", "ahorro", "reintegro", "cuotas", "semana", "ofertas", "club")


def _links_promo(page, base: str) -> list[str]:
    from urllib.parse import urljoin, urlparse
    dom = urlparse(base).netloc.split(".", 1)[-1] if base.count(".") > 1 else urlparse(base).netloc
    vistos, out = set(), []
    for a in page.eval_on_selector_all("a[href]", "els => els.map(e => [e.href, (e.innerText||'').slice(0,80)])"):
        href, texto = a
        u = urljoin(base, href).split("#")[0]
        if not u.startswith("http") or dom not in urlparse(u).netloc or u in vistos or u.rstrip("/") == base.rstrip("/"):
            continue
        t = (u + " " + texto).lower()
        if any(k in t for k in PALABRAS_PROMO) and not any(x in t for x in ("legal", "login", "pdf", "tabla-de-comisiones")):
            vistos.add(u)
            out.append(u)
    return out


def _bloque_links(page, base: str, maximo: int = 250) -> str:
    """Lista 'texto | url' de los links del mismo sitio: así el extractor puede asignarle a cada
    promo la URL de su detalle (después se abre para completar días y tope)."""
    from urllib.parse import urljoin, urlparse
    dom = urlparse(base).netloc.split(".", 1)[-1]
    filas, vistos = [], set()
    try:
        pares = page.eval_on_selector_all("a[href]", "els => els.map(e => [e.href, (e.innerText||'').trim().slice(0,90)])")
    except Exception:
        return ""
    for href, texto in pares:
        u = urljoin(base, href).split("#")[0]
        if not texto or not u.startswith("http") or dom not in urlparse(u).netloc or u in vistos:
            continue
        vistos.add(u)
        filas.append(f"{' '.join(texto.split())} | {u}")
        if len(filas) >= maximo:
            break
    return ("\n\nLINKS:\n" + "\n".join(filas)) if filas else ""


def fetch_descubrir(fuente: str, url: str, max_paginas: int = 4, timeout_ms: int = 60_000) -> str:
    """Abre la URL; si no es la página de promos exacta, sigue hasta `max_paginas`
    links del mismo dominio que hablen de promos/beneficios y junta el texto."""
    from playwright.sync_api import sync_playwright
    textos = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--disable-http2"])
        page = browser.new_page(user_agent=UA_NAVEGADOR, locale="es-AR")
        def cargar(u):
            page.goto(u, wait_until="domcontentloaded", timeout=timeout_ms)
            try:
                page.wait_for_load_state("networkidle", timeout=8_000)
            except Exception:
                pass
            for _ in range(4):
                page.mouse.wheel(0, 4000)
                page.wait_for_timeout(500)
            return page.inner_text("body")
        textos.append(f"### {url}\n" + cargar(url) + _bloque_links(page, url))
        for u in _links_promo(page, url)[:max_paginas]:
            try:
                textos.append(f"### {u}\n" + cargar(u) + _bloque_links(page, u))
            except Exception as e:
                textos.append(f"### {u}\n(error {e})")
        browser.close()
    texto = "\n\n".join(textos)
    _snapshot_path(fuente, url, "txt").write_text(texto, encoding="utf-8")
    return texto


def fetch_render(fuente: str, url: str, esperar_selector: str | None = None,
                 scroll: int = 6, timeout_ms: int = 60_000) -> str:
    """Renderiza con Playwright y devuelve el texto visible (no el HTML:
    el extractor LLM trabaja mejor y más barato con texto)."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        # --disable-http2: algunos bancos (Santander) cortan HTTP/2 a Chromium headless
        browser = pw.chromium.launch(args=["--disable-http2"])
        page = browser.new_page(user_agent=UA_NAVEGADOR, locale="es-AR")
        # "networkidle" nunca llega en sitios con analytics/websockets: cargamos DOM y esperamos
        page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        try:
            page.wait_for_load_state("networkidle", timeout=8_000)
        except Exception:
            pass
        if esperar_selector:
            page.wait_for_selector(esperar_selector, timeout=timeout_ms)
        for _ in range(scroll):  # listados con scroll infinito
            page.mouse.wheel(0, 4000)
            page.wait_for_timeout(600)
        for _ in range(12):  # listados con botón "Cargar más / Ver más promociones"
            try:
                b = page.get_by_role("button", name=re.compile(r"(cargar|ver|mostrar) m[aá]s", re.I)).first
                if not b.is_visible(timeout=1500):
                    break
                b.click(timeout=3000)
                page.wait_for_timeout(1200)
            except Exception:
                break
        html, texto = page.content(), page.inner_text("body")
        texto += _bloque_links(page, url)  # para que cada promo se quede con la URL de su detalle
        browser.close()
    _snapshot_path(fuente, url, "html").write_text(html, encoding="utf-8")
    _snapshot_path(fuente, url, "txt").write_text(texto, encoding="utf-8")
    return texto


def pdf_a_texto(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as e:  # pragma: no cover
        raise RuntimeError("pip install pypdf para leer bases y condiciones en PDF") from e
    return "\n".join((pg.extract_text() or "") for pg in PdfReader(str(path)).pages)


def fetch_varias(fuente: str, urls: list[str], timeout_ms: int = 45_000, espera_ms: int = 2_500) -> dict[str, str]:
    """Renderiza varias páginas reutilizando un solo navegador (detalle de promos)."""
    from playwright.sync_api import sync_playwright
    out: dict[str, str] = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--disable-http2"])
        page = browser.new_page(user_agent=UA_NAVEGADOR, locale="es-AR")
        for u in urls:
            try:
                page.goto(u, wait_until="domcontentloaded", timeout=timeout_ms)
                page.wait_for_timeout(espera_ms)
                out[u] = page.inner_text("body")
            except Exception as e:
                out[u] = ""
                print(f"  ! {u}: {e}")
        browser.close()
    return out
