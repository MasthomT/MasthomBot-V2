"""Bandeau des réseaux sociaux (remplace le widget StreamElements « WIDGET_RéseauxSociaux »).

Les réseaux défilent un par un : chacun entre en glissant depuis la gauche, reste quelques secondes, sort par la droite.
Réglages (réseaux, pseudos, durées, couleur, taille) dans une petite table, modifiables depuis l'admin.
"""
import json
import logging

from app.core.database import get_db_connection

logger = logging.getLogger(__name__)

# icônes Font Awesome (les mêmes que le widget StreamElements)
NETWORKS = {
    "twitch": {"name": "Twitch", "icon": "fa-brands fa-twitch"},
    "youtube": {"name": "YouTube", "icon": "fa-brands fa-youtube"},
    "tiktok": {"name": "TikTok", "icon": "fa-brands fa-tiktok"},
    "instagram": {"name": "Instagram", "icon": "fa-brands fa-instagram"},
    "discord": {"name": "Discord", "icon": "fa-brands fa-discord"},
    "x": {"name": "X (Twitter)", "icon": "fa-brands fa-x-twitter"},
    "facebook": {"name": "Facebook", "icon": "fa-brands fa-facebook"},
    "threads": {"name": "Threads", "icon": "fa-brands fa-threads"},
    "bluesky": {"name": "Bluesky", "icon": "fa-brands fa-bluesky"},
    "site": {"name": "Site web", "icon": "fa-solid fa-globe"},
}

DEFAULT = {
    "items": [
        {"network": "tiktok", "handle": "Masthou_", "enabled": True},
        {"network": "youtube", "handle": "MasthouVOD", "enabled": True},
        {"network": "instagram", "handle": "lmtom.06", "enabled": True},
        {"network": "twitch", "handle": "Masthou", "enabled": True},
    ],
    "display_sec": 6,          # temps d'affichage de chaque réseau
    "gap_sec": 0.4,            # pause (rien à l'écran) entre deux réseaux
    "in_sec": 1.0,             # entrée (glisse depuis la gauche)
    "out_sec": 0.4,            # sortie (glisse vers la droite)
    "color": "#ffffff",
    "size": 60,                # taille du texte (px) ; l'icône suit
    "weight": 400,
    "theme": True,             # suit le thème des overlays (police + couleur d'accent), comme le générique
}

_ready = False


async def _ensure():
    global _ready
    if _ready:
        return
    async with get_db_connection() as db:
        await db.execute("CREATE TABLE IF NOT EXISTS socials_config (id INTEGER PRIMARY KEY, data TEXT NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT now())")
    _ready = True


async def get_config() -> dict:
    await _ensure()
    cfg = json.loads(json.dumps(DEFAULT))
    async with get_db_connection() as db:
        row = await (await db.execute("SELECT data FROM socials_config WHERE id = 1")).fetchone()
    if row:
        try:
            cfg.update({k: v for k, v in json.loads(row["data"]).items() if k in cfg})
        except Exception as e:
            logger.warning(f"⚠️ [RÉSEAUX] Réglages illisibles : {e}")
    return cfg


def clean(new: dict) -> dict:
    def num(v, lo, hi, d):
        try:
            return max(lo, min(hi, float(v)))
        except (TypeError, ValueError):
            return d
    items = []
    for it in (new.get("items") or [])[:12]:
        if not isinstance(it, dict) or it.get("network") not in NETWORKS:
            continue
        handle = str(it.get("handle") or "").strip()[:40]
        if handle:
            items.append({"network": it["network"], "handle": handle, "enabled": bool(it.get("enabled"))})
    color = str(new.get("color") or "#ffffff").strip()
    if not (color.startswith("#") and len(color) in (4, 7) and all(c in "0123456789abcdefABCDEF" for c in color[1:])):
        color = "#ffffff"
    return {"items": items, "display_sec": num(new.get("display_sec"), 1, 60, 6), "gap_sec": num(new.get("gap_sec"), 0, 10, 0.4),
            "in_sec": num(new.get("in_sec"), 0.1, 5, 1.0), "out_sec": num(new.get("out_sec"), 0.1, 5, 0.4), "color": color,
            "size": int(num(new.get("size"), 16, 160, 60)), "weight": int(num(new.get("weight"), 100, 900, 300)) // 100 * 100,
            "theme": bool(new.get("theme", True))}


async def save_config(new: dict) -> dict:
    await _ensure()
    cfg = clean(new)
    async with get_db_connection() as db:
        await db.execute("INSERT INTO socials_config (id, data) VALUES (1, $1) ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data, updated_at = now()",
                         (json.dumps(cfg, ensure_ascii=False),))
    return cfg
