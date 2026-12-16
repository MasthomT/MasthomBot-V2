"""TCG Fel-X — échanges de cartes entre viewers (sur fel-x.icu).

Personne ne voit la collection de l'autre :
  1. A propose 1 à 5 de SES cartes à B                                  (status « pending »)
  2. B répond en proposant 1 à 5 de SES cartes à lui, ou décline        (status « answered » / « refused »)
  3. A valide l'échange ou refuse                                        (status « accepted » / « refused »)
Tant que l'échange est ouvert, les exemplaires engagés ne se recyclent pas et ne fusionnent pas. À la validation,
tout est revérifié puis les exemplaires changent de main d'un coup ; les autres échanges qui les visaient tombent.
"""
import asyncio
import logging

from app.core.config import settings
from app.core.database import get_db_connection
from app.services import tcg_service as T

logger = logging.getLogger(__name__)

MAX_SIDE = 5            # exemplaires par côté
MAX_PENDING = 5         # propositions en attente envoyées par un viewer
EXPIRE_HOURS = 72
_ready = False


async def ensure_tables():
    global _ready
    if _ready:
        return
    await T.ensure_tables()
    async with get_db_connection() as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS tcg_trades (
                id SERIAL PRIMARY KEY,
                from_id TEXT NOT NULL, from_name TEXT NOT NULL DEFAULT '',
                to_id TEXT NOT NULL, to_name TEXT NOT NULL DEFAULT '',
                give INTEGER[] NOT NULL, want INTEGER[] NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                note TEXT NOT NULL DEFAULT '',
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                resolved_at TIMESTAMPTZ
            )""")
        await db.execute("ALTER TABLE tcg_trades ALTER COLUMN want SET DEFAULT '{}'")
        await db.execute("CREATE INDEX IF NOT EXISTS tcg_trades_to ON tcg_trades (to_id, status)")
        await db.execute("CREATE INDEX IF NOT EXISTS tcg_trades_from ON tcg_trades (from_id, status)")
    _ready = True


OPEN = ("pending", "answered")


def check_side(cards: list) -> list:
    """Nettoie et vérifie une liste d'exemplaires (1 à MAX_SIDE)."""
    cards = list(dict.fromkeys(int(x) for x in cards or []))
    if not cards:
        raise ValueError("Choisis au moins une carte.")
    if len(cards) > MAX_SIDE:
        raise ValueError(f"{MAX_SIDE} cartes au maximum.")
    return cards


async def locked_copies(db) -> set:
    """Exemplaires engagés dans une proposition en attente."""
    rows = await (await db.execute("SELECT give, want FROM tcg_trades WHERE status IN ('pending', 'answered')")).fetchall()
    return {c for r in rows for c in (list(r["give"]) + list(r["want"]))}


async def is_locked(db, copy_ids: list) -> bool:
    row = await (await db.execute("SELECT 1 FROM tcg_trades WHERE status IN ('pending', 'answered') AND (give && $1::int[] OR want && $1::int[]) LIMIT 1",
                                  (list(copy_ids),))).fetchone()
    return bool(row)


async def _owned(db, owner_id: str, copy_ids: list) -> dict:
    cur = await db.execute("SELECT k.id, k.owner_name FROM tcg_copies k JOIN tcg_cards c ON c.id = k.card_id WHERE k.id = ANY($1::int[]) "
                           "AND k.owner_id = $2 AND k.revealed IS NOT FALSE AND c.status = 'published'", (list(copy_ids), str(owner_id)))
    return {r["id"]: r["owner_name"] for r in await cur.fetchall()}


async def _expire(db):
    await db.execute(f"UPDATE tcg_trades SET status = 'expired', resolved_at = now() WHERE status IN ('pending', 'answered') "
                     f"AND created_at < now() - interval '{EXPIRE_HOURS} hours'")


async def find_viewer(name: str) -> dict:
    """Un viewer qui possède des cartes, par pseudo."""
    await ensure_tables()
    name = (name or "").strip().lstrip("@").lower()
    async with get_db_connection() as db:
        row = await (await db.execute(
            "SELECT k.owner_id, max(k.owner_name) AS name FROM tcg_copies k JOIN viewers v ON v.twitch_id = k.owner_id "
            "WHERE lower(v.username) = $1 OR lower(k.owner_name) = $1 GROUP BY k.owner_id LIMIT 1", (name,))).fetchone()
    if not row:
        raise ValueError("Aucun collectionneur à ce nom.")
    return {"id": row["owner_id"], "name": row["name"]}


