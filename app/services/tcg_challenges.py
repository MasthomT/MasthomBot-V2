"""Défis de la semaine du TCG Fel-X.

Chaque lundi à 10 h (heure de Paris), quelques défis sont tirés dans une liste réglable depuis l'admin.
La progression se calcule à partir de ce que le jeu enregistre déjà (boosters ouverts, drops, recyclages,
fusions, échanges…) : aucune mécanique existante n'est modifiée. Le viewer récupère sa récompense sur le site.
"""
import asyncio
import json
import logging
import random
from datetime import datetime, timedelta

from app.core.database import get_db_connection
from app.services import tcg_boosters as B

logger = logging.getLogger("masthbot.tcg")

_HIGH = "('epique', 'legendaire', 'mythique', 'unique')"
_TOP = "('legendaire', 'mythique', 'unique')"
_SHOWN = "k.revealed IS NOT FALSE"

# ce que l'on peut compter : libellé (au singulier / au pluriel) et requête ($1 viewer, $2 début, $3 fin de la semaine)
METRICS = {
    "boosters": ("Ouvrir {n} booster", "Ouvrir {n} boosters",
                 "SELECT count(*) AS n FROM tcg_boosters WHERE owner_id = $1 AND opened_at >= $2 AND opened_at < $3"),
    "daily": ("Récupérer ton booster gratuit du jour", "Récupérer ton booster gratuit {n} jours",
              f"SELECT count(*) AS n FROM tcg_boosters WHERE owner_id = $1 AND source = '{B.DAILY_SOURCE}' AND created_at >= $2 AND created_at < $3"),
    "live": ("Prendre le Booster du jour pendant un live", "Prendre le Booster du jour pendant {n} lives",
             "SELECT count(*) AS n FROM tcg_boosters WHERE owner_id = $1 AND source = 'récompense du jour' AND created_at >= $2 AND created_at < $3"),
    "drops": ("Gagner une carte sauvage (!droptcg)", "Gagner {n} cartes sauvages (!droptcg)",
              f"SELECT count(*) AS n FROM tcg_copies k WHERE k.owner_id = $1 AND k.source = 'drop' AND k.obtained_at >= $2 AND k.obtained_at < $3"),
    "recycle": ("Recycler un double", "Recycler {n} doubles",
                "SELECT count(*) AS n FROM tcg_recycled WHERE owner_id = $1 AND created_at >= $2 AND created_at < $3"),
    "fusion": ("Faire une fusion", "Faire {n} fusions",
               "SELECT count(*) AS n FROM tcg_fusions WHERE owner_id = $1 AND created_at >= $2 AND created_at < $3"),
    "trade": ("Conclure un échange", "Conclure {n} échanges",
              "SELECT count(*) AS n FROM tcg_trades WHERE (from_id = $1 OR to_id = $1) AND status = 'accepted' AND resolved_at >= $2 AND resolved_at < $3"),
    "foil": ("Obtenir une carte brillante", "Obtenir {n} cartes brillantes",
             f"SELECT count(*) AS n FROM tcg_copies k WHERE k.owner_id = $1 AND k.foil AND {_SHOWN} AND k.obtained_at >= $2 AND k.obtained_at < $3"),
    "epique": ("Obtenir une Épique (ou mieux)", "Obtenir {n} Épiques (ou mieux)",
               f"SELECT count(*) AS n FROM tcg_copies k JOIN tcg_cards c ON c.id = k.card_id WHERE k.owner_id = $1 AND {_SHOWN} "
               f"AND c.rarity IN {_HIGH} AND c.status <> 'avent' AND k.obtained_at >= $2 AND k.obtained_at < $3"),
    "legendaire": ("Obtenir une Légendaire (ou mieux)", "Obtenir {n} Légendaires (ou mieux)",
                   f"SELECT count(*) AS n FROM tcg_copies k JOIN tcg_cards c ON c.id = k.card_id WHERE k.owner_id = $1 AND {_SHOWN} "
                   f"AND c.rarity IN {_TOP} AND c.status <> 'avent' AND k.obtained_at >= $2 AND k.obtained_at < $3"),
    "new": ("Découvrir une nouvelle carte", "Découvrir {n} nouvelles cartes",
            f"SELECT count(DISTINCT k.card_id) AS n FROM tcg_copies k WHERE k.owner_id = $1 AND {_SHOWN} AND k.obtained_at >= $2 AND k.obtained_at < $3 "
            "AND NOT EXISTS (SELECT 1 FROM tcg_copies o WHERE o.owner_id = k.owner_id AND o.card_id = k.card_id AND o.obtained_at < $2)"),
    "series": ("Compléter une série", "Compléter {n} séries",
               "SELECT count(*) AS n FROM tcg_series_done WHERE owner_id = $1 AND completed_at >= $2 AND completed_at < $3"),
    "advent": ("Ouvrir une case du calendrier de l'Avent", "Ouvrir {n} cases du calendrier de l'Avent",
               "SELECT count(*) AS n FROM tcg_advent_claims WHERE owner_id = $1 AND claimed_at >= $2 AND claimed_at < $3"),
    # ── activités DANS le t'chat (pendant les lives) ──
    "chat": ("Écrire un message dans le t'chat pendant le live", "Écrire {n} messages dans le t'chat pendant le live",
             "SELECT coalesce(sum(n), 0) AS n FROM tcg_chat_counts WHERE owner_id = $1 AND kind = 'msg' AND hour >= $2 AND hour < $3"),
    "emotes": ("Utiliser une emote de la chaîne dans le t'chat", "Utiliser {n} emotes de la chaîne dans le t'chat",
               "SELECT coalesce(sum(n), 0) AS n FROM tcg_chat_counts WHERE owner_id = $1 AND kind = 'emote' AND hour >= $2 AND hour < $3"),
    "commands": ("Utiliser une commande du t'chat", "Utiliser {n} commandes du t'chat",
                 "SELECT coalesce(sum(n), 0) AS n FROM tcg_chat_counts WHERE owner_id = $1 AND kind = 'cmd' AND hour >= $2 AND hour < $3"),
    "lives": ("Écrire dans le t'chat pendant un live", "Écrire dans le t'chat pendant {n} lives différents",
              "SELECT count(DISTINCT live_id) AS n FROM tcg_talkers WHERE user_id = $1 AND first_at >= $2 AND first_at < $3"),
    "podium": ("Faire First, Deuz ou Troiz", "Faire First, Deuz ou Troiz {n} fois",
               "SELECT count(*) AS n FROM tcg_boosters WHERE owner_id = $1 AND source LIKE 'podium %' AND created_at >= $2 AND created_at < $3"),
}

