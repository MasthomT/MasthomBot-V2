"""TCG Fel-X — cartes Champion.

Une carte Mythique par jeu du bot (First, Deuz, Troiz, La Bombe…), qui sort des boosters comme les autres.
Sa face montre toujours le champion du moment : quand quelqu'un passe devant (strictement), toutes les cartes
de ce jeu prennent le portrait et le nom du nouveau champion.
"""
import asyncio
import json
import logging

from app.core.config import settings
from app.core.database import get_db_connection
from app.services import tcg_service as T

logger = logging.getLogger(__name__)

# (clé = colonne de viewers, titre, unité au singulier, unité au pluriel)
GAMES = [
    ("first_count", "Champion du First", "first", "first"),
    ("deuz_count", "Champion du Deuz", "deuz", "deuz"),
    ("troiz_count", "Champion du Troiz", "troiz", "troiz"),
    ("bombs_won", "Champion de la Bombe", "bombe désamorcée", "bombes désamorcées"),
    ("words_guessed", "Champion du Mot secret", "mot trouvé", "mots trouvés"),
]
RARITY = "mythique"
REFRESH_SEC = 300
_lock = asyncio.Lock()


def unit(n: int, one: str, many: str) -> str:
    return f"{T.fmt_int(n)} {one if n == 1 else many}"


def pick_leader(rows: list, holder_id: str | None) -> tuple:
    """rows = [(twitch_id, nom, score)] triés du meilleur au moins bon. Le détenteur actuel garde la carte en cas d'égalité.
    Renvoie (champion, dauphin) ou (None, None) si personne n'a encore marqué."""
    rows = [r for r in rows if r[2] > 0]
    if not rows:
        return None, None
    best = rows[0]
    held = next((r for r in rows if r[0] == holder_id), None)
    champ = held if held and held[2] >= best[2] else best
    second = next((r for r in rows if r[0] != champ[0]), None)
    return champ, second


async def _leaders(db, col: str) -> list:
    cur = await db.execute(
        f"SELECT twitch_id, username, {col} AS n FROM viewers WHERE {col} > 0 AND twitch_id NOT LIKE 'streamerbot_%' "
        f"AND twitch_id <> $1 ORDER BY {col} DESC, username LIMIT 12", (str(settings.TWITCH_BROADCASTER_ID),))
    return [(r["twitch_id"], r["username"], int(r["n"])) for r in await cur.fetchall() if not T.is_bot_name(r["username"])]


async def _portrait(db, twitch_id: str) -> str:
    row = await (await db.execute("SELECT image FROM tcg_cards WHERE type IN ('viewer', 'moderateur') AND ref = $1 AND image <> '' LIMIT 1",
                                  (twitch_id,))).fetchone()
    return row["image"] if row else ""


async def refresh() -> list:
    """Met les cartes Champion à jour (face = champion du moment). Renvoie les changements [(titre, ancien, nouveau)]."""
    await T.ensure_tables()
    changes = []
    async with _lock:
        async with get_db_connection() as db:
            for col, title, one, many in GAMES:
                card = await (await db.execute("SELECT id, holder_id, subtitle FROM tcg_cards WHERE type = 'champion' AND ref = $1", (col,))).fetchone()
                champ, second = pick_leader(await _leaders(db, col), card["holder_id"] if card else None)
                if not champ:
                    continue
                cid, name, n = champ
                img = await _portrait(db, cid)
                info = [[one[:1].upper() + one[1:] if n == 1 else many[:1].upper() + many[1:], T.fmt_int(n)],
                        ["Dauphin", f"{second[1]} ({second[2]})" if second else "personne"]]
                flavor = (f"{name} règne avec {unit(n, one, many)}." +
                          (f"\n{second[1]} est à {second[2]} : la carte change de main dès qu'on passe devant !" if second
                           else "\nLa carte change de main dès que quelqu'un passe devant !"))
                atk = min(999, 600 + n * 3)
                vals = (title, name, img, "", json.dumps(info, ensure_ascii=False), flavor, atk, min(999, 550 + n * 2), float(n))
                if not card:
                    await db.execute(
                        "INSERT INTO tcg_cards (type, ref, title, subtitle, image, avatar, info, flavor, attack, defense, score, rarity, rarity_locked, "
                        "edited, status, published_at, holder_id) VALUES ('champion', $10, $1, $2, $3, $4, $5, $6, $7, $8, $9, $11, TRUE, TRUE, 'published', now(), $12)",
                        vals + (col, RARITY, cid))
                    changes.append((title, None, name))
                else:
                    await db.execute("UPDATE tcg_cards SET title = $1, subtitle = $2, image = $3, avatar = $4, info = $5, flavor = $6, attack = $7, defense = $8, "
                                     "score = $9, holder_id = $11 WHERE id = $10", vals + (card["id"], cid))
                    if card["holder_id"] and card["holder_id"] != cid:
                        changes.append((title, card["subtitle"], name))
    for title, old, new in changes:
        logger.info(f"👑 [TCG] {title} : {old or '—'} → {new}")
    return changes


async def announce(changes: list):
    from app.services.tcg_boosters import _say
    for title, old, new in changes:
        if old:
            await _say(f"👑 @{new} passe devant {old} et devient {title} ! Les cartes Champion prennent son portrait ➜ fel-x.icu/cartes")


async def champion_routine():
    await asyncio.sleep(150)
    first = True
    while True:
        try:
            changes = await refresh()
            if not first:            # au démarrage : pas d'annonce (la carte est seulement créée / remise à jour)
                await announce(changes)
            first = False
        except Exception as e:
            logger.error(f"❌ [TCG] Champions : {e}")
        await asyncio.sleep(REFRESH_SEC)