async def propose(from_id: str, to_name: str, give: list) -> dict:
    """Étape 1 : A propose ses cartes à B."""
    await ensure_tables()
    give = check_side(give)
    target = await find_viewer(to_name)
    if target["id"] == str(from_id):
        raise ValueError("Tu ne peux pas échanger avec toi-même.")
    if target["id"] == str(settings.TWITCH_BROADCASTER_ID):
        raise ValueError("Ce collectionneur n'accepte pas d'échanges.")
    from app.services.tcg_boosters import _lock
    async with _lock:
        async with get_db_connection() as db:
            await _expire(db)
            n = (await (await db.execute("SELECT count(*) AS n FROM tcg_trades WHERE from_id = $1 AND status IN ('pending', 'answered')",
                                         (str(from_id),))).fetchone())["n"]
            if n >= MAX_PENDING:
                raise ValueError(f"Tu as déjà {MAX_PENDING} échanges en cours : attends une réponse ou annule-en un.")
            mine = await _owned(db, from_id, give)
            if len(mine) != len(give):
                raise ValueError("Une des cartes proposées n'est plus dans ta collection.")
            if await is_locked(db, give):
                raise ValueError("Une de ces cartes est déjà dans un autre échange.")
            from_name = next(iter(mine.values()))
            row = await (await db.execute("INSERT INTO tcg_trades (from_id, from_name, to_id, to_name, give, want) VALUES ($1, $2, $3, $4, $5, '{}') RETURNING id",
                                          (str(from_id), from_name, target["id"], target["name"], give))).fetchone()
    logger.info(f"🔁 [TCG] {from_name} propose {len(give)} carte(s) à {target['name']}.")
    asyncio.create_task(_notify(f"🔁 @{target['name']}, {from_name} te propose un échange de cartes ! Réponds sur fel-x.icu/boosters (onglet Échanges)."))
    return {"id": row["id"], "to": target["name"]}


async def respond(trade_id: int, user_id: str, want: list) -> dict:
    """Étape 2 : B propose ses cartes en retour."""
    await ensure_tables()
    want = check_side(want)
    from app.services.tcg_boosters import _lock
    async with _lock:
        async with get_db_connection() as db:
            await _expire(db)
            t = await (await db.execute("SELECT * FROM tcg_trades WHERE id = $1 AND to_id = $2 AND status = 'pending'", (int(trade_id), str(user_id)))).fetchone()
            if not t:
                raise ValueError("Cet échange n'attend plus ta réponse.")
            if len(await _owned(db, user_id, want)) != len(want):
                raise ValueError("Une des cartes proposées n'est plus dans ta collection.")
            if await is_locked(db, want):
                raise ValueError("Une de ces cartes est déjà dans un autre échange.")
            await db.execute("UPDATE tcg_trades SET want = $1, status = 'answered' WHERE id = $2", (want, t["id"]))
    asyncio.create_task(_notify(f"🔁 @{t['from_name']}, {t['to_name']} a répondu à ta proposition d'échange : valide-la ou refuse sur fel-x.icu/boosters."))
    return {"id": t["id"], "from": t["from_name"]}


async def _resolve(trade_id: int, user_id: str, where: str, status: str) -> dict:
    await ensure_tables()
    async with get_db_connection() as db:
        row = await (await db.execute(f"UPDATE tcg_trades SET status = $1, resolved_at = now() WHERE id = $2 AND ({where}) "
                                      "RETURNING from_name, to_name", (status, int(trade_id), str(user_id)))).fetchone()
    if not row:
        raise ValueError("Cet échange n'est plus en cours.")
    return dict(row)


async def refuse(trade_id: int, user_id: str) -> dict:
    """B décline la proposition, ou A refuse la contre-proposition de B."""
    return await _resolve(trade_id, user_id, "(to_id = $3 AND status = 'pending') OR (from_id = $3 AND status = 'answered')", "refused")


async def cancel(trade_id: int, user_id: str) -> dict:
    """A retire sa proposition, ou B retire sa réponse avant que A ne valide."""
    return await _resolve(trade_id, user_id, "(from_id = $3 AND status = 'pending') OR (to_id = $3 AND status = 'answered')", "cancelled")