# défis qui n'ont de sens qu'à certaines dates : ils ne sont tirés que si la période les rend possibles
SEASONAL = {"advent"}

DEFAULT = {
    "enabled": True,
    "per_week": 3,
    "bonus": "premium",               # tous les défis de la semaine réussis : un booster en plus ("" = rien)
    "pool": [
        {"id": "boosters10", "metric": "boosters", "target": 10, "reward": "xl", "shards": 0, "enabled": True},
        {"id": "daily5", "metric": "daily", "target": 5, "reward": "xl", "shards": 0, "enabled": True},
        {"id": "live3", "metric": "live", "target": 3, "reward": "xl", "shards": 0, "enabled": True},
        {"id": "drop1", "metric": "drops", "target": 1, "reward": "", "shards": 100, "enabled": True},
        {"id": "recycle10", "metric": "recycle", "target": 10, "reward": "", "shards": 150, "enabled": True},
        {"id": "fusion1", "metric": "fusion", "target": 1, "reward": "premium", "shards": 0, "enabled": True},
        {"id": "trade1", "metric": "trade", "target": 1, "reward": "premium", "shards": 0, "enabled": True},
        {"id": "foil1", "metric": "foil", "target": 1, "reward": "xl", "shards": 0, "enabled": True},
        {"id": "epique3", "metric": "epique", "target": 3, "reward": "xl", "shards": 0, "enabled": True},
        {"id": "legendaire1", "metric": "legendaire", "target": 1, "reward": "premium", "shards": 0, "enabled": True},
        {"id": "new25", "metric": "new", "target": 25, "reward": "xl", "shards": 0, "enabled": True},
        {"id": "series1", "metric": "series", "target": 1, "reward": "premium", "shards": 0, "enabled": True},
        {"id": "advent5", "metric": "advent", "target": 5, "reward": "premium", "shards": 0, "enabled": True},
        {"id": "chat100", "metric": "chat", "target": 100, "reward": "xl", "shards": 0, "enabled": True},
        {"id": "emotes30", "metric": "emotes", "target": 30, "reward": "xl", "shards": 0, "enabled": True},
        {"id": "lives3", "metric": "lives", "target": 3, "reward": "premium", "shards": 0, "enabled": True},
        {"id": "podium1", "metric": "podium", "target": 1, "reward": "xl", "shards": 0, "enabled": True},
    ],
}

