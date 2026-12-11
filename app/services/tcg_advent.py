"""Calendrier de l'Avent TCG (fel-x.icu/avent) : 24 cases, une nouvelle chaque jour de décembre à `hour` h (heure de Paris).

Chaque case donne un booster, des éclats ou une carte précise (choisie dans l'admin). Aucune chance de God Pack :
les boosters du calendrier sont de vrais boosters normaux. Les cases passées restent rattrapables jusqu'au `until` décembre.
Les cases ouvertes comptent pour le trophée « Calendrier complet » (`tcg_advent_days`).
"""
import asyncio
import json
import logging
import random
from datetime import datetime

from app.core.database import get_db_connection
from app.services import tcg_boosters as B
from app.services import tcg_service as T

logger = logging.getLogger("masthbot.tcg")
SOURCE = "calendrier de l'Avent"
DAYS = 24
TYPES = ("booster", "shards", "card", "troll", "coal")
CARD_RARITIES = ("base", "commune", "rare", "epique", "legendaire", "mythique")     # jamais de 1 of 1 (God Packs seulement)
_lock = asyncio.Lock()


def _default_days() -> list:
    out = []
    for d in range(1, DAYS + 1):
        if d == 24:
            out.append({"type": "booster", "kind": "ultimate", "count": 1})
        elif d == 13:                     # pour rire : un doigt d'honneur à la place du cadeau
            out.append({"type": "troll", "kind": "booster", "count": 1})
        elif d in (6, 14, 21):            # cases « carte » : une carte tirée au hasard dans la rareté choisie
            out.append({"type": "card", "rarity": {6: "rare", 14: "epique", 21: "legendaire"}[d], "kind": "xl", "count": 1})
        elif d in (3, 9, 17):
            out.append({"type": "shards", "count": 40 if d < 17 else 80})
        elif d in (12, 19, 23):
            out.append({"type": "booster", "kind": "premium", "count": 1})
        elif d in (5, 10, 15, 20, 22):
            out.append({"type": "booster", "kind": "xl", "count": 1})
        else:
            out.append({"type": "booster", "kind": "booster", "count": 1 if d < 13 else 2})
    return out


DEFAULT = {"enabled": True, "year": 2026, "hour": 10, "until": 26, "catch_up": True, "shuffle": True, "exclusive": True,
           "complete": {"kind": "", "count": 1}, "days": _default_days()}     # plus de bonus 24/24 (retiré à la demande)


async def ensure_tables():
    async with get_db_connection() as db:
        await db.execute("CREATE TABLE IF NOT EXISTS tcg_advent_config (id INTEGER PRIMARY KEY, data TEXT NOT NULL DEFAULT '{}')")
        await db.execute("CREATE TABLE IF NOT EXISTS tcg_advent_claims (owner_id TEXT NOT NULL, owner_name TEXT NOT NULL DEFAULT '', "
                         "year INTEGER NOT NULL, day INTEGER NOT NULL, reward TEXT NOT NULL DEFAULT '', claimed_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
                         "PRIMARY KEY (owner_id, year, day))")


async def get_config() -> dict:
    await ensure_tables()
    async with get_db_connection() as db:
        row = await (await db.execute("SELECT data FROM tcg_advent_config WHERE id = 1")).fetchone()
    try:
        saved = json.loads(row["data"]) if row else {}
    except Exception:
        saved = {}
    cfg = json.loads(json.dumps(DEFAULT))
    cfg.update({k: v for k, v in saved.items() if k in cfg})
    days = list(cfg.get("days") or [])
    cfg["days"] = (days + DEFAULT["days"][len(days):])[:DAYS]
    for i, d in enumerate(cfg["days"]):             # ancienne config (carte choisie par identifiant) : rareté par défaut de la case
        if d.get("type") == "card" and d.get("rarity") not in CARD_RARITIES:
            d["rarity"] = DEFAULT["days"][i].get("rarity") or "rare"
    return cfg


