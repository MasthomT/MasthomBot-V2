"""TCG Fel-X — « Enregistrer l'image » : une carte (ou un booster) sur un joli fond, avec un titre, en PNG 1080 × 1350.

L'image est rendue par un navigateur sans écran (le même moteur que le site), pour garder les effets à l'identique :
holo, brillantes, Full Art. Un seul rendu à la fois, et les rendus récents restent en mémoire quelques minutes.
"""
import asyncio
import base64
import glob
import hashlib
import html
import json
import logging
import os
import shutil
import socket
import subprocess
import time

import aiohttp

logger = logging.getLogger(__name__)

W, H = 1080, 1350
BOT = "http://127.0.0.1:8000"
SHARE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "tcg", "_share")
_lock = asyncio.Lock()
_cache: dict = {}                     # clé → (moment, png)
CACHE_SEC = 600
CACHE_MAX = 60

RCOL = {"base": "#b4b2a9", "commune": "#6fd08c", "rare": "#5cb2ff", "epique": "#b88cff",
        "legendaire": "#ffd25a", "mythique": "#ff5a4e", "unique": "#e6c77d"}
RNAME = {"base": "Base", "commune": "Commune", "rare": "Rare", "epique": "Épique",
         "legendaire": "Légendaire", "mythique": "Mythique", "unique": "1 of 1"}