# défis du jour : plus petits, plus vite faits, récompenses plus modestes (les défis liés au live sont coupés : il n'y a pas live tous les jours)
DEFAULT_DAY = {
    "enabled": True,
    "per_week": 2,                    # ici : nombre de défis par JOUR (même nom de champ pour garder un seul format)
    "bonus": "",
    "pool": [
        {"id": "jboosters3", "metric": "boosters", "target": 3, "reward": "booster", "shards": 0, "enabled": True},
        {"id": "jdaily1", "metric": "daily", "target": 1, "reward": "", "shards": 30, "enabled": True},
        {"id": "jrecycle3", "metric": "recycle", "target": 3, "reward": "", "shards": 40, "enabled": True},
        {"id": "jnew5", "metric": "new", "target": 5, "reward": "booster", "shards": 0, "enabled": True},
        {"id": "jepique1", "metric": "epique", "target": 1, "reward": "", "shards": 50, "enabled": True},
        {"id": "jfusion1", "metric": "fusion", "target": 1, "reward": "xl", "shards": 0, "enabled": True},
        {"id": "jdrop1", "metric": "drops", "target": 1, "reward": "booster", "shards": 0, "enabled": False},
        {"id": "jlive1", "metric": "live", "target": 1, "reward": "", "shards": 50, "enabled": False},
        {"id": "jadvent1", "metric": "advent", "target": 1, "reward": "", "shards": 40, "enabled": True},
        {"id": "jchat20", "metric": "chat", "target": 20, "reward": "booster", "shards": 0, "enabled": True},
        {"id": "jemotes5", "metric": "emotes", "target": 5, "reward": "", "shards": 40, "enabled": True},
        {"id": "jcommands3", "metric": "commands", "target": 3, "reward": "", "shards": 30, "enabled": True},
        {"id": "jpodium1", "metric": "podium", "target": 1, "reward": "booster", "shards": 0, "enabled": False},
    ],
}

# les deux rythmes : réglages, table des tirages, préfixe des récompenses récupérées (même table, sans mélange possible)
PERIODS = {
    "week": {"key": "challenges", "default": DEFAULT, "table": "tcg_challenge_weeks", "prefix": "", "name": "de la semaine"},
    "day": {"key": "challenges_daily", "default": DEFAULT_DAY, "table": "tcg_challenge_days", "prefix": "j:", "name": "du jour"},
}

_ready = False
_lock = asyncio.Lock()


def _p(period: str) -> dict:
    if period not in PERIODS:
        raise ValueError("Rythme de défis inconnu.")
    return PERIODS[period]