def clean_config(new: dict) -> dict:
    cfg = json.loads(json.dumps(DEFAULT))
    num = lambda v, lo, hi, d: max(lo, min(hi, int(v))) if str(v).strip().lstrip("-").isdigit() else d
    cfg["enabled"] = bool(new.get("enabled"))
    cfg["catch_up"] = bool(new.get("catch_up"))
    cfg["exclusive"] = bool(new.get("exclusive"))
    cfg["shuffle"] = bool(new.get("shuffle"))
    cfg["year"] = num(new.get("year"), 2025, 2100, DEFAULT["year"])
    cfg["hour"] = num(new.get("hour"), 0, 23, 10)
    cfg["until"] = num(new.get("until"), 24, 31, 26)
    c = new.get("complete") or {}
    cfg["complete"] = {"kind": c.get("kind") if c.get("kind") in B.KINDS else "", "count": num(c.get("count"), 1, 20, 1)}
    days = []
    for i, d in enumerate((new.get("days") or [])[:DAYS]):
        d = d if isinstance(d, dict) else {}
        t = d.get("type") if d.get("type") in TYPES else "booster"
        kind = d.get("kind") if d.get("kind") in B.KINDS and d.get("kind") != "god" else "booster"
        days.append({"type": t, "kind": kind, "count": num(d.get("count"), 1, 10_000 if t == "shards" else 20, 1),
                     "rarity": d.get("rarity") if d.get("rarity") in CARD_RARITIES else "rare"})
    cfg["days"] = (days + DEFAULT["days"][len(days):])[:DAYS]
    return cfg


async def save_config(new: dict) -> dict:
    cfg = clean_config(new)
    await ensure_tables()
    async with get_db_connection() as db:
        await db.execute("INSERT INTO tcg_advent_config (id, data) VALUES (1, $1) ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data",
                         (json.dumps(cfg, ensure_ascii=False),))
    return cfg


def plan(cfg: dict, owner_id: str) -> list:
    """Quel cadeau se cache derrière chaque case pour CE viewer : les cadeaux 1 à 23 sont mélangés différemment pour chacun
    (toujours le même mélange pour un viewer donné), le 24 reste le gros cadeau pour tout le monde."""
    idx = list(range(DAYS - 1))
    if cfg.get("shuffle", True):
        random.Random(f"avent-{cfg['year']}-{owner_id}").shuffle(idx)
    return idx + [DAYS - 1]


SPECIAL_LABELS = {"troll": "Un doigt d'honneur", "coal": "Un morceau de charbon"}


def plan_for(cfg: dict, owner_id: str, opened: dict) -> list:
    """Comme plan(), mais le doigt d'honneur et le charbon tombent toujours sur une case encore fermée (cases 1 à 23),
    tirée au hasard pour ce viewer, tant qu'il ne les a pas eus ; une fois reçus, ils ne reviennent plus.
    opened = {jour: libellé reçu}. Le 24 ne bouge jamais."""
    p = plan(cfg, owner_id)
    if not cfg.get("shuffle", True):
        return p
    received = list(opened.values())
    specials, pending, done = set(), [], []
    for slot, d in enumerate(cfg["days"][:DAYS - 1]):
        lab = SPECIAL_LABELS.get(d.get("type"))
        if not lab:
            continue
        specials.add(slot)
        if lab in received:                  # déjà eu (une fois par case de ce type)
            received.remove(lab); done.append(slot)
        else:
            pending.append(slot)
    taken = set()
    for slot in pending:                     # pas encore eu : sur une case fermée tirée au hasard (choix fixe tant qu'elle reste fermée)
        order = list(range(1, DAYS))
        random.Random(f"avent-{cfg['year']}-{owner_id}-special-{slot}").shuffle(order)
        day = next((n for n in order if n not in opened and n not in taken), None)
        if day is None:
            continue
        taken.add(day)
        i, j = p.index(slot), day - 1
        p[i], p[j] = p[j], p[i]
    for slot in done:                        # déjà eu : s'il est encore derrière une case fermée, un cadeau normal prend sa place
        i = p.index(slot)
        if (i + 1) in opened:
            continue
        j = next((k for k in range(DAYS - 1) if (k + 1) in opened and p[k] not in specials), None)
        if j is not None:
            p[i], p[j] = p[j], p[i]
    return p