async def accept(trade_id: int, user_id: str) -> dict:
    """Étape 3 : A valide l'échange (B a déjà donné son accord en répondant)."""
    await ensure_tables()
    from app.services.tcg_boosters import _lock, check_series
    async with _lock:
        async with get_db_connection() as db:
            await _expire(db)
            t = await (await db.execute("SELECT * FROM tcg_trades WHERE id = $1 AND from_id = $2 AND status = 'answered'",
                                        (int(trade_id), str(user_id)))).fetchone()
            if not t:
                raise ValueError("Cet échange n'attend plus ta validation.")
            give, want = list(t["give"]), list(t["want"])
            if len(await _owned(db, t["from_id"], give)) != len(give) or len(await _owned(db, t["to_id"], want)) != len(want):
                await db.execute("UPDATE tcg_trades SET status = 'failed', note = 'cartes plus disponibles', resolved_at = now() WHERE id = $1", (t["id"],))
                raise ValueError("Une des cartes n'est plus disponible : l'échange est annulé.")
            await db.execute("UPDATE tcg_copies SET owner_id = $1, owner_name = $2, source = 'échange', obtained_at = now() WHERE id = ANY($3::int[])",
                             (t["to_id"], t["to_name"], give))
            await db.execute("UPDATE tcg_copies SET owner_id = $1, owner_name = $2, source = 'échange', obtained_at = now() WHERE id = ANY($3::int[])",
                             (t["from_id"], t["from_name"], want))
            await db.execute("UPDATE tcg_trades SET status = 'accepted', resolved_at = now() WHERE id = $1", (t["id"],))
            await db.execute("UPDATE tcg_trades SET status = 'expired', note = 'cartes échangées ailleurs', resolved_at = now() "
                             "WHERE status IN ('pending', 'answered') AND id <> $1 AND (give && $2::int[] OR want && $2::int[])", (t["id"], give + want))
    logger.info(f"🔁 [TCG] Échange {t['id']} conclu : {t['from_name']} ⇄ {t['to_name']}.")
    for uid in (t["from_id"], t["to_id"]):
        asyncio.create_task(check_series(uid))
    asyncio.create_task(_notify(f"🤝 Échange conclu entre @{t['from_name']} et @{t['to_name']} : {len(give)} carte{'s' if len(give) > 1 else ''} "
                                f"contre {len(want)} ! ➜ fel-x.icu/boosters"))
    return {"from": t["from_name"], "to": t["to_name"], "given": len(give), "received": len(want)}


async def _notify(text: str):
    """Annonce dans le t'chat, seulement pendant le live (pas de messages dans un t'chat vide)."""
    try:
        from app.services import tcg_boosters as B
        if await B._is_live():
            await B._say(text)
    except Exception as e:
        logger.debug(f"[TCG] Annonce d'échange : {e}")


async def list_for(user_id: str) -> dict:
    """Les échanges du viewer : reçus en attente, envoyés en attente, et les 20 derniers terminés, avec les cartes."""
    await ensure_tables()
    from app.services.tcg_boosters import copies_by_id
    async with get_db_connection() as db:
        await _expire(db)
        rows = [dict(r) for r in await (await db.execute(
            "SELECT * FROM tcg_trades WHERE (from_id = $1 OR to_id = $1) AND (status IN ('pending', 'answered') OR resolved_at > now() - interval '30 days') "
            "ORDER BY created_at DESC LIMIT 40", (str(user_id),))).fetchall()]
    ids = list({c for r in rows for c in list(r["give"]) + list(r["want"])})
    cards = {c["copy_id"]: c for c in await copies_by_id(ids)}
    out = {"incoming": [], "outgoing": [], "history": []}
    for r in rows:
        item = {"id": r["id"], "from": r["from_name"], "to": r["to_name"], "status": r["status"], "note": r["note"],
                "created_at": r["created_at"].isoformat(), "give": [cards[c] for c in r["give"] if c in cards],
                "want": [cards[c] for c in r["want"] if c in cards], "mine": r["from_id"] == str(user_id)}
        me_from = r["from_id"] == str(user_id)
        if r["status"] not in OPEN:
            out["history"].append(item)
        elif (r["status"] == "pending" and not me_from) or (r["status"] == "answered" and me_from):
            out["incoming"].append(item)          # c'est à moi d'agir
        else:
            out["outgoing"].append(item)          # j'attends l'autre
    out["history"] = out["history"][:20]
    return out