async def ensure_tables():
    global _ready
    if _ready:
        return
    await B.ensure_tables()
    async with get_db_connection() as db:
        await db.execute("CREATE TABLE IF NOT EXISTS tcg_challenge_weeks (week DATE PRIMARY KEY, ids TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now())")
        await db.execute("CREATE TABLE IF NOT EXISTS tcg_challenge_days (week DATE PRIMARY KEY, ids TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now())")
        # activité dans le t'chat pendant les lives, par viewer et par heure (msg = message, emote = emote de la chaîne, cmd = commande)
        await db.execute("CREATE TABLE IF NOT EXISTS tcg_chat_counts (owner_id TEXT NOT NULL, hour TIMESTAMPTZ NOT NULL, kind TEXT NOT NULL, "
                         "n INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (owner_id, hour, kind))")
        # week = date du début de la période (le lundi pour la semaine, le jour pour les défis du jour, avec cid préfixé « j: »)
        await db.execute("CREATE TABLE IF NOT EXISTS tcg_challenge_claims (owner_id TEXT NOT NULL, week DATE NOT NULL, cid TEXT NOT NULL, "
                         "reward TEXT NOT NULL DEFAULT '', claimed_at TIMESTAMPTZ NOT NULL DEFAULT now(), PRIMARY KEY (owner_id, week, cid))")
    _ready = True


WEEK_HOUR = 10          # les défis changent à 10 h (heure de Paris), comme le booster gratuit du jour ; le lundi pour ceux de la semaine


def week_bounds(now: datetime | None = None) -> tuple:
    """Début (lundi 10 h, heure de Paris) et fin de la semaine de défis en cours."""
    now = (now or datetime.now(B.PARIS)).astimezone(B.PARIS)
    shifted = now - timedelta(hours=WEEK_HOUR)              # avant lundi 10 h : c'est encore la semaine d'avant
    monday = (shifted - timedelta(days=shifted.weekday())).date()
    start = datetime(monday.year, monday.month, monday.day, WEEK_HOUR, tzinfo=B.PARIS)
    return start, start + timedelta(days=7)


def day_bounds(now: datetime | None = None) -> tuple:
    """Début (10 h, heure de Paris) et fin de la journée de défis en cours."""
    now = (now or datetime.now(B.PARIS)).astimezone(B.PARIS)
    d = (now - timedelta(hours=WEEK_HOUR)).date()           # avant 10 h : c'est encore la journée d'hier
    start = datetime(d.year, d.month, d.day, WEEK_HOUR, tzinfo=B.PARIS)
    nxt = d + timedelta(days=1)
    return start, datetime(nxt.year, nxt.month, nxt.day, WEEK_HOUR, tzinfo=B.PARIS)


def bounds(period: str = "week", now: datetime | None = None) -> tuple:
    return day_bounds(now) if period == "day" else week_bounds(now)


# ─────────────────────────── réglages ───────────────────────────
async def get_config(period: str = "week") -> dict:
    P = _p(period)
    cfg = json.loads(json.dumps(P["default"]))
    saved = (await B.get_config()).get(P["key"])
    if isinstance(saved, dict):
        cfg.update({k: v for k, v in saved.items() if k in cfg})
    return cfg


def clean_config(new: dict) -> dict:
    kind = lambda v: v if v in B.KINDS else ""
    pool, seen = [], set()
    for i, c in enumerate(new.get("pool") or []):
        if not isinstance(c, dict) or c.get("metric") not in METRICS:
            continue
        cid = "".join(ch for ch in str(c.get("id") or "") if ch.isalnum())[:30] or f"d{i + 1}"
        while cid in seen:
            cid += "x"
        seen.add(cid)
        pool.append({"id": cid, "metric": c["metric"], "target": max(1, min(1000, int(c.get("target") or 1))), "reward": kind(c.get("reward")),
                     "shards": max(0, min(100_000, int(c.get("shards") or 0))), "enabled": bool(c.get("enabled"))})
    return {"enabled": bool(new.get("enabled")), "per_week": max(1, min(6, int(new.get("per_week") or 3))),
            "bonus": kind(new.get("bonus")), "pool": pool}