def _opens_at(cfg: dict, day: int) -> datetime:
    return datetime(int(cfg["year"]), 12, day, int(cfg["hour"]), tzinfo=B.PARIS)


def _closes_at(cfg: dict) -> datetime:
    return datetime(int(cfg["year"]), 12, int(cfg["until"]), 23, 59, 59, tzinfo=B.PARIS)


def _rname(r: str) -> str:
    return dict((k, n) for k, n, *_ in T.RARITIES).get(r, r)


async def label(d: dict) -> str:
    """Ce que contient une case, en clair (« Booster XL », « 2 × Booster », « 40 éclats », « Carte Félix dans le sapin »)."""
    if d["type"] == "shards":
        return f"{d['count']} éclats"
    if d["type"] == "troll":
        return "Un doigt d'honneur"
    if d["type"] == "coal":
        return "Un morceau de charbon"
    if d["type"] == "card":
        return f"Carte {_rname(d.get('rarity') or 'rare')}"
    name = B.KINDS.get(d.get("kind"), {}).get("name", "Booster")
    return f"{d['count']} × {name}" if int(d.get("count") or 1) > 1 else name


async def state(owner_id: str) -> dict:
    cfg = await get_config()
    now = datetime.now(B.PARIS)
    async with get_db_connection() as db:
        got = {r["day"]: r["reward"] for r in await (await db.execute(
            "SELECT day, reward FROM tcg_advent_claims WHERE owner_id = $1 AND year = $2", (str(owner_id), int(cfg["year"])))).fetchall()}
    closed = now > _closes_at(cfg)
    days = []
    for n in range(1, DAYS + 1):
        opens = _opens_at(cfg, n)
        unlocked = now >= opens
        today = unlocked and (n == DAYS or now < _opens_at(cfg, n + 1))
        claimable = cfg["enabled"] and unlocked and not closed and n not in got and (cfg["catch_up"] or today)
        days.append({"day": n, "unlocked": unlocked, "today": today, "claimed": n in got, "claimable": claimable,
                     "missed": unlocked and n not in got and not claimable, "reward": got.get(n, ""), "opens_at": opens.isoformat()})
    nxt = next((d["opens_at"] for d in days if not d["unlocked"]), None)
    done = len(got)
    return {"enabled": cfg["enabled"], "year": cfg["year"], "hour": cfg["hour"], "until": cfg["until"], "catch_up": cfg["catch_up"],
            "started": now >= _opens_at(cfg, 1), "closed": closed, "next_at": nxt, "days": days, "claimed": done,
            "complete": {"label": (f"{cfg['complete']['count']} × " if cfg["complete"]["count"] > 1 else "") + B.KINDS.get(cfg["complete"]["kind"], {}).get("name", "")
                         if cfg["complete"]["kind"] else "", "done": done >= DAYS}}


async def _name(owner_id: str, login: str) -> str:
    async with get_db_connection() as db:
        row = await (await db.execute("SELECT owner_name FROM tcg_copies WHERE owner_id = $1 AND owner_name <> '' "
                                      "UNION ALL SELECT owner_name FROM tcg_boosters WHERE owner_id = $1 AND owner_name <> '' LIMIT 1", (owner_id,))).fetchone()
    return (row["owner_name"] if row else "") or login or "?"


