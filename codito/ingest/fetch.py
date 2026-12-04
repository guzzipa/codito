"""Descarga de páginas. La mayoría de los sitios de bancos/clubes son SPAs,
así que el default es Playwright (Chromium headless). Para PDFs de bases y
condiciones y feeds simples, httpx alcanza.

Cada descarga se guarda como snapshot (data/raw/<fuente>/<fecha>/...) para
poder re-extraer sin volver a pegarle al sitio y para auditar cambios.
"""
from __future__ import annotations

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


def fetch_render(fuente: str, url: str, esperar_selector: str | None = None,
                 scroll: int = 6, timeout_ms: int = 45_000) -> str:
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
        html, texto = page.content(), page.inner_text("body")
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