async def save_config(new: dict, period: str = "week") -> dict:
    P = _p(period)
    full = await B.get_config()
    full[P["key"]] = clean_config(new)
    await B.save_config(full)
    return full[P["key"]]


async def _possible_metrics(start: datetime, end: datetime) -> set:
    """Les défis réalisables pendant la période (le calendrier de l'Avent n'existe que début décembre)."""
    ok = set(METRICS) - SEASONAL
    try:
        from app.services import tcg_advent as A
        acfg = await A.get_config()
        y = int(acfg["year"])
        a0 = datetime(y, 12, 1, 0, 0, tzinfo=B.PARIS)
        a1 = datetime(y, 12, min(31, int(acfg.get("until") or A.DAYS)), 23, 59, tzinfo=B.PARIS)
        if acfg["enabled"] and start < a1 and end > a0:
            ok.add("advent")
    except Exception as e:
        logger.warning(f"⚠️ [TCG] Défis : calendrier de l'Avent illisible ({e})")
    return ok


# ─────────────────────────── activité dans le t'chat ───────────────────────────
_emote_ids: dict = {"ids": set(), "read": 0.0}


async def _channel_emotes() -> set:
    """Les emotes de la chaîne (celles qui ont une carte Emote), relues toutes les 10 minutes."""
    import time
    if time.time() - _emote_ids["read"] > 600:
        try:
            async with get_db_connection() as db:
                _emote_ids["ids"] = {r["ref"] for r in await (await db.execute(
                    "SELECT ref FROM tcg_cards WHERE type = 'emote' AND ref IS NOT NULL")).fetchall()}
        except Exception as e:
            logger.debug(f"[TCG] Emotes de la chaîne : {e}")
        _emote_ids["read"] = time.time()
    return _emote_ids["ids"]


async def note_chat(user_id: str, name: str, content: str, emotes_tag: str, is_live: bool | None = None):
    """Compte l'activité d'un viewer dans le t'chat pendant un live (pour les défis du t'chat)."""
    from app.core.config import settings
    from app.services import tcg_service as T
    uid = str(user_id or "")
    if not uid or uid == str(settings.TWITCH_BROADCASTER_ID) or T.is_bot_name(name or ""):
        return
    is_cmd = (content or "").lstrip().startswith("!")
    all_emotes = T.emote_counts(emotes_tag or "")
    try:   # trophées Langage des Signes / Mr. & Mrs. Robot : toutes les emotes et commandes, live ou pas
        if is_cmd or all_emotes:
            async with get_db_connection() as db:
                await db.execute("UPDATE viewers SET emotes_global = COALESCE(emotes_global, 0) + $2, commands_global = COALESCE(commands_global, 0) + $3 "
                                 "WHERE twitch_id = $1", (uid, sum(all_emotes.values()), 1 if is_cmd else 0))
    except Exception as e:
        logger.debug(f"[TROPHÉES] Emotes / commandes : {e}")
    if is_live is None:
        is_live = bool(await B._live_id())
    if not is_live:
        return
    try:
        await ensure_tables()
        counts = {"cmd" if is_cmd else "msg": 1}
        mine = await _channel_emotes()
        em = sum(n for eid, n in all_emotes.items() if eid in mine)
        if em:
            counts["emote"] = em
        hour = datetime.now(B.PARIS).replace(minute=0, second=0, microsecond=0)
        async with get_db_connection() as db:
            from app.repositories import viewer_repo
            await viewer_repo.bump_session(db, uid, messages=1)          # trophée Spammeur Fou : messages pendant ce live
            for kind, n in counts.items():
                await db.execute("INSERT INTO tcg_chat_counts (owner_id, hour, kind, n) VALUES ($1, $2, $3, $4) ON CONFLICT (owner_id, hour, kind) "
                                 "DO UPDATE SET n = tcg_chat_counts.n + EXCLUDED.n", (uid, hour, kind, n))
    except Exception as e:
        logger.debug(f"[TCG] Activité du t'chat : {e}")