async def _give(owner_id: str, name: str, d: dict) -> dict:
    """Donne le contenu d'une case. Renvoie {label, card?}."""
    if d["type"] == "troll":                  # rien à gagner : juste un doigt d'honneur en plein écran
        return {"label": "Un doigt d'honneur", "troll": True}
    if d["type"] == "coal":                   # tu as été vilain : un morceau de charbon… qui vaut quand même quelques éclats
        n = max(1, int(d.get("count") or 1))
        async with get_db_connection() as db:
            await db.execute("INSERT INTO tcg_shards (owner_id, owner_name, shards) VALUES ($1, $2, $3) ON CONFLICT (owner_id) DO UPDATE "
                             "SET shards = tcg_shards.shards + EXCLUDED.shards, owner_name = EXCLUDED.owner_name, updated_at = now()",
                             (owner_id, name, n))
        return {"label": "Un morceau de charbon", "coal": n}
    if d["type"] == "shards":
        async with get_db_connection() as db:
            await db.execute("INSERT INTO tcg_shards (owner_id, owner_name, shards) VALUES ($1, $2, $3) ON CONFLICT (owner_id) DO UPDATE "
                             "SET shards = tcg_shards.shards + EXCLUDED.shards, owner_name = EXCLUDED.owner_name, updated_at = now()",
                             (owner_id, name, int(d["count"])))
        return {"label": f"{d['count']} éclats"}
    if d["type"] == "card":                   # une carte au hasard de la rareté choisie (ou juste en dessous si elle est épuisée)
        rarity = d.get("rarity") if d.get("rarity") in CARD_RARITIES else "rare"
        foil = await B.foil_chance()
        async with B._lock:
            async with get_db_connection() as db:
                cid = B._take(await B._pool(db), rarity)
                copy_id = await B._mint(db, cid, owner_id, name, SOURCE, True, foil) if cid else None
        if copy_id:
            card = (await B.copies_by_id([copy_id]) or [None])[0]
            if card:
                return {"label": f"Carte {_rname(card['rarity'])} « {card['title']} »", "card": card}
        logger.warning(f"⚠️ [TCG] Avent : plus aucune carte {rarity} libre, booster à la place.")
    kind = d.get("kind") if d.get("kind") in B.KINDS and d.get("kind") != "god" else "booster"
    n = max(1, int(d.get("count") or 1))
    await B.grant_booster(owner_id, name, kind, SOURCE, n)       # booster normal : aucune chance de God Pack
    nm = B.KINDS[kind]["name"]
    return {"label": f"{n} × {nm}" if n > 1 else nm, "booster": True}


async def exclusive_card(year: int) -> dict | None:
    """La carte exclusive du calendrier (statut « avent », ref « avent-ANNÉE ») : offerte EN PLUS de la case du 24."""
    async with get_db_connection() as db:
        r = await (await db.execute("SELECT id, title FROM tcg_cards WHERE status = 'avent' AND ref = $1", (f"avent-{int(year)}",))).fetchone()
    return dict(r) if r else None


async def _give_exclusive(owner_id: str, name: str, year: int) -> dict | None:
    c = await exclusive_card(year)
    if not c:
        return None
    async with get_db_connection() as db:
        if await (await db.execute("SELECT 1 FROM tcg_copies WHERE card_id = $1 AND owner_id = $2", (c["id"], owner_id))).fetchone():
            return None                                  # une seule par viewer
    async with B._lock:
        async with get_db_connection() as db:
            copy_id = await B._mint(db, c["id"], owner_id, name, SOURCE, True)
    return (await B.copies_by_id([copy_id]) or [None])[0]


