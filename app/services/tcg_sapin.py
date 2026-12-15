"""Sapin de Noël du site fel-x.icu (un secret, rien ne le signale) : un clic, un cadeau (des boosters), une seule fois par viewer.
Le viewer peut ensuite annoncer sur Discord qu'il a trouvé la carte secrète (sans dire où ni ce qu'elle rapporte), une seule fois.

Réglages dans la config TCG (clé « sapin ») : actif ou non, booster offert, combien, et jusqu'à quelle date (incluse, heure de Paris).
"""
import asyncio
import logging
from datetime import datetime, timedelta

from app.core.database import get_db_connection
from app.services import tcg_boosters as B

logger = logging.getLogger("masthbot.tcg")
_ready = False
_lock = asyncio.Lock()


async def ensure_tables():
    global _ready
    if _ready:
        return
    await B.ensure_tables()
    async with get_db_connection() as db:
        await db.execute("CREATE TABLE IF NOT EXISTS tcg_sapin_claims (owner_id TEXT PRIMARY KEY, owner_name TEXT NOT NULL DEFAULT '', "
                         "kind TEXT NOT NULL, count INTEGER NOT NULL, claimed_at TIMESTAMPTZ NOT NULL DEFAULT now())")
        await db.execute("ALTER TABLE tcg_sapin_claims ADD COLUMN IF NOT EXISTS shared_at TIMESTAMPTZ")
    _ready = True


async def _cfg() -> dict:
    return (await B.get_config())["sapin"]


def _ends_at(cfg: dict) -> datetime:
    d = datetime.strptime(cfg["until"], "%Y-%m-%d") + timedelta(days=1)        # date incluse : jusqu'à minuit le soir
    return datetime(d.year, d.month, d.day, tzinfo=B.PARIS)


async def is_open() -> dict:
    cfg = await _cfg()
    end = _ends_at(cfg)
    return {"open": bool(cfg["enabled"]) and datetime.now(B.PARIS) < end, "ends_at": end.isoformat(),
            "gift": f"{cfg['count']} × {B.KINDS[cfg['kind']]['name']}"}


async def state(owner_id: str) -> dict:
    await ensure_tables()
    out = await is_open()
    async with get_db_connection() as db:
        row = await (await db.execute("SELECT kind, count, claimed_at, shared_at FROM tcg_sapin_claims WHERE owner_id = $1", (str(owner_id),))).fetchone()
    out["claimed"] = bool(row)
    out["shared"] = bool(row and row["shared_at"])
    out["can_share"] = bool(row and not row["shared_at"] and (await _cfg()).get("discord"))
    return out


async def claim(owner_id: str, login: str) -> dict:
    owner_id = str(owner_id)
    await ensure_tables()
    async with _lock:                                    # deux clics d'affilée ne donnent pas deux cadeaux
        st = await state(owner_id)
        if st["claimed"]:
            return {**st, "already": True}
        if not st["open"]:
            raise ValueError("Le sapin ne distribue plus de cadeaux.")
        cfg = await _cfg()
        async with get_db_connection() as db:
            row = await (await db.execute("SELECT owner_name FROM tcg_copies WHERE owner_id = $1 AND owner_name <> '' "
                                          "UNION ALL SELECT owner_name FROM tcg_boosters WHERE owner_id = $1 AND owner_name <> '' LIMIT 1", (owner_id,))).fetchone()
            name = (row["owner_name"] if row else "") or login or "?"
            done = await (await db.execute("INSERT INTO tcg_sapin_claims (owner_id, owner_name, kind, count) VALUES ($1, $2, $3, $4) "
                                           "ON CONFLICT DO NOTHING RETURNING owner_id", (owner_id, name, cfg["kind"], cfg["count"]))).fetchone()
        if not done:
            return {**await state(owner_id), "already": True}
        n = await B.grant_booster(owner_id, name, cfg["kind"], "sapin de Noël", cfg["count"])
        logger.info(f"🎄 [TCG] {name} ouvre le cadeau du sapin : {n} × {cfg['kind']}")
    return {**await state(owner_id), "already": False, "granted": n, "kind": B.KINDS[cfg["kind"]]["name"]}


async def share(owner_id: str, login: str) -> dict:
    """Annonce sur Discord que le viewer a trouvé la carte secrète (une seule fois)."""
    from app.services.discord_service import send_message_to_discord
    owner_id = str(owner_id)
    await ensure_tables()
    cfg = await _cfg()
    if not cfg.get("discord"):
        raise ValueError("Le partage sur Discord n'est pas disponible.")
    async with _lock:
        async with get_db_connection() as db:
            row = await (await db.execute("UPDATE tcg_sapin_claims SET shared_at = now() WHERE owner_id = $1 AND shared_at IS NULL "
                                          "RETURNING owner_name", (owner_id,))).fetchone()
        if not row:
            st = await state(owner_id)
            raise ValueError("Tu l'as déjà partagé sur Discord." if st["shared"] else "Trouve d'abord le secret 😉")
        name = row["owner_name"] or login or "Un Félixien"
        embed = {"title": "🎄 Carte secrète trouvée !",
                 "description": f"**{name}** a trouvé la carte secrète cachée sur **fel-x.icu**.\nSauras-tu la trouver toi aussi ? 👀",
                 "color": 0xFFD25A, "thumbnail": {"url": "https://fel-x.icu/logo-felix.png"},
                 "footer": {"text": "TCG Fel-X · un secret de Noël"}}
        res = await send_message_to_discord(cfg["discord"], "", embed=embed)
        if res.get("status") != "success":
            async with get_db_connection() as db:              # échec côté Discord : on pourra réessayer
                await db.execute("UPDATE tcg_sapin_claims SET shared_at = NULL WHERE owner_id = $1", (owner_id,))
            logger.error(f"❌ [TCG] Partage du secret sur Discord : {res.get('message')}")
            raise ValueError("Discord ne répond pas, réessaie dans un instant.")
        logger.info(f"🎄 [TCG] {name} partage la carte secrète sur Discord.")
    return await state(owner_id)


async def admin_stats() -> dict:
    await ensure_tables()
    async with get_db_connection() as db:
        r = await (await db.execute("SELECT count(*) AS n, coalesce(sum(count), 0) AS b, count(shared_at) AS s FROM tcg_sapin_claims")).fetchone()
    return {"claims": r["n"], "boosters": r["b"], "shared": r["s"]}