def label(c: dict) -> str:
    one, many, _ = METRICS[c["metric"]]
    return (one if c["target"] == 1 else many).format(n=c["target"])


def reward_label(c: dict) -> str:
    parts = ([B.KINDS[c["reward"]]["name"]] if c.get("reward") in B.KINDS else []) + ([f"{c['shards']} éclats"] if c.get("shards") else [])
    return " + ".join(parts)


# ─────────────────────────── les défis en cours ───────────────────────────
async def week_ids(cfg: dict, start: datetime, redraw: bool = False, force: list | None = None, period: str = "week") -> list:
    """Les défis de la période : tirés au hasard la première fois (sans reprendre ceux de la période d'avant si possible)."""
    await ensure_tables()
    P = _p(period)
    end = start + (timedelta(days=1) if period == "day" else timedelta(days=7))
    possible = await _possible_metrics(start, end)
    active = [c["id"] for c in cfg["pool"] if c["enabled"] and c["metric"] in possible]
    prev_start = start - (timedelta(days=1) if period == "day" else timedelta(days=7))
    async with get_db_connection() as db:
        if force is not None:
            ids = [i for i in force if i in {c["id"] for c in cfg["pool"]}][:6]
        else:
            row = await (await db.execute(f"SELECT ids FROM {P['table']} WHERE week = $1", (start.date(),))).fetchone()
            if row and not redraw:
                return json.loads(row["ids"])
            prev = await (await db.execute(f"SELECT ids FROM {P['table']} WHERE week = $1", (prev_start.date(),))).fetchone()
            last = set(json.loads(prev["ids"])) if prev else set()
            fresh = [i for i in active if i not in last]
            n = min(cfg["per_week"], len(active))
            ids = random.sample(fresh, min(n, len(fresh)))
            ids += random.sample([i for i in active if i not in ids], n - len(ids))
        await db.execute(f"INSERT INTO {P['table']} (week, ids) VALUES ($1, $2) ON CONFLICT (week) DO UPDATE SET ids = EXCLUDED.ids, created_at = now()",
                         (start.date(), json.dumps(ids)))
    if force is None:
        logger.info(f"🎯 [TCG] Défis {P['name']} du {start:%d/%m} : {', '.join(ids) or 'aucun'}.")
    return ids


async def state(owner_id: str, period: str = "week") -> dict:
    """Les défis en cours pour ce viewer : progression, réussite, récompense déjà récupérée ou non."""
    P = _p(period)
    cfg = await get_config(period)
    start, end = bounds(period)
    out = {"enabled": cfg["enabled"], "period": period, "ends_at": end.isoformat(), "items": [], "bonus": None}
    if not cfg["enabled"]:
        return out
    ids = await week_ids(cfg, start, period=period)
    pool = {c["id"]: c for c in cfg["pool"]}
    async with get_db_connection() as db:
        claimed = {r["cid"] for r in await (await db.execute(
            "SELECT cid FROM tcg_challenge_claims WHERE owner_id = $1 AND week = $2", (str(owner_id), start.date()))).fetchall()}
        for cid in ids:
            c = pool.get(cid)
            if not c:
                continue
            n = int((await (await db.execute(METRICS[c["metric"]][2], (str(owner_id), start, end))).fetchone())["n"] or 0)
            out["items"].append({"id": cid, "label": label(c), "progress": min(n, c["target"]), "target": c["target"],
                                 "done": n >= c["target"], "claimed": P["prefix"] + cid in claimed, "reward": reward_label(c)})
    if cfg["bonus"] in B.KINDS and out["items"]:
        out["bonus"] = {"reward": B.KINDS[cfg["bonus"]]["name"], "done": all(i["done"] for i in out["items"]), "claimed": P["prefix"] + "bonus" in claimed}
    return out