async def claim(owner_id: str, login: str, day: int) -> dict:
    owner_id, day = str(owner_id), int(day)
    if not 1 <= day <= DAYS:
        raise ValueError("Cette case n'existe pas.")
    async with _lock:                                   # deux clics d'affilée n'ouvrent pas deux fois la même case
        cfg = await get_config()
        st = await state(owner_id)
        if not cfg["enabled"]:
            raise ValueError("Le calendrier de l'Avent est fermé.")
        d = st["days"][day - 1]
        if d["claimed"]:
            raise ValueError("Tu as déjà ouvert cette case !")
        if not d["unlocked"]:
            raise ValueError(f"Patience : la case {day} s'ouvre le {day} décembre à {cfg['hour']} h !")
        if not d["claimable"]:
            raise ValueError("Trop tard pour cette case : le calendrier est terminé." if st["closed"] else "Cette case ne peut plus être ouverte.")
        name = await _name(owner_id, login)
        async with get_db_connection() as db:
            opened = {r["day"]: r["reward"] for r in await (await db.execute(
                "SELECT day, reward FROM tcg_advent_claims WHERE owner_id = $1 AND year = $2", (owner_id, int(cfg["year"])))).fetchall()}
        got = await _give(owner_id, name, cfg["days"][plan_for(cfg, owner_id, opened)[day - 1]])
        async with get_db_connection() as db:
            await db.execute("INSERT INTO tcg_advent_claims (owner_id, owner_name, year, day, reward) VALUES ($1, $2, $3, $4, $5)",
                             (owner_id, name, int(cfg["year"]), day, got["label"]))
        logger.info(f"🎄 [TCG] {name} ouvre la case {day} du calendrier de l'Avent : {got['label']}.")
        exclusive = None
        if day == DAYS and cfg.get("exclusive"):         # le 24 : la carte exclusive du calendrier en plus
            try:
                exclusive = await _give_exclusive(owner_id, name, int(cfg["year"]))
            except Exception as e:
                logger.error(f"❌ [TCG] Avent, carte exclusive : {e}")
        bonus = None
        if st["claimed"] + 1 >= DAYS and cfg["complete"]["kind"]:
            bonus = await _give(owner_id, name, {"type": "booster", "kind": cfg["complete"]["kind"], "count": cfg["complete"]["count"]})
        troll_n = (list(opened.values()).count(SPECIAL_LABELS["troll"]) + 1) if got.get("troll") else 0     # 1er ou 2e doigt d'honneur
        if d["today"] and got.get("troll"):      # seul le doigt d'honneur est annoncé dans le t'chat (les autres cases restent discrètes)
            try:
                if await B._is_live():
                    if troll_n >= 2:
                        await B._say(f"🖕🖕 {name} ouvre la case {day} du calendrier de l'Avent… et se prend un DEUXIÈME doigt d'honneur. Et bien oui, j'ai deux mains, tu croyais quoi ? (fel-x.icu/avent)")
                    else:
                        await B._say(f"🖕 {name} ouvre la case {day} du calendrier de l'Avent… et se prend un doigt d'honneur. Tu l'as sans doute mérité ! (fel-x.icu/avent)")
            except Exception as e:
                logger.error(f"❌ [TCG] Avent, annonce : {e}")
    return {"day": day, "reward": got["label"], "card": got.get("card"), "exclusive": exclusive, "bonus": bonus and bonus["label"], "troll": troll_n, "coal": got.get("coal") or 0,
            "state": await state(owner_id), "boosters": await B.list_boosters(owner_id)}


async def admin_stats() -> dict:
    cfg = await get_config()
    async with get_db_connection() as db:
        per_day = {r["day"]: r["n"] for r in await (await db.execute(
            "SELECT day, count(*) AS n FROM tcg_advent_claims WHERE year = $1 GROUP BY day", (int(cfg["year"]),))).fetchall()}
        people = (await (await db.execute("SELECT count(DISTINCT owner_id) AS n FROM tcg_advent_claims WHERE year = $1", (int(cfg["year"]),))).fetchone())["n"]
        full = (await (await db.execute("SELECT count(*) AS n FROM (SELECT owner_id FROM tcg_advent_claims WHERE year = $1 GROUP BY owner_id "
                                        "HAVING count(*) >= $2) x", (int(cfg["year"]), DAYS))).fetchone())["n"]
    labels = [await label(d) for d in cfg["days"]]
    return {"per_day": per_day, "people": people, "complete": full, "labels": labels}