async def all_trades(limit: int = 100) -> list:
    await ensure_tables()
    async with get_db_connection() as db:
        rows = await (await db.execute("SELECT id, from_name, to_name, array_length(give, 1) AS g, array_length(want, 1) AS w, status, note, created_at, resolved_at "
                                       "FROM tcg_trades ORDER BY created_at DESC LIMIT $1", (limit,))).fetchall()
    return [{**dict(r), "created_at": r["created_at"].isoformat(), "resolved_at": r["resolved_at"] and r["resolved_at"].isoformat()} for r in rows]


async def admin_cancel(trade_id: int):
    async with get_db_connection() as db:
        await db.execute("UPDATE tcg_trades SET status = 'cancelled', note = 'annulé par le streamer', resolved_at = now() WHERE id = $1 AND status IN ('pending', 'answered')",
                         (int(trade_id),))


# ─────────────── dons : transférer la propriété d'exemplaires (avec leur numéro) à un autre viewer ───────────────
# Pas de contrepartie ni d'accord à attendre : les exemplaires changent de main tout de suite. Ils gardent leur numéro
# (n° de série) et leur brillance ; le don apparaît dans l'historique des deux viewers et dans la lignée des 1 of 1.
# Un don ne compte pas comme un échange pour les défis.
GIFT_PER_DAY = 20       # exemplaires offerts par viewer sur 24 h (évite de vider un compte d'un coup)


async def find_recipient(name: str) -> dict:
    """Un collectionneur, ou n'importe quel viewer connu du bot (pour offrir à quelqu'un qui n'a pas encore de cartes)."""
    try:
        return await find_viewer(name)
    except ValueError:
        pass
    clean = (name or "").strip().lstrip("@").lower()
    async with get_db_connection() as db:
        row = await (await db.execute("SELECT twitch_id, username FROM viewers WHERE lower(username) = $1 AND twitch_id IS NOT NULL AND twitch_id <> '' LIMIT 1",
                                      (clean,))).fetchone()
    if not row:
        raise ValueError("Aucun viewer à ce nom.")
    return {"id": str(row["twitch_id"]), "name": row["username"]}


async def gift(from_id: str, to_name: str, cards: list) -> dict:
    await ensure_tables()
    cards = check_side(cards)
    target = await find_recipient(to_name)
    if target["id"] == str(from_id):
        raise ValueError("Tu ne peux pas t'offrir tes propres cartes.")
    if target["id"] == str(settings.TWITCH_BROADCASTER_ID) or T.is_bot_name(target["name"]):
        raise ValueError("Ce compte ne peut pas recevoir de cartes.")
    from app.services.tcg_boosters import _lock, check_series
    async with _lock:
        async with get_db_connection() as db:
            await _expire(db)
            sent = (await (await db.execute("SELECT coalesce(sum(array_length(give, 1)), 0) AS n FROM tcg_trades WHERE from_id = $1 AND status = 'gift' "
                                            "AND created_at > now() - interval '24 hours'", (str(from_id),))).fetchone())["n"]
            if sent + len(cards) > GIFT_PER_DAY:
                raise ValueError(f"Tu peux offrir {GIFT_PER_DAY} cartes par 24 h ; il t'en reste {max(0, GIFT_PER_DAY - sent)}.")
            mine = await _owned(db, from_id, cards)
            if len(mine) != len(cards):
                raise ValueError("Une de ces cartes n'est plus dans ta collection.")
            if await is_locked(db, cards):
                raise ValueError("Une de ces cartes est engagée dans un échange en cours : annule-le d'abord.")
            from_name = next(iter(mine.values()))
            await db.execute("UPDATE tcg_copies SET owner_id = $1, owner_name = $2, source = 'cadeau', obtained_at = now() WHERE id = ANY($3::int[]) AND owner_id = $4",
                             (target["id"], target["name"], cards, str(from_id)))
            await db.execute("INSERT INTO tcg_trades (from_id, from_name, to_id, to_name, give, want, status, resolved_at) "
                             "VALUES ($1, $2, $3, $4, $5, '{}', 'gift', now())", (str(from_id), from_name, target["id"], target["name"], cards))
    logger.info(f"🎁 [TCG] {from_name} offre {len(cards)} carte(s) à {target['name']} (exemplaires {cards}).")
    asyncio.create_task(check_series(target["id"]))
    asyncio.create_task(_notify(f"🎁 {from_name} a offert {len(cards)} carte{'s' if len(cards) > 1 else ''} à @{target['name']} ! ➜ fel-x.icu/boosters"))
    return {"to": target["name"], "given": len(cards)}