async def claim(owner_id: str, login: str, cid: str, period: str = "week") -> dict:
    """Récupère la récompense d'un défi réussi (ou le bonus quand tous sont réussis)."""
    P = _p(period)
    owner_id = str(owner_id)
    async with _lock:                                   # deux clics d'affilée ne donnent pas deux récompenses
        st = await state(owner_id, period)
        if not st["enabled"]:
            raise ValueError(f"Les défis {P['name']} sont fermés pour le moment.")
        cfg = await get_config(period)
        if cid == "bonus":
            if not st["bonus"] or not st["bonus"]["done"]:
                raise ValueError(f"Réussis d'abord tous les défis {P['name']} !")
            if st["bonus"]["claimed"]:
                raise ValueError("Tu as déjà récupéré ce bonus.")
            reward, shards = cfg["bonus"], 0
        else:
            item = next((i for i in st["items"] if i["id"] == cid), None)
            if not item:
                raise ValueError(f"Ce défi n'est pas au programme {'aujourd’hui' if period == 'day' else 'cette semaine'}.")
            if item["claimed"]:
                raise ValueError("Tu as déjà récupéré cette récompense.")
            if not item["done"]:
                raise ValueError("Ce défi n'est pas encore réussi.")
            c = next(c for c in cfg["pool"] if c["id"] == cid)
            reward, shards = c["reward"], c["shards"]
        start, _ = bounds(period)
        async with get_db_connection() as db:
            row = await (await db.execute("SELECT owner_name FROM tcg_copies WHERE owner_id = $1 AND owner_name <> '' "
                                          "UNION ALL SELECT owner_name FROM tcg_boosters WHERE owner_id = $1 AND owner_name <> '' LIMIT 1", (owner_id,))).fetchone()
            name = (row["owner_name"] if row else "") or login or "?"
            done = await (await db.execute("INSERT INTO tcg_challenge_claims (owner_id, week, cid, reward) VALUES ($1, $2, $3, $4) "
                                           "ON CONFLICT DO NOTHING RETURNING cid", (owner_id, start.date(), P["prefix"] + cid, f"{reward}|{shards}"))).fetchone()
            if not done:
                raise ValueError("Tu as déjà récupéré cette récompense.")
            if shards:
                await db.execute("INSERT INTO tcg_shards (owner_id, owner_name, shards) VALUES ($1, $2, $3) ON CONFLICT (owner_id) DO UPDATE "
                                 "SET shards = tcg_shards.shards + EXCLUDED.shards, owner_name = EXCLUDED.owner_name, updated_at = now()",
                                 (owner_id, name, shards))
        if reward in B.KINDS:
            await B.grant_booster(owner_id, name, reward, (f"défi {P['name']}" if cid != "bonus" else f"bonus des défis {P['name']}"))
        logger.info(f"🎯 [TCG] {name} récupère la récompense du défi {P['name']} « {cid} » : {reward or '-'} {shards or ''}")
    return await state(owner_id, period)


async def admin_state(period: str = "week") -> dict:
    """Pour l'admin : réglages, défis en cours et combien de viewers ont récupéré chaque récompense."""
    P = _p(period)
    cfg = await get_config(period)
    start, end = bounds(period)
    ids = await week_ids(cfg, start, period=period) if cfg["pool"] else []
    async with get_db_connection() as db:
        claims = {}
        for r in await (await db.execute("SELECT cid, count(*) AS n FROM tcg_challenge_claims WHERE week = $1 GROUP BY cid", (start.date(),))).fetchall():
            if (r["cid"].startswith("j:")) == (period == "day"):
                claims[r["cid"][len(P["prefix"]):]] = r["n"]
    return {"period": period, "config": cfg, "week": ids, "week_start": start.isoformat(), "ends_at": end.isoformat(), "claims": claims,
            "metrics": {k: {"one": v[0], "many": v[1]} for k, v in METRICS.items()},
            "kinds": {k: v["name"] for k, v in B.KINDS.items()},
            "labels": {c["id"]: label(c) for c in cfg["pool"]}}