def _chrome() -> str:
    for pat in (os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/*/chrome-headless-shell"),
                os.path.expanduser("~/.cache/ms-playwright/chromium-*/chrome-linux/chrome")):
        found = sorted(glob.glob(pat))
        if found:
            return found[-1]
    for name in ("chromium", "chromium-browser", "google-chrome"):
        if shutil.which(name):
            return shutil.which(name)
    raise RuntimeError("Navigateur introuvable pour créer l'image.")


async def _shoot(page_html: str) -> bytes:
    """Rend une page HTML en PNG W × H (attend window.__ready, posé par la page quand tout est chargé)."""
    # la page est servie par le bot (même origine que les images et le rendu des cartes), puis supprimée
    os.makedirs(SHARE_DIR, exist_ok=True)
    name = f"{os.urandom(12).hex()}.html"
    page = os.path.join(SHARE_DIR, name)
    with open(page, "w", encoding="utf-8") as f:
        f.write(page_html)
    with socket.socket() as so:               # un port libre pour piloter le navigateur
        so.bind(("127.0.0.1", 0))
        port = so.getsockname()[1]
    # pas de --user-data-dir : avec un profil neuf, le navigateur sans écran reste bloqué au chargement
    proc = subprocess.Popen([_chrome(), "--no-sandbox", "--hide-scrollbars", f"--window-size={W},{H}",
                             f"--remote-debugging-port={port}", "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        tabs = []
        async with aiohttp.ClientSession() as s:
            for _ in range(100):
                try:
                    tabs = await (await s.get(f"http://127.0.0.1:{port}/json")).json()
                    if any(t["type"] == "page" for t in tabs):
                        break
                except aiohttp.ClientError:
                    pass
                await asyncio.sleep(.1)
            ws = await s.ws_connect([t for t in tabs if t["type"] == "page"][0]["webSocketDebuggerUrl"], max_msg_size=0)
            n = 0

            async def cmd(method, **params):
                nonlocal n
                n += 1
                i = n
                await ws.send_json({"id": i, "method": method, "params": params})
                while True:
                    r = json.loads((await ws.receive()).data)
                    if r.get("id") == i:
                        return r.get("result", r)

            await cmd("Emulation.setDeviceMetricsOverride", width=W, height=H, deviceScaleFactor=1, mobile=False)
            await cmd("Page.navigate", url=f"{BOT}/static/tcg/_share/{name}")
            for _ in range(80):                     # 8 s au plus pour les polices et les images
                r = await cmd("Runtime.evaluate", expression="window.__ready === true", returnByValue=True)
                if r.get("result", {}).get("value"):
                    break
                await asyncio.sleep(.1)
            await asyncio.sleep(.3)
            shot = await cmd("Page.captureScreenshot", format="png", clip={"x": 0, "y": 0, "width": W, "height": H, "scale": 1})
            return base64.b64decode(shot["data"])
    finally:
        proc.kill()
        proc.wait()
        try:
            os.remove(page)
        except OSError:
            pass


def _page(kicker: str, title: str, sub: str, color: str, data: dict, mode: str) -> str:
    """mode « card » : data = la carte (format de tcg-card.js) ; mode « booster » : data = {"kind": …}."""
    e = html.escape
    size = 84 if len(title) <= 16 else 70 if len(title) <= 24 else 58 if len(title) <= 32 else 48
    return f'''<!doctype html><html><head><meta charset="utf-8">
<link rel="stylesheet" href="{BOT}/static/tcg/tcg-card.css">
<link href="https://fonts.googleapis.com/css2?family=Kanit:wght@600;800&family=Inter:wght@600;700;800&display=swap" rel="stylesheet">
<style>
* {{ box-sizing: border-box; margin: 0; }}
html, body {{ width: {W}px; height: {H}px; overflow: hidden; background: #070a12; }}
body {{ position: relative; font-family: 'Inter', sans-serif; color: #fff; --k: {color}; }}
.bg {{ position: absolute; inset: 0; background:
  radial-gradient(620px 620px at 50% 58%, color-mix(in srgb, var(--k) 34%, transparent), transparent 70%),
  radial-gradient(700px 500px at 0% 0%, color-mix(in srgb, var(--k) 16%, transparent), transparent 70%),
  radial-gradient(700px 500px at 100% 100%, color-mix(in srgb, var(--k) 14%, transparent), transparent 70%),
  linear-gradient(165deg, #0e1424, #06080f 75%); }}
.rays {{ position: absolute; left: 50%; top: 58%; width: 1800px; height: 1800px; transform: translate(-50%, -50%); opacity: .13;
  background: repeating-conic-gradient(from 0deg, var(--k) 0deg 2.2deg, transparent 2.2deg 10deg);
  mask-image: radial-gradient(circle, #000 0%, transparent 55%); -webkit-mask-image: radial-gradient(circle, #000 0%, transparent 55%); }}
.stars {{ position: absolute; inset: 0; opacity: .55;
  background-image: radial-gradient(#fff 1px, transparent 1.4px), radial-gradient(#ffffffa0 1px, transparent 1.4px);
  background-size: 130px 130px, 83px 83px; background-position: 0 0, 40px 55px; }}
.top {{ position: absolute; left: 0; right: 0; top: 64px; text-align: center; padding: 0 60px; }}
.kick {{ display: inline-flex; align-items: center; gap: 10px; padding: 9px 20px; border-radius: 999px; font: 800 18px 'Inter'; letter-spacing: 4px;
  text-transform: uppercase; color: var(--k); border: 1.5px solid color-mix(in srgb, var(--k) 55%, transparent); background: color-mix(in srgb, var(--k) 10%, transparent); }}
h1 {{ margin-top: 22px; font: 800 {size}px/1.02 'Kanit'; letter-spacing: -.5px; filter: drop-shadow(0 6px 24px #000c);
  background: linear-gradient(180deg, #fff 30%, color-mix(in srgb, var(--k) 55%, #fff)); -webkit-background-clip: text; background-clip: text; color: transparent; }}
.sub {{ margin-top: 14px; font: 600 24px 'Inter'; color: #cfd6ea; }}
.sub b {{ color: var(--k); }}
.stage {{ position: absolute; left: 50%; top: 742px; transform: translate(-50%, -50%); filter: drop-shadow(0 40px 60px #000c); }}
.stage.fan {{ top: 775px; width: 0; height: 0; filter: none; }}
.stage.fan .slot {{ position: absolute; transform-origin: 50% 85%; filter: drop-shadow(0 26px 34px #000b); }}
.foot {{ position: absolute; left: 0; right: 0; bottom: 46px; display: flex; justify-content: center; align-items: center; gap: 14px;
  font: 800 26px 'Inter'; color: #e8ecf8; letter-spacing: .5px; }}
.foot img {{ width: 46px; height: 46px; border-radius: 12px; border: 2px solid var(--k); }}
.foot span {{ color: var(--k); }}
</style></head><body>
<div class="bg"></div><div class="rays"></div><div class="stars"></div>
<div class="top"><div class="kick">{e(kicker)}</div><h1>{e(title)}</h1><div class="sub">{sub}</div></div>
<div class="stage" id="stage"></div>
<div class="foot"><img src="{BOT}/static/logo-felix.png">fel-x.icu<span>/cartes</span></div>
<script src="{BOT}/static/tcg/tcg-card.js"></script>
<script>
const D = {json.dumps(data, ensure_ascii=False, default=str)};
const stage = document.getElementById('stage');
const shine = (el) => {{ el.classList.add('live'); el.style.setProperty('--o', .13); el.style.setProperty('--mx', '30%'); el.style.setProperty('--my', '25%'); return el; }};
if (Array.isArray(D)) {{
  // tirage : en éventail, la plus rare au centre et devant
  const n = D.length, mid = (n - 1) / 2;
  stage.classList.add('fan');
  D.forEach((c, i) => {{
    const d = i - mid, a = Math.abs(d), w = a === 0 ? 340 : a < 1.5 ? 290 : 255, h = w * 88 / 63;
    const s = document.createElement('div'); s.className = 'slot';
    s.style.cssText = `left:${{d * 158 - w / 2}}px; top:${{a * a * 12 + a * 10 - h / 2}}px; z-index:${{10 - a * 2}};
                       transform: rotate(${{d * 6}}deg)`;
    s.appendChild(shine(TCG.render(c, {{ width: w, tilt: false }})));
    stage.appendChild(s);
  }});
}} else {{
  stage.appendChild({"shine(TCG.render(D, { width: 560, tilt: false }))" if mode == "card" else "TCG.booster(D.kind, { width: 430 })"});
}}
const imgs = [...document.querySelectorAll('img')].map(i => i.complete ? 1 : new Promise(r => {{ i.onload = i.onerror = r; }}));
Promise.all([document.fonts.ready, ...imgs, new Promise(r => setTimeout(r, 900))]).then(() => {{ window.__ready = true; }});
</script></body></html>'''


async def _render(key: str, page_html: str) -> bytes:
    now = time.time()
    hit = _cache.get(key)
    if hit and now - hit[0] < CACHE_SEC:
        return hit[1]
    async with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < CACHE_SEC:
            return hit[1]
        png = await asyncio.wait_for(_shoot(page_html), timeout=30)
        _cache[key] = (time.time(), png)
        for k in sorted(_cache, key=lambda k: _cache[k][0])[:-CACHE_MAX]:
            _cache.pop(k, None)
        return png


async def card_image(card: dict) -> bytes:
    """card : un exemplaire (champs publics de la carte + serial, owner, foil)."""
    r = card.get("rarity") or "base"
    kicker = "✦ Brillante ✦" if card.get("foil") else ("Full Art" if card.get("variant") == "fullart" else "TCG Fel-X")
    copies = card.get("copies") or 0
    num = "" if not card.get("serial") else (" · 1 / 1" if copies == 1 else f" · n° {card['serial']} / {copies}")
    owner = f" · collection de {html.escape(card['owner'])}" if card.get("owner") else ""
    sub = f"<b>{RNAME.get(r, r)}</b>{num}{owner}"
    key = "c:" + hashlib.sha1(json.dumps(card, sort_keys=True, default=str).encode()).hexdigest()
    return await _render(key, _page(kicker, card.get("title") or "Carte Fel-X", sub, RCOL.get(r, "#00f5c3"), card, "card"))


ORDER = list(RCOL)          # de la moins rare à la plus rare


def _rank(c: dict) -> tuple:
    return (ORDER.index(c.get("rarity")) if c.get("rarity") in ORDER else 0, 1 if c.get("foil") else 0)


async def pull_image(cards: list, booster_name: str, owner: str = "") -> bytes:
    """Le tirage d'un booster : ses cartes (1 à 5) en éventail, la plus rare au centre."""
    by = sorted(cards, key=_rank)                      # moins rare → plus rare
    fan = [None] * len(by)
    mid = (len(by) - 1) // 2 if len(by) % 2 else len(by) // 2
    order = [mid] + [x for k in range(1, len(by)) for x in (mid - k, mid + k)]
    for c, pos in zip(reversed(by), [o for o in order if 0 <= o < len(by)]):
        fan[pos] = c
    best = by[-1]
    r = best.get("rarity") or "base"
    count = {}
    for c in by:
        count[c.get("rarity")] = count.get(c.get("rarity"), 0) + 1
    detail = " · ".join(f"{n} {RNAME.get(k, k)}" for k, n in sorted(count.items(), key=lambda kv: -ORDER.index(kv[0]) if kv[0] in ORDER else 0))
    foils = sum(1 for c in by if c.get("foil"))
    sub = (f"Ouvert par <b>{html.escape(owner)}</b> · " if owner else "") + html.escape(detail) + (f" · <b>{foils} ✦ brillante{'s' if foils > 1 else ''}</b>" if foils else "")
    key = "p:" + hashlib.sha1(json.dumps([booster_name, owner, fan], sort_keys=True, default=str).encode()).hexdigest()
    return await _render(key, _page("✦ Mon tirage ✦", booster_name, sub, RCOL.get(r, "#00f5c3"), fan, "pull"))
