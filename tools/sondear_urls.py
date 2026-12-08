"""Abre URLs candidatas de páginas de promos (navegador headless) y reporta si muestran promos.

  python tools/sondear_urls.py fuente=url [fuente=url ...]
Imprime JSON por línea: url final, título, largo del texto y cuántas veces aparece un "%" o "cuotas".
"""
import json
import re
import sys

from playwright.sync_api import sync_playwright

pares = [a.split("=", 1) for a in sys.argv[1:]]
with sync_playwright() as p:
    import os
    b = p.chromium.launch(channel=os.environ.get("CODITO_CANAL") or None,
                          headless=os.environ.get("CODITO_VISIBLE") != "1",
                          args=["--disable-blink-features=AutomationControlled"])
    ctx = b.new_context(locale="es-AR", user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
    for fid, url in pares:
        pg = ctx.new_page()
        try:
            pg.goto(url, timeout=30000, wait_until="domcontentloaded")
            pg.wait_for_timeout(int(__import__("os").environ.get("CODITO_ESPERA", "4000")))
            for _ in range(4):
                pg.mouse.wheel(0, 4000)
                pg.wait_for_timeout(700)
            t = pg.inner_text("body")
            print(json.dumps({"f": fid, "url": url, "final": pg.url, "titulo": pg.title()[:70], "chars": len(t),
                              "pct": len(re.findall(r"\d{1,2}\s?%", t)), "cuotas": len(re.findall(r"cuotas", t, re.I)),
                              "muestra": re.sub(r"\s+", " ", t)[:160]}, ensure_ascii=False), flush=True)
        except Exception as e:
            print(json.dumps({"f": fid, "url": url, "error": str(e)[:120]}), flush=True)
        finally:
            pg.close()
    b.close()
