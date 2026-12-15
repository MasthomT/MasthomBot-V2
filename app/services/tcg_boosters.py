"""TCG Fel-X : boosters, tirages, gains (récompense du jour, podium, subs, bits, raids), drops et ouvertures à l'écran.

- Un booster gagné va dans l'inventaire du viewer (tcg_boosters) ; il l'ouvre sur fel-x.icu ou avec !ouvrir pendant le live.
- Les cartes « à découvrir » (raids, drops) sont des exemplaires non révélés (tcg_copies.revealed = FALSE).
- Tirage : chaque carte suit les chances de rareté ; un booster garantit une rareté minimale sur certaines cartes.
  Une carte dont tous les exemplaires sont distribués ne sort plus ; si toute une rareté est épuisée, on descend d'un cran.
"""
import asyncio
import bisect

import aiohttp
import json
import logging
import random
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo


from app.core.config import settings
from app.core.database import get_db_connection
from app.services import tcg_service as T

logger = logging.getLogger("masthbot.tcg")
PARIS = ZoneInfo("Europe/Paris")

# Boosters : 5 cartes, raretés minimales garanties (une par carte, du plus haut au plus bas)
KINDS = {
    "booster":  {"name": "Booster",          "guarantee": []},
    "xl":       {"name": "Booster XL",       "guarantee": ["rare"]},
    "premium":  {"name": "Booster Premium",  "guarantee": ["epique"]},
    "deluxe":   {"name": "Booster Deluxe",   "guarantee": ["epique", "rare"]},
    "ultimate": {"name": "Booster Ultimate", "guarantee": ["legendaire"]},
    # God Pack : 0,3 % des boosters achetés avec des subs ou des bits ; que des Mythiques, et le SEUL booster où une 1 of 1 peut sortir
    "god":      {"name": "God Pack",         "guarantee": []},
}
GOD_SLOT = "god"           # carte de God Pack : Mythique, ou 1 of 1 avec une petite chance
CARDS_PER_BOOSTER = 5
RECYCLABLE = ("base", "commune", "rare", "epique", "legendaire", "mythique")      # une 1 of 1 n'a jamais de double
TROPHY_TIERS = ("Standard", "Bronze", "Argent", "Or", "Platine", "Diamant")
ORDER = T.RARITY_KEYS                      # base → unique
CHANCE = {r[0]: r[3] for r in T.RARITIES}

DEFAULT_CONFIG = {
    "reward": {"enabled": False, "reward_id": "", "title": "Ouvrir un booster Fel-X", "cost": 2000, "kind": "booster", "cooldown_sec": 60, "max_per_stream": 0,
               # combo : [à partir de N lives de suite, booster] ; en dessous du 1er palier, c'est « kind »
               "combo": [[4, "xl"], [7, "premium"], [10, "deluxe"]],
               "prompt": "Un booster de 5 cartes du TCG Fel-X par live ! Ouvre-le sur fel-x.icu ou avec !ouvrir pendant le live."},
    # récompenses de points de chaîne en plus : des boosters plus rares, plus chers (limite par live et par viewer gérée par Twitch, 0 = sans limite)
    "rewards": [
        {"enabled": False, "reward_id": "", "title": "Booster XL Fel-X", "cost": 5000, "kind": "xl", "per_stream": 1, "cooldown_sec": 300, "max_per_stream": 0,
         "prompt": "Un Booster XL du TCG Fel-X : une carte Rare minimum garantie !"},
        {"enabled": False, "reward_id": "", "title": "Booster Premium Fel-X", "cost": 10000, "kind": "premium", "per_stream": 1, "cooldown_sec": 600, "max_per_stream": 5,
         "prompt": "Un Booster Premium du TCG Fel-X : une carte Épique minimum garantie !"},
        {"enabled": False, "reward_id": "", "title": "Booster Deluxe Fel-X", "cost": 25000, "kind": "deluxe", "per_stream": 1, "cooldown_sec": 900, "max_per_stream": 2,
         "prompt": "Un Booster Deluxe du TCG Fel-X : une Épique et une Rare minimum garanties !"},
    ],
    "podium": {"1": "premium", "2": "xl", "3": "booster"},
    "sub": {"t1": "xl", "t2": "premium", "t3": "deluxe"},
    "trophy": {"Standard": "booster", "Bronze": "booster", "Argent": "xl", "Or": "premium", "Platine": "deluxe", "Diamant": "ultimate"},
    # [à partir de N, booster, combien] : le plus haut palier atteint. Subs offerts comptés en équivalent tier 1 (1 sub = ~5 €).
    # Le nombre suit la quantité : palier 5 subs = 5 Premium → 7 subs = 7 Premium.
    "gifts": [[1, "xl", 1], [5, "premium", 5], [20, "deluxe", 15]],
    "gift_weight": {"t1": 1, "t2": 2, "t3": 5},
    # sapin de Noël du site (secret) : un cadeau par viewer, cliquable jusqu'à `until` inclus ; partage possible dans le salon Discord `discord`
    "sapin": {"enabled": True, "kind": "ultimate", "count": 5, "until": "2026-12-25", "discord": "1579446949621538817"},
    "daily": {"enabled": True, "kind": "booster", "hour": 10, "alert_sec": 60, "combo": [[4, "xl"], [7, "premium"], [10, "deluxe"]]},  # booster gratuit sur fel-x.icu, un par jour, remis à zéro à `hour` h (heure de Paris)     # un sub offert tier 2 compte pour 2 subs tier 1, un tier 3 pour 5 (comme leur prix)
    "bits": [[100, "booster", 1], [300, "xl", 1], [500, "premium", 1], [2500, "deluxe", 2], [5000, "deluxe", 5], [10000, "ultimate", 5]],
    "raid": {"enabled": True, "raider_card_per_viewer": True, "viewer_cards": 3, "window_min": 5},
    "drop": {"enabled": True, "interval_min": 20, "window_sec": 60, "command": "droptcg"},
    "open_command": "ouvrir",
    # God Pack : chance (%) qu'un booster gagné avec un sub, des subs offerts ou des bits soit un God Pack,
    # et chance (%) pour chacune de ses 5 cartes d'être une 1 of 1 au lieu d'une Mythique
    "god_pack": {"chance": 0.3, "unique_chance": 1.0},
    # messages du t'chat quand un viewer prend une récompense booster (Récompenses › Boosters TCG) ; vide = pas de message
    # variables : {user} (pseudo), {booster} (nom du booster), {hint} (comment l'ouvrir)
    "chat_messages": {
        "live": "🃏 @{user} reçoit son {booster} du live ! {hint}",
        "already": "@{user} tu as déjà eu ton booster pendant ce live : reviens au prochain ! (points remboursés)",
        "bought": "🃏 @{user} s'offre un {booster} ! {hint}",
        "failed": "@{user} impossible de te donner ton {booster} pour le moment : points remboursés.",
    },
    # recycler un double : l'exemplaire est détruit (son numéro repart dans les boosters), le viewer gagne des éclats
    "recycle": {"enabled": True, "shards": {"base": 1, "commune": 2, "rare": 5, "epique": 15, "legendaire": 40, "mythique": 100},
                "shop": [[30, "booster"], [100, "xl"]]},
    # exemplaire brillant : tiré au hasard à la création (toutes raretés sauf 1 of 1) ; recyclé, il rapporte « mult » fois plus d'éclats
    "foil": {"chance": 5.0, "mult": 3},
    # heure brillante (lancée depuis l'admin) : chances de brillantes multipliées pendant quelques minutes
    "foil_hour": {"minutes": 15, "mult": 2},
    # série du classeur complétée (toutes les cartes publiées d'une série) : un booster, une seule fois par série
    "series": {"kind": "premium", "min_cards": 5},      # une série ne compte qu'à partir de min_cards cartes publiées
    # fusion : N doubles d'une même carte (on garde toujours un exemplaire, les brillants ne partent pas) → une carte du même type, un cran plus rare
    "fusion": {"enabled": True, "count": 5},
    # quotas de rareté : part minimale (% des cartes publiées) ; en dessous, les meilleures cartes du cran inférieur montent d'un cran
    "quotas": {"enabled": True, **T.QUOTA_DEFAULT},
}

_lock = asyncio.Lock()          # tirages / attributions de numéros de série
_ready = False


# ─────────────────────────── tables & réglages ───────────────────────────
async def ensure_tables():
    global _ready
    if _ready:
        return
    await T.ensure_tables()
    async with get_db_connection() as db:
        await db.execute("ALTER TABLE tcg_copies ADD COLUMN IF NOT EXISTS revealed BOOLEAN NOT NULL DEFAULT TRUE")
        await db.execute("ALTER TABLE tcg_copies ADD COLUMN IF NOT EXISTS foil BOOLEAN NOT NULL DEFAULT FALSE")
        await db.execute("""
            CREATE TABLE IF NOT EXISTS tcg_boosters (
                id SERIAL PRIMARY KEY,
                owner_id TEXT NOT NULL,
                owner_name TEXT NOT NULL DEFAULT '',
                kind TEXT NOT NULL DEFAULT 'booster',
                source TEXT NOT NULL DEFAULT '',
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                opened_at TIMESTAMPTZ,
                cards TEXT NOT NULL DEFAULT '[]'
            )""")
        await db.execute("CREATE INDEX IF NOT EXISTS tcg_boosters_owner ON tcg_boosters (owner_id, opened_at)")
        # God Pack offert par le streamer : caché dans un booster du viewer (il ne le sait qu'à l'ouverture)
        await db.execute("ALTER TABLE tcg_boosters ADD COLUMN IF NOT EXISTS god_secret BOOLEAN NOT NULL DEFAULT FALSE")
        await db.execute("CREATE TABLE IF NOT EXISTS tcg_god_promises (owner_id TEXT PRIMARY KEY, owner_name TEXT NOT NULL DEFAULT '', "
                         "created_at TIMESTAMPTZ NOT NULL DEFAULT now())")
        # 1 of 1 choisie par le streamer, réservée pour ce God Pack (NULL = le hasard habituel)
        await db.execute("ALTER TABLE tcg_boosters ADD COLUMN IF NOT EXISTS god_card INTEGER")
        await db.execute("ALTER TABLE tcg_god_promises ADD COLUMN IF NOT EXISTS god_card INTEGER")
        await db.execute("CREATE TABLE IF NOT EXISTS tcg_config (id INTEGER PRIMARY KEY, data TEXT NOT NULL DEFAULT '{}')")
        await db.execute("INSERT INTO tcg_config (id, data) VALUES (1, '{}') ON CONFLICT (id) DO NOTHING")
        # qui a vraiment parlé (message qui n'est pas une commande) pendant chaque live : giveaway et cadeau à tous
        await db.execute("CREATE TABLE IF NOT EXISTS tcg_shards (owner_id TEXT PRIMARY KEY, owner_name TEXT NOT NULL DEFAULT '', "
                         "shards INTEGER NOT NULL DEFAULT 0, updated_at TIMESTAMPTZ NOT NULL DEFAULT now())")
        await db.execute("CREATE TABLE IF NOT EXISTS tcg_recycled (id SERIAL PRIMARY KEY, owner_id TEXT NOT NULL, owner_name TEXT NOT NULL DEFAULT '', "
                         "card_id INTEGER NOT NULL, serial INTEGER NOT NULL, rarity TEXT NOT NULL, shards INTEGER NOT NULL, "
                         "created_at TIMESTAMPTZ NOT NULL DEFAULT now())")
        await db.execute("ALTER TABLE tcg_recycled ADD COLUMN IF NOT EXISTS foil BOOLEAN NOT NULL DEFAULT FALSE")
        await db.execute("CREATE TABLE IF NOT EXISTS tcg_series_done (owner_id TEXT NOT NULL, series TEXT NOT NULL, owner_name TEXT NOT NULL DEFAULT '', "
                         "completed_at TIMESTAMPTZ NOT NULL DEFAULT now(), PRIMARY KEY (owner_id, series))")
        await db.execute("CREATE TABLE IF NOT EXISTS tcg_fusions (id SERIAL PRIMARY KEY, owner_id TEXT NOT NULL, owner_name TEXT NOT NULL DEFAULT '', "
                         "from_card INTEGER NOT NULL, used INTEGER NOT NULL, to_copy INTEGER, to_card INTEGER, created_at TIMESTAMPTZ NOT NULL DEFAULT now())")
        # vitrine : jusqu'à 3 exemplaires choisis par le viewer, visibles par tous (le reste de la collection reste privé)
        await db.execute("CREATE TABLE IF NOT EXISTS tcg_showcase (owner_id TEXT NOT NULL, slot SMALLINT NOT NULL, copy_id INTEGER NOT NULL, "
                         "PRIMARY KEY (owner_id, slot))")
        await db.execute("CREATE TABLE IF NOT EXISTS tcg_talkers (live_id TEXT NOT NULL, user_id TEXT NOT NULL, user_name TEXT NOT NULL, "
                         "first_at TIMESTAMPTZ NOT NULL DEFAULT now(), PRIMARY KEY (live_id, user_id))")
        # les lives (pour le combo du booster du live) ; les anciens sont retrouvés grâce aux viewers qui ont parlé
        await db.execute("CREATE TABLE IF NOT EXISTS tcg_lives (live_id TEXT PRIMARY KEY, started_at TIMESTAMPTZ NOT NULL)")
        await db.execute("INSERT INTO tcg_lives (live_id, started_at) SELECT live_id, min(first_at) FROM tcg_talkers GROUP BY live_id ON CONFLICT DO NOTHING")
    _ready = True


CHAT_KEYS = ("live", "already", "bought", "failed")


def clean_chat_messages(new: dict) -> dict:
    """Messages du t'chat des récompenses boosters (vide = pas de message)."""
    return {k: str(new.get(k) or "").strip()[:450] for k in CHAT_KEYS}


async def _chat(full: dict, key: str, user: str, kind: str):
    tpl = (full.get("chat_messages") or {}).get(key, DEFAULT_CONFIG["chat_messages"][key])
    if tpl:
        await _say(tpl.replace("{user}", user).replace("{booster}", KINDS[kind]["name"]).replace("{hint}", open_hint(full)).strip())


async def get_config() -> dict:
    await ensure_tables()
    async with get_db_connection() as db:
        row = await (await db.execute("SELECT data FROM tcg_config WHERE id = 1")).fetchone()
    try:
        saved = json.loads(row["data"] or "{}")
    except Exception:
        saved = {}
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    for k, v in saved.items():
        if isinstance(cfg.get(k), dict) and isinstance(v, dict):
            cfg[k].update(v)
        else:
            cfg[k] = v
    return cfg


def _cooldown(value, default) -> int:
    """Délai de récupération global d'une récompense, en secondes (0 = aucun ; Twitch accepte jusqu'à 7 jours)."""
    try:
        return max(0, min(604_800, int(value)))
    except (TypeError, ValueError):
        return int(default or 0)


def clean_config(new: dict, current: dict) -> dict:
    cfg = json.loads(json.dumps(current))
    kind = lambda v: v if v in KINDS else ""          # "" = rien
    if isinstance(new.get("reward"), dict):
        r = new["reward"]
        cfg["reward"].update({
            "enabled": bool(r.get("enabled")), "kind": kind(r.get("kind")) or "booster",
            "title": str(r.get("title") or cfg["reward"]["title"]).strip()[:45],
            "cost": max(1, min(1_000_000, int(r.get("cost") or 1))), "prompt": str(r.get("prompt") or "").strip()[:200],
            "cooldown_sec": _cooldown(r.get("cooldown_sec"), cfg["reward"].get("cooldown_sec", 60)),
            "max_per_stream": max(0, min(1000, int(r.get("max_per_stream") or 0)))})
        if isinstance(r.get("combo"), list):
            tiers = [[max(2, min(1000, int(t[0]))), kind(t[1])] for t in r["combo"] if len(t) >= 2 and kind(t[1])]
            cfg["reward"]["combo"] = sorted({t[0]: t for t in tiers}.values())
    if isinstance(new.get("rewards"), list):
        old = cfg.get("rewards") or DEFAULT_CONFIG["rewards"]
        out = []
        for i, r in enumerate(new["rewards"][:len(DEFAULT_CONFIG["rewards"])]):
            if not isinstance(r, dict):
                continue
            base = old[i] if i < len(old) else DEFAULT_CONFIG["rewards"][i]
            out.append({"enabled": bool(r.get("enabled")), "reward_id": base.get("reward_id", ""),      # l'id vient de Twitch, jamais du formulaire
                        "title": str(r.get("title") or base["title"]).strip()[:45], "kind": kind(r.get("kind")) or base["kind"],
                        "cost": max(1, min(1_000_000, int(r.get("cost") or base["cost"]))),
                        "per_stream": max(0, min(100, int(r.get("per_stream") if r.get("per_stream") not in (None, "") else base["per_stream"]))),
                        "prompt": str(r.get("prompt") or "").strip()[:200],
                        "cooldown_sec": _cooldown(r.get("cooldown_sec"), base.get("cooldown_sec", 0)),
                        "max_per_stream": max(0, min(1000, int(r.get("max_per_stream") or 0)))})
        cfg["rewards"] = out
    if isinstance(new.get("podium"), dict):
        cfg["podium"] = {p: kind(new["podium"].get(p)) for p in ("1", "2", "3")}
    if isinstance(new.get("sub"), dict):
        cfg["sub"] = {t: kind(new["sub"].get(t)) for t in ("t1", "t2", "t3")}
    if isinstance(new.get("daily"), dict):
        cfg["daily"] = {"enabled": bool(new["daily"].get("enabled")), "kind": kind(new["daily"].get("kind")) or "booster",
                        "hour": max(0, min(23, int(new["daily"].get("hour") if new["daily"].get("hour") not in (None, "") else 10))),
                        "alert_sec": max(0, min(600, int(new["daily"].get("alert_sec", cfg["daily"].get("alert_sec", 60)) or 0))),
                        "combo": cfg["daily"].get("combo", DEFAULT_CONFIG["daily"]["combo"])}
        if isinstance(new["daily"].get("combo"), list):
            tiers = [[max(2, min(1000, int(t[0]))), kind(t[1])] for t in new["daily"]["combo"] if len(t) >= 2 and kind(t[1])]
            cfg["daily"]["combo"] = sorted({t[0]: t for t in tiers}.values())
    if isinstance(new.get("sapin"), dict):
        sp = new["sapin"]
        until = str(sp.get("until") or cfg["sapin"]["until"])[:10]
        try:
            datetime.strptime(until, "%Y-%m-%d")
        except ValueError:
            until = cfg["sapin"]["until"]
        chan = "".join(ch for ch in str(sp.get("discord") if sp.get("discord") is not None else cfg["sapin"].get("discord", "")) if ch.isdigit())[:25]
        cfg["sapin"] = {"enabled": bool(sp.get("enabled")), "kind": kind(sp.get("kind")) or "ultimate",
                        "count": max(1, min(20, int(sp.get("count") or 1))), "until": until, "discord": chan}
    if isinstance(new.get("gift_weight"), dict):
        cfg["gift_weight"] = {t: max(1, min(50, int(new["gift_weight"].get(t) or 1))) for t in ("t1", "t2", "t3")}
    if isinstance(new.get("trophy"), dict):
        cfg["trophy"] = {t: kind(new["trophy"].get(t)) for t in TROPHY_TIERS}
    for key in ("gifts", "bits"):
        if isinstance(new.get(key), list):
            tiers = [[max(1, int(t[0])), kind(t[1]), max(1, min(50, int(t[2] if len(t) > 2 and t[2] else 1)))] for t in new[key] if len(t) >= 2 and kind(t[1])]
            cfg[key] = sorted({t[0]: t for t in tiers}.values())
    if isinstance(new.get("raid"), dict):
        r = new["raid"]
        cfg["raid"] = {"enabled": bool(r.get("enabled")), "raider_card_per_viewer": bool(r.get("raider_card_per_viewer")),
                       "viewer_cards": max(0, min(10, int(r.get("viewer_cards") or 0))), "window_min": max(1, min(30, int(r.get("window_min") or 5)))}
    if isinstance(new.get("drop"), dict):
        d = new["drop"]
        cmd = str(d.get("command") or "droptcg").strip().lstrip("!").lower()
        cfg["drop"] = {"enabled": bool(d.get("enabled")), "interval_min": max(2, min(240, int(d.get("interval_min") or 20))),
                       "window_sec": max(10, min(600, int(d.get("window_sec") or 60))), "command": cmd[:25] or "droptcg"}
    if isinstance(new.get("recycle"), dict):
        r = new["recycle"]
        vals = r.get("shards") if isinstance(r.get("shards"), dict) else {}
        shop = [[max(1, int(a)), kind(b)] for a, b in (r.get("shop") or []) if kind(b)]
        cfg["recycle"] = {"enabled": bool(r.get("enabled")),
                          "shards": {k: max(0, min(10_000, int(vals.get(k, cfg["recycle"]["shards"].get(k, 0)) or 0))) for k in RECYCLABLE},
                          "shop": sorted({b: [a, b] for a, b in shop}.values())}
    if isinstance(new.get("foil"), dict):
        f = new["foil"]
        cfg["foil"] = {"chance": round(max(0.0, min(100.0, float(f.get("chance", cfg["foil"]["chance"]) or 0))), 2),
                       "mult": max(1, min(20, int(f.get("mult", cfg["foil"]["mult"]) or 1)))}
    if isinstance(new.get("foil_hour"), dict):
        fh = new["foil_hour"]
        cfg["foil_hour"] = {"minutes": max(1, min(120, int(fh.get("minutes") or cfg["foil_hour"]["minutes"]))),
                            "mult": max(2, min(10, int(fh.get("mult") or cfg["foil_hour"]["mult"])))}
    if isinstance(new.get("fusion"), dict):
        cfg["fusion"] = {"enabled": bool(new["fusion"].get("enabled")), "count": max(2, min(20, int(new["fusion"].get("count") or 5)))}
    if isinstance(new.get("series"), dict):
        cfg["series"] = {"kind": kind(new["series"].get("kind")),
                         "min_cards": max(1, min(500, int(new["series"].get("min_cards") or cfg["series"].get("min_cards") or 5)))}
    if isinstance(new.get("quotas"), dict):
        q = new["quotas"]
        cfg["quotas"] = {"enabled": bool(q.get("enabled")),
                         **{k: round(max(0.0, min(40.0, float(q.get(k, cfg["quotas"].get(k, 0)) or 0))), 1) for k in T.QUOTA_STEPS}}
    if isinstance(new.get("god_pack"), dict):
        g = new["god_pack"]
        cfg["god_pack"] = {"chance": round(max(0.0, min(100.0, float(g.get("chance", cfg["god_pack"]["chance"]) or 0))), 2),
                           "unique_chance": round(max(0.0, min(100.0, float(g.get("unique_chance", cfg["god_pack"]["unique_chance"]) or 0))), 2)}
    if new.get("open_command"):
        cfg["open_command"] = str(new["open_command"]).strip().lstrip("!").lower()[:25] or "ouvrir"
    return cfg


async def save_config(cfg: dict):
    async with get_db_connection() as db:
        await db.execute("UPDATE tcg_config SET data = $1 WHERE id = 1", (json.dumps(cfg, ensure_ascii=False),))


# ─────────────────────────── tirage ───────────────────────────
def pick_rarity(minimum: str = "base", rng=random, unique_chance: float = 1.0) -> str:
    """Rareté d'une carte. Les 1 of 1 ne sortent QUE des God Packs (emplacement GOD_SLOT)."""
    if minimum == GOD_SLOT:
        return "unique" if rng.random() * 100 < unique_chance else "mythique"
    allowed = [r for r in ORDER[ORDER.index(minimum):] if r != "unique"] or ["mythique"]
    total = sum(CHANCE[r] for r in allowed)
    x = rng.random() * total
    for r in allowed:
        x -= CHANCE[r]
        if x < 0:
            return r
    return allowed[-1]


def booster_slots(kind: str) -> list:
    """Rareté minimale de chacune des 5 cartes (les garanties en dernier : la meilleure carte arrive à la fin)."""
    if kind == "god":
        return [GOD_SLOT] * CARDS_PER_BOOSTER
    g = KINDS[kind]["guarantee"]
    return ["base"] * (CARDS_PER_BOOSTER - len(g)) + list(reversed(g))


async def _pool(db) -> dict:
    """Cartes publiées ayant encore des exemplaires libres, par rareté : {rareté: [[id, libres, type, poids]]}."""
    cur = await db.execute("SELECT c.id, c.rarity, c.type, c.ref, (SELECT count(*) FROM tcg_copies k WHERE k.card_id = c.id) AS minted "
                           "FROM tcg_cards c WHERE c.status = 'published'")
    pool = {r: [] for r in ORDER}
    for row in await cur.fetchall():
        free = T.COPIES.get(row["rarity"], 0) - row["minted"]
        if free > 0 and row["rarity"] in pool:
            pool[row["rarity"]].append([row["id"], free, row["type"], card_weight(row["type"], row["ref"])])
    return pool


def card_weight(type_: str, ref) -> float:
    """Les cartes signature de Masthou (« streamer-… ») : une vraie trouvaille, 4 fois moins fréquentes qu'une autre carte."""
    return 0.25 if type_ in ("masthou", "streamer") and str(ref or "").startswith("streamer-") else 1.0


def _take(pool: dict, rarity: str, rng=random, used_types: set | None = None):
    """Prend une carte de cette rareté (ou en dessous si épuisée). Renvoie l'id ou None.
    Diversité : on tire d'abord un TYPE parmi ceux qui ont des cartes à cette rareté (en évitant ceux déjà sortis dans
    le booster), pondéré par la racine de son nombre de cartes, puis une carte de ce type (cartes de Masthou plus rares).
    La rareté, elle, a déjà été tirée avec les vrais taux : elle ne change pas."""
    for r in reversed(ORDER[:ORDER.index(rarity) + 1]):
        cands = [c for c in pool[r] if c[1] > 0]
        if cands:
            by_type = {}
            for c in cands:
                by_type.setdefault(c[2] if len(c) > 2 else None, []).append(c)
            types = sorted(by_type, key=str)
            # poids d'un type = racine de son nombre de cartes (les clips ne remplissent plus tout, mais un type à
            # carte unique comme le Streamer reste rare), divisé par 2 s'il est déjà sorti dans ce booster
            used = used_types or set()
            w = lambda c: c[3] if len(c) > 3 else 1.0
            t = rng.choices(types, weights=[sum(w(c) for c in by_type[x]) ** 0.5 * (0.5 if x in used else 1) for x in types])[0]
            c = rng.choices(by_type[t], weights=[w(c) for c in by_type[t]])[0]
            c[1] -= 1
            if used_types is not None:
                used_types.add(t)
            return c[0]
    return None


# ─────────────────────────── heure brillante ───────────────────────────
foil_hour = {"id": 0, "until": 0.0, "mult": 1, "minutes": 0}


def foil_hour_state() -> dict:
    left = max(0, round(foil_hour["until"] - time.time()))
    return {"active": left > 0, "left": left, "mult": foil_hour["mult"] if left else 1, "minutes": foil_hour["minutes"], "id": foil_hour["id"]}


async def foil_chance() -> float:
    """Chance (en %) qu'un nouvel exemplaire soit brillant, heure brillante comprise."""
    base = float((await get_config())["foil"]["chance"])
    st = foil_hour_state()
    return min(100.0, base * st["mult"]) if st["active"] else base


async def start_foil_hour(minutes: int | None = None, mult: int | None = None) -> dict:
    """Lance l'heure brillante ; minutes / mult (depuis l'admin) sont aussi enregistrés comme nouveaux réglages."""
    if minutes or mult:
        full = await get_config()
        await save_config(clean_config({"foil_hour": {"minutes": minutes or full["foil_hour"]["minutes"], "mult": mult or full["foil_hour"]["mult"]}}, full))
    cfg = (await get_config())["foil_hour"]
    foil_hour.update(id=foil_hour["id"] + 1, until=time.time() + cfg["minutes"] * 60, mult=cfg["mult"], minutes=cfg["minutes"])
    me = foil_hour["id"]
    logger.info(f"✨ [TCG] Heure brillante : ×{cfg['mult']} pendant {cfg['minutes']} min.")
    await _say(f"✨ HEURE BRILLANTE ! Pendant {cfg['minutes']} minutes, {cfg['mult']}× plus de chances d'avoir des cartes brillantes ✦ "
               f"dans les boosters, les drops et les fusions. C'est le moment d'ouvrir vos boosters sur fel-x.icu/boosters !")

    async def _end():
        await asyncio.sleep(cfg["minutes"] * 60 + 1)
        if foil_hour["id"] == me and not foil_hour_state()["active"]:
            await _say("✨ L'heure brillante est terminée ! Les brillantes reprennent leur rareté habituelle.")
    asyncio.create_task(_end())
    return foil_hour_state()


async def stop_foil_hour() -> dict:
    was = foil_hour_state()["active"]
    foil_hour.update(id=foil_hour["id"] + 1, until=0.0, mult=1)
    if was:
        logger.info("✨ [TCG] Heure brillante arrêtée.")
        await _say("✨ L'heure brillante est terminée ! Les brillantes reprennent leur rareté habituelle.")
    return foil_hour_state()


def roll_foil(rarity: str, chance: float, rng=random) -> bool:
    """Exemplaire brillant ? (la 1 of 1 est déjà unique : jamais brillante)"""
    return rarity != "unique" and chance > 0 and rng.random() * 100 < chance


async def _mint(db, card_id: int, owner_id: str, owner_name: str, source: str, revealed: bool, foil_chance: float = 0.0) -> int:
    cur = await db.execute("SELECT serial FROM tcg_copies WHERE card_id = $1", (card_id,))
    used = {r["serial"] for r in await cur.fetchall()}
    c = await (await db.execute("SELECT rarity, status FROM tcg_cards WHERE id = $1", (card_id,))).fetchone()
    rarity = c["rarity"]
    if c["status"] == "avent":                  # exclusive du calendrier de l'Avent : exemplaires illimités, numérotés à la suite
        serial = max(used, default=0) + 1
    else:
        serial = next(n for n in range(1, T.COPIES[rarity] + 1) if n not in used)
    cur = await db.execute("INSERT INTO tcg_copies (card_id, serial, owner_id, owner_name, source, revealed, foil) VALUES ($1, $2, $3, $4, $5, $6, $7) "
                           "RETURNING id", (card_id, serial, owner_id, owner_name, source[:30], revealed, roll_foil(rarity, foil_chance)))
    return (await cur.fetchone())["id"]


async def _reserved_uniques(db) -> dict:
    """1 of 1 réservées pour un God Pack offert pas encore ouvert : {id de carte: viewer}. Personne d'autre ne peut les tirer."""
    rows = await (await db.execute("SELECT god_card, owner_name FROM tcg_boosters WHERE opened_at IS NULL AND god_secret AND god_card IS NOT NULL "
                                   "UNION ALL SELECT god_card, owner_name FROM tcg_god_promises WHERE god_card IS NOT NULL")).fetchall()
    return {r["god_card"]: r["owner_name"] for r in rows}


async def draw_cards(owner_id: str, owner_name: str, minimums: list, source: str, revealed: bool, unique_id: int | None = None) -> list:
    """Tire une carte par rareté minimale et crée les exemplaires. Renvoie les copy_id.
    unique_id : 1 of 1 promise par le streamer, en dernière carte (si elle n'est plus libre : une autre 1 of 1, au hasard)."""
    foil = await foil_chance()
    uc = float(((await get_config()).get("god_pack") or {}).get("unique_chance", 1.0)) if GOD_SLOT in minimums else 0.0
    async with _lock:
        async with get_db_connection() as db:
            pool = await _pool(db)
            ids, used, promised = [], set(), None
            if GOD_SLOT in minimums:
                taken = await _reserved_uniques(db)
                promised = next((c for c in pool["unique"] if c[0] == unique_id), None)
                pool["unique"] = [c for c in pool["unique"] if c[0] not in taken and c[0] != unique_id]
            for i, m in enumerate(minimums):
                if unique_id and i == len(minimums) - 1:
                    card_id = promised[0] if promised else _take(pool, "unique", used_types=used)
                else:
                    card_id = _take(pool, pick_rarity(m, unique_chance=uc), used_types=used)
                if card_id is None:
                    break
                ids.append(await _mint(db, card_id, owner_id, owner_name, source, revealed, foil))
    if len(ids) < len(minimums):
        logger.warning(f"⚠️ [TCG] Plus assez de cartes libres : {len(ids)}/{len(minimums)} tirées pour {owner_name}.")
    return ids


async def copies_by_id(copy_ids: list) -> list:
    if not copy_ids:
        return []
    async with get_db_connection() as db:
        cur = await db.execute("SELECT k.id AS copy_id, k.serial, k.owner_id, k.owner_name AS owner, k.revealed, k.foil, k.obtained_at, c.* "
                               "FROM tcg_copies k JOIN tcg_cards c ON c.id = k.card_id WHERE k.id = ANY($1::int[])", (list(copy_ids),))
        rows = {r["copy_id"]: T.row_to_card(r) for r in await cur.fetchall()}
    return [rows[i] for i in copy_ids if i in rows]


# ─────────────────────────── boosters ───────────────────────────
def open_hint(cfg: dict) -> str:
    """Comment ouvrir un booster qu'on vient de gagner (phrase reprise dans les annonces du t'chat)."""
    return f"Tape !{cfg['open_command']} pour l'ouvrir en live, ou ouvre-le sur fel-x.icu/boosters."


async def grant_booster(owner_id: str, owner_name: str, kind: str, source: str, count: int = 1) -> int:
    if kind not in KINDS or not owner_id or count <= 0:
        return 0
    await ensure_tables()
    async with get_db_connection() as db:
        for _ in range(count):
            row = await (await db.execute("INSERT INTO tcg_boosters (owner_id, owner_name, kind, source) VALUES ($1, $2, $3, $4) RETURNING id",
                                          (str(owner_id), owner_name, kind, source[:40]))).fetchone()
            if row:
                promise = None if kind == "god" else await (await db.execute("DELETE FROM tcg_god_promises WHERE owner_id = $1 RETURNING god_card", (str(owner_id),))).fetchone()
                if promise:
                    await db.execute("UPDATE tcg_boosters SET god_secret = TRUE, god_card = $1 WHERE id = $2", (promise["god_card"], row["id"]))
                    logger.info(f"🌈 [TCG] God Pack promis caché dans le nouveau booster n°{row['id']} de {owner_name}.")
    logger.info(f"🎁 [TCG] {owner_name} gagne {count} × {KINDS[kind]['name']} ({source}).")
    return count


async def grant_hidden_cards(owner_id: str, owner_name: str, count: int, source: str) -> int:
    """Cartes « à découvrir » (raids, drops) : tirées tout de suite, révélées par le viewer sur le site."""
    if count <= 0 or not owner_id:
        return 0
    await ensure_tables()
    return len(await draw_cards(str(owner_id), owner_name, ["base"] * count, source, revealed=False))


async def list_boosters(owner_id: str, opened: bool = False) -> list:
    await ensure_tables()
    async with get_db_connection() as db:
        cur = await db.execute("SELECT id, kind, source, created_at FROM tcg_boosters WHERE owner_id = $1 AND opened_at IS "
                               + ("NOT NULL" if opened else "NULL") + " ORDER BY created_at", (str(owner_id),))
        return [{"id": r["id"], "kind": r["kind"], "name": KINDS.get(r["kind"], {}).get("name", r["kind"]), "source": r["source"],
                 "created_at": r["created_at"].isoformat()} for r in await cur.fetchall()]


async def open_booster(owner_id: str, booster_id: int | None = None) -> dict:
    """Ouvre un booster du viewer (le plus ancien si aucun n'est précisé) : tire les 5 cartes."""
    await ensure_tables()
    async with get_db_connection() as db:
        if booster_id:
            cur = await db.execute("SELECT * FROM tcg_boosters WHERE id = $1 AND owner_id = $2", (int(booster_id), str(owner_id)))
        else:
            cur = await db.execute("SELECT * FROM tcg_boosters WHERE owner_id = $1 AND opened_at IS NULL ORDER BY created_at LIMIT 1", (str(owner_id),))
        b = await cur.fetchone()
        if not b:
            raise ValueError("Aucun booster à ouvrir.")
        if b["opened_at"]:
            raise ValueError("Ce booster est déjà ouvert.")
        cur = await db.execute("UPDATE tcg_boosters SET opened_at = now() WHERE id = $1 AND opened_at IS NULL RETURNING id", (b["id"],))
        if not await cur.fetchone():
            raise ValueError("Ce booster est déjà ouvert.")
    secret = bool(b.get("god_secret")) and b["kind"] != "god"
    kind = "god" if secret else b["kind"]
    ids = await draw_cards(str(owner_id), b["owner_name"], booster_slots(kind), f"booster {kind}", revealed=True,
                           unique_id=b["god_card"] if secret else None)
    if not ids:
        async with get_db_connection() as db:       # rien à tirer (aucune carte publiée) : le booster reste fermé
            await db.execute("UPDATE tcg_boosters SET opened_at = NULL WHERE id = $1", (b["id"],))
        raise ValueError("Aucune carte disponible pour le moment.")
    async with get_db_connection() as db:
        await db.execute("UPDATE tcg_boosters SET cards = $1, kind = $2, god_secret = FALSE WHERE id = $3", (json.dumps(ids), kind, b["id"]))
    asyncio.create_task(check_series(str(owner_id)))
    res = {"booster": {"id": b["id"], "kind": kind, "name": KINDS[kind]["name"]}, "owner": b["owner_name"], "cards": await copies_by_id(ids)}
    if secret:
        res["secret_from"] = b["kind"]      # c'était un booster normal… qui cachait un God Pack
        logger.info(f"🌈 [TCG] {b['owner_name']} ouvre son booster n°{b['id']} : God Pack caché !")
    return res


async def hidden_cards(owner_id: str) -> list:
    """Cartes à découvrir : on ne renvoie que leur origine (le contenu reste caché jusqu'à la révélation)."""
    async with get_db_connection() as db:
        cur = await db.execute("SELECT id, source, obtained_at FROM tcg_copies WHERE owner_id = $1 AND NOT revealed ORDER BY obtained_at", (str(owner_id),))
        return [{"copy_id": r["id"], "source": r["source"], "obtained_at": r["obtained_at"].isoformat()} for r in await cur.fetchall()]


async def reveal(owner_id: str, copy_id: int) -> dict:
    async with get_db_connection() as db:
        cur = await db.execute("UPDATE tcg_copies SET revealed = TRUE WHERE id = $1 AND owner_id = $2 AND NOT revealed RETURNING id",
                               (int(copy_id), str(owner_id)))
        if not await cur.fetchone():
            raise ValueError("Carte introuvable ou déjà découverte.")
    asyncio.create_task(check_series(str(owner_id)))
    return (await copies_by_id([int(copy_id)]))[0]


# ─────────────────────────── classement des collectionneurs ───────────────────────────
# score : chaque carte DIFFÉRENTE vaut selon sa rareté, + un bonus par exemplaire brillant et par série complétée
SCORE_RARITY = {"base": 1, "commune": 2, "rare": 5, "epique": 15, "legendaire": 40, "mythique": 100, "unique": 250, "avent": 24}
SCORE_FOIL, SCORE_SERIES = 10, 200


def collection_score(rarities: list, foils: int, series: int) -> int:
    """rarities = la rareté de chaque carte différente possédée."""
    return sum(SCORE_RARITY.get(r, 0) for r in rarities) + foils * SCORE_FOIL + series * SCORE_SERIES


async def leaderboard() -> list:
    """Tous les collectionneurs, du meilleur score au moins bon : [{owner_id, name, cards, mythics, series, foils, score}]."""
    await ensure_tables()
    async with get_db_connection() as db:
        cur = await db.execute(
            "SELECT k.owner_id, max(k.owner_name) AS name, array_agg(DISTINCT c.id::text || ':' || CASE WHEN c.status = 'avent' THEN 'avent' ELSE c.rarity END) AS cards, "
            "count(*) FILTER (WHERE k.foil) AS foils FROM tcg_copies k JOIN tcg_cards c ON c.id = k.card_id "
            "WHERE k.revealed IS NOT FALSE GROUP BY k.owner_id", ())      # tout le monde, le streamer compris
        rows = [dict(r) for r in await cur.fetchall()]
        series = {r["owner_id"]: r["n"] for r in await (await db.execute(
            "SELECT owner_id, count(*) AS n FROM tcg_series_done GROUP BY 1")).fetchall()}
        # boosters reçus et God Packs (sans ceux retirés : ouverts mais vidés) ; un God Pack caché pas encore ouvert reste secret
        packs = {r["owner_id"]: r for r in await (await db.execute(
            "SELECT owner_id, count(*) AS n, count(*) FILTER (WHERE kind = 'god' AND NOT (opened_at IS NOT NULL AND cards = '[]')) AS gods "
            "FROM tcg_boosters GROUP BY 1")).fetchall()}
        uniques = {r["owner_id"]: r["n"] for r in await (await db.execute(
            "SELECT k.owner_id, count(*) AS n FROM tcg_copies k JOIN tcg_cards c ON c.id = k.card_id "
            "WHERE c.rarity = 'unique' AND k.revealed IS NOT FALSE GROUP BY 1")).fetchall()}
    out = []
    for r in rows:
        rar = [x.split(":", 1)[1] for x in r["cards"]]
        n_series = series.get(r["owner_id"], 0)
        out.append({"owner_id": r["owner_id"], "name": r["name"], "cards": len(rar), "mythics": sum(x in ("mythique", "unique") for x in rar),
                    "series": n_series, "foils": r["foils"], "score": collection_score(rar, r["foils"], n_series),
                    "boosters": int(packs[r["owner_id"]]["n"]) if r["owner_id"] in packs else 0,
                    "gods": int(packs[r["owner_id"]]["gods"]) if r["owner_id"] in packs else 0, "uniques": uniques.get(r["owner_id"], 0)})
    out.sort(key=lambda x: (-x["score"], -x["cards"], x["name"].lower()))
    for i, x in enumerate(out):
        x["rank"] = i + 1
    return out


async def say_rank(user_id: str, display: str):
    """!collection : rang du viewer au classement des collectionneurs."""
    uid = str(user_id)
    if time.time() - _info_last.get("rank" + uid, 0) < 20:
        return
    _info_last["rank" + uid] = time.time()
    board = await leaderboard()
    me = next((x for x in board if x["owner_id"] == uid), None)
    if not me:
        await _say(f"🏆 @{display} tu n'as pas encore de cartes Fel-X : gagne des boosters sur le live pour entrer au classement ! ➜ fel-x.icu/cartes")
        return
    top = board[0]
    lead = "tu es en tête 👑" if me["rank"] == 1 else f"{me['rank']}ᵉ sur {len(board)} (n°1 : {top['name']}, {T.fmt_int(top['score'])} pts)"
    await _say(f"🏆 @{display} : {lead} · score {T.fmt_int(me['score'])} · {me['cards']} cartes différentes, {me['mythics']} Mythique"
               f"{'s' if me['mythics'] > 1 else ''} ou mieux, {me['series']} série{'s' if me['series'] > 1 else ''} complète{'s' if me['series'] > 1 else ''} ➜ fel-x.icu/cartes")


# ─────────────────────────── fusion ───────────────────────────
def fusion_victims(copies: list, count: int) -> list:
    """copies = exemplaires d'UNE carte [{id, serial, foil}] → les `count` à fondre (jamais le gardé ni les brillants), ou [] si pas assez."""
    keep = sorted(copies, key=lambda c: (not c["foil"], c["serial"]))[:1]
    pool = sorted([c for c in copies if c not in keep and not c["foil"]], key=lambda c: -c["serial"])
    return [c["id"] for c in pool[:count]] if len(pool) >= count else []


async def fuse(owner_id: str, card_id: int) -> dict:
    cfg = (await get_config())["fusion"]
    if not cfg["enabled"]:
        raise ValueError("La fusion est fermée pour le moment.")
    await ensure_tables()
    uid, n = str(owner_id), cfg["count"]
    async with _lock:
        async with get_db_connection() as db:
            card = await (await db.execute("SELECT id, type, rarity, title, variant FROM tcg_cards WHERE id = $1", (int(card_id),))).fetchone()
            if not card:
                raise ValueError("Carte introuvable.")
            if card["rarity"] not in ORDER[:ORDER.index("legendaire") + 1]:
                raise ValueError("Les cartes Mythique et 1 of 1 ne fusionnent pas.")
            target = ORDER[ORDER.index(card["rarity"]) + 1]
            rows = [dict(r) for r in await (await db.execute(
                "SELECT id, serial, foil, owner_name FROM tcg_copies WHERE owner_id = $1 AND card_id = $2 AND revealed IS NOT FALSE", (uid, card["id"]))).fetchall()]
            from app.services import tcg_trades
            await tcg_trades.ensure_tables()
            locked = await tcg_trades.locked_copies(db)
            victims = fusion_victims([r for r in rows if r["id"] not in locked], n)
            if not victims:
                raise ValueError(f"Il faut {n} doubles de « {card['title']} » (en plus de l'exemplaire que tu gardes, brillants non comptés).")
            pool = await _pool(db)
            cands = [c for c in pool.get(target, []) if c[2] == card["type"] and c[0] != card["id"]]
            if not cands:
                raise ValueError(f"Aucune carte {T.RARITIES[ORDER.index(target)][1]} de ce type n'est disponible pour la fusion en ce moment.")
            new_card = random.choices([c[0] for c in cands], weights=[c[1] * (c[3] if len(c) > 3 else 1) for c in cands])[0]
            name = rows[0]["owner_name"]
            await db.execute("DELETE FROM tcg_copies WHERE id = ANY($1::int[]) AND owner_id = $2", (victims, uid))
            foil = await foil_chance()
            copy_id = await _mint(db, new_card, uid, name, "fusion", True, foil)
            await db.execute("INSERT INTO tcg_fusions (owner_id, owner_name, from_card, used, to_copy, to_card) VALUES ($1, $2, $3, $4, $5, $6)",
                             (uid, name, card["id"], len(victims), copy_id, new_card))
    logger.info(f"🔥 [TCG] {name} fusionne {len(victims)} × « {card['title']} » → carte {new_card}.")
    asyncio.create_task(check_series(uid))
    return {"used": len(victims), "card": (await copies_by_id([copy_id]))[0]}


# ─────────────────────────── classeur : séries ───────────────────────────
async def _series_counts(db, owner_id: str | None = None):
    """Total de cartes publiées par série, et (si owner_id) les cartes de chaque série que le viewer possède."""
    least = int((await get_config())["series"].get("min_cards") or 1)
    totals = {r["s"]: r["n"] for r in await (await db.execute(
        f"SELECT {T.SERIES_SQL} AS s, count(*) AS n FROM tcg_cards c WHERE c.status = 'published' GROUP BY 1")).fetchall()
              if r["n"] >= least}      # une série trop petite (1 carte…) ne se « complète » pas : elle attend d'avoir assez de cartes
    owned = {}
    if owner_id:
        cur = await db.execute(f"SELECT DISTINCT {T.SERIES_SQL} AS s, c.id FROM tcg_copies k JOIN tcg_cards c ON c.id = k.card_id "
                               "WHERE k.owner_id = $1 AND k.revealed IS NOT FALSE AND c.status = 'published'", (str(owner_id),))
        for r in await cur.fetchall():
            owned.setdefault(r["s"], []).append(r["id"])
    return totals, owned


async def binder(owner_id: str) -> list:
    await ensure_tables()
    async with get_db_connection() as db:
        totals, owned = await _series_counts(db, owner_id)
        done = {r["series"] for r in await (await db.execute("SELECT series FROM tcg_series_done WHERE owner_id = $1", (str(owner_id),))).fetchall()}
        # numéro de chaque carte dans sa série : de la plus rare (n° 1) à la plus basique, puis par ordre de création
        # à rareté égale. On ne renvoie que ceux des cartes possédées.
        num, seen = {}, {}
        for r in await (await db.execute(f"SELECT {T.SERIES_SQL} AS s, c.id FROM tcg_cards c WHERE c.status = 'published' "
                                         "ORDER BY array_position(ARRAY['unique','mythique','legendaire','epique','rare','commune','base'], c.rarity) NULLS LAST, c.id")).fetchall():
            seen[r["s"]] = seen.get(r["s"], 0) + 1
            num[r["id"]] = seen[r["s"]]
    return [{"key": k, "name": name, "total": totals[k], "ids": sorted(owned.get(k, [])), "done": k in done,
             "nums": {str(i): num[i] for i in owned.get(k, []) if i in num}}
            for k, name in T.SERIES.items() if totals.get(k)]


def completed_series(totals: dict, owned: dict) -> set:
    return {k for k, n in totals.items() if n and len(set(owned.get(k, []))) >= n}


async def check_series(owner_id: str):
    """Une série vient d'être complétée : on la note (une seule fois), booster + annonce dans le t'chat."""
    try:
        await ensure_tables()
        async with get_db_connection() as db:
            totals, owned = await _series_counts(db, owner_id)
            full = completed_series(totals, owned)
            if not full:
                return
            name_row = await (await db.execute("SELECT owner_name FROM tcg_copies WHERE owner_id = $1 ORDER BY obtained_at DESC LIMIT 1", (owner_id,))).fetchone()
            name = name_row["owner_name"] if name_row else owner_id
            new = []
            for k in sorted(full):
                cur = await db.execute("INSERT INTO tcg_series_done (owner_id, series, owner_name) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING RETURNING series",
                                       (owner_id, k, name))
                if await cur.fetchone():
                    new.append(k)
        if not new:
            return
        kind = (await get_config())["series"]["kind"]
        for k in new:
            label = T.SERIES.get(k, k)
            if kind:
                await grant_booster(owner_id, name, kind, f"série {label}")
            logger.info(f"📒 [TCG] {name} complète la série {label}.")
            await _say(f"📒 @{name} complète la série « {label} » du classeur Fel-X !" + (f" +1 {KINDS[kind]['name']} 🎁" if kind else "") + " ➜ fel-x.icu/boosters")
    except Exception as e:
        logger.error(f"❌ [TCG] Séries de {owner_id} : {e}")


# ─────────────────────────── vitrine ───────────────────────────
SHOWCASE_MAX = 3


async def showcase_ids(owner_id: str) -> list:
    """Exemplaires en vitrine, dans l'ordre, encore possédés (un exemplaire échangé ou recyclé disparaît tout seul)."""
    await ensure_tables()
    async with get_db_connection() as db:
        cur = await db.execute("SELECT s.copy_id FROM tcg_showcase s JOIN tcg_copies k ON k.id = s.copy_id AND k.owner_id = s.owner_id "
                               "JOIN tcg_cards c ON c.id = k.card_id WHERE s.owner_id = $1 AND k.revealed IS NOT FALSE AND c.status = 'published' "
                               "ORDER BY s.slot", (str(owner_id),))
        return [r["copy_id"] for r in await cur.fetchall()]


async def showcase(owner_id: str) -> list:
    ids = await showcase_ids(owner_id)
    by = {c["copy_id"]: c for c in (await copies_by_id(ids) if ids else [])}
    return [by[i] for i in ids if i in by]


async def set_showcase(owner_id: str, copy_ids: list) -> list:
    ids = list(dict.fromkeys(int(x) for x in copy_ids))
    if len(ids) > SHOWCASE_MAX:
        raise ValueError(f"Ta vitrine peut contenir {SHOWCASE_MAX} cartes au maximum.")
    await ensure_tables()
    async with get_db_connection() as db:
        if ids:
            cur = await db.execute("SELECT k.id FROM tcg_copies k JOIN tcg_cards c ON c.id = k.card_id WHERE k.id = ANY($1::int[]) "
                                   "AND k.owner_id = $2 AND k.revealed IS NOT FALSE AND c.status = 'published'", (ids, str(owner_id)))
            if len(await cur.fetchall()) != len(ids):
                raise ValueError("Une de ces cartes n'est pas (ou plus) dans ta collection.")
        await db.execute("DELETE FROM tcg_showcase WHERE owner_id = $1", (str(owner_id),))
        for slot, cid in enumerate(ids, 1):
            await db.execute("INSERT INTO tcg_showcase (owner_id, slot, copy_id) VALUES ($1, $2, $3)", (str(owner_id), slot, cid))
    return ids


async def owners_with_showcase(owner_ids: list) -> set:
    if not owner_ids:
        return set()
    await ensure_tables()
    async with get_db_connection() as db:
        cur = await db.execute("SELECT DISTINCT s.owner_id FROM tcg_showcase s JOIN tcg_copies k ON k.id = s.copy_id AND k.owner_id = s.owner_id "
                               "WHERE s.owner_id = ANY($1::text[])", ([str(x) for x in owner_ids],))
        return {r["owner_id"] for r in await cur.fetchall()}


async def history(limit: int = 100) -> list:
    await ensure_tables()
    async with get_db_connection() as db:
        cur = await db.execute("SELECT id, owner_name, kind, source, created_at, opened_at FROM tcg_boosters ORDER BY id DESC LIMIT $1", (limit,))
        return [{**dict(r), "created_at": r["created_at"].isoformat(), "opened_at": r["opened_at"].isoformat() if r["opened_at"] else None,
                 "name": KINDS.get(r["kind"], {}).get("name", r["kind"])} for r in await cur.fetchall()]


# ─────────────────────────── gains ───────────────────────────
def tier_kind(tiers: list, amount: int) -> str:
    """[[seuil, booster(, nombre)], …] → le booster du plus haut seuil atteint ("" si aucun)."""
    return tier_pick(tiers, amount)[0]


def tier_pick(tiers: list, amount: int, cap: int = 50) -> tuple:
    """[[seuil, booster, nombre], …] → (booster, nombre) selon le plus haut seuil atteint (("", 0) si aucun).
    Le nombre suit la quantité : palier 5 subs = 5 Premium → 7 subs = 7 Premium (au plus `cap` boosters d'un coup)."""
    best = None
    for t in sorted(tiers, key=lambda t: t[0]):
        if amount >= t[0]:
            best = t
    if not best:
        return ("", 0)
    per = int(best[2]) if len(best) > 2 and best[2] else 1
    return (best[1], max(1, min(cap, amount * per // best[0])))


async def on_podium(position: int, user_id: str, user_name: str, announce: bool = True) -> str:
    """Donne le booster du podium. Renvoie la phrase à ajouter au message du podium (un seul message dans le t'chat)."""
    cfg = await get_config()
    kind = cfg["podium"].get(str(position))
    if not kind or not await grant_booster(user_id, user_name, kind, f"podium {position}"):
        return ""
    text = f"🃏 +1 {KINDS[kind]['name']} ! {open_hint(cfg)}"
    if announce:
        await _say(f"@{user_name} {text}")
    return text


# ─────────────────────────── recyclage des doubles ───────────────────────────
async def get_shards(owner_id: str) -> int:
    await ensure_tables()
    async with get_db_connection() as db:
        row = await (await db.execute("SELECT shards FROM tcg_shards WHERE owner_id = $1", (str(owner_id),))).fetchone()
    return row["shards"] if row else 0


async def _recycle_one(db, owner_id: str, copy_id: int, values: dict, foil_mult: int = 1) -> int:
    """Détruit un exemplaire en double (il en reste au moins un autre, déjà retourné). Renvoie les éclats gagnés."""
    row = await (await db.execute(
        "SELECT k.id, k.card_id, k.serial, k.owner_name, k.revealed, k.foil, c.rarity, c.title FROM tcg_copies k JOIN tcg_cards c ON c.id = k.card_id "
        "WHERE k.id = $1 AND k.owner_id = $2", (copy_id, str(owner_id)))).fetchone()
    if not row or row["revealed"] is False:
        raise ValueError("Cette carte n'est pas dans ta collection.")
    if row["rarity"] not in RECYCLABLE:
        raise ValueError("Cette carte ne se recycle pas.")
    from app.services import tcg_trades
    await tcg_trades.ensure_tables()
    if await tcg_trades.is_locked(db, [copy_id]):
        raise ValueError(f"« {row['title']} » est dans un échange en attente.")
    others = await (await db.execute("SELECT count(*) AS n FROM tcg_copies WHERE owner_id = $1 AND card_id = $2 AND id <> $3 AND revealed IS NOT FALSE",
                                     (str(owner_id), row["card_id"], copy_id))).fetchone()
    if not others["n"]:
        raise ValueError(f"Tu n'as qu'un exemplaire de « {row['title']} » : on ne recycle que les doubles.")
    gain = int(values.get(row["rarity"], 0)) * (foil_mult if row["foil"] else 1)
    await db.execute("DELETE FROM tcg_copies WHERE id = $1", (copy_id,))
    await db.execute("INSERT INTO tcg_recycled (owner_id, owner_name, card_id, serial, rarity, shards, foil) VALUES ($1, $2, $3, $4, $5, $6, $7)",
                     (str(owner_id), row["owner_name"], row["card_id"], row["serial"], row["rarity"], gain, row["foil"]))
    await db.execute("INSERT INTO tcg_shards (owner_id, owner_name, shards) VALUES ($1, $2, $3) ON CONFLICT (owner_id) DO UPDATE "
                     "SET shards = tcg_shards.shards + EXCLUDED.shards, owner_name = EXCLUDED.owner_name, updated_at = now()",
                     (str(owner_id), row["owner_name"], gain))
    return gain


async def recycle(owner_id: str, copy_ids: list) -> dict:
    full = await get_config()
    cfg, mult = full["recycle"], full["foil"]["mult"]
    if not cfg["enabled"]:
        raise ValueError("Le recyclage est fermé pour le moment.")
    await ensure_tables()
    gained = 0
    async with _lock:
        async with get_db_connection() as db:
            for cid in copy_ids:
                gained += await _recycle_one(db, owner_id, int(cid), cfg["shards"], mult)
    total = await get_shards(owner_id)
    logger.info(f"♻️ [TCG] {owner_id} recycle {len(copy_ids)} double(s) : +{gained} éclats ({total}).")
    return {"recycled": len(copy_ids), "gained": gained, "shards": total}


async def recycle_all(owner_id: str) -> dict:
    """Tous les doubles d'un coup : on garde un exemplaire de chaque carte (le brillant s'il y en a un, sinon le plus petit numéro)
    et on ne touche jamais aux brillants (ils se recyclent un par un, depuis la carte)."""
    await ensure_tables()
    async with get_db_connection() as db:
        cur = await db.execute("SELECT k.id, k.card_id, k.serial, k.foil FROM tcg_copies k JOIN tcg_cards c ON c.id = k.card_id "
                               "WHERE k.owner_id = $1 AND k.revealed IS NOT FALSE AND c.rarity = ANY($2::text[])", (str(owner_id), list(RECYCLABLE)))
        from app.services import tcg_trades
        await tcg_trades.ensure_tables()
        locked = await tcg_trades.locked_copies(db)
        ids = [i for i in duplicates_to_recycle([dict(r) for r in await cur.fetchall()]) if i not in locked]
    if not ids:
        raise ValueError("Tu n'as aucun double à recycler.")
    return await recycle(owner_id, ids)


def duplicates_to_recycle(copies: list) -> list:
    """copies = [{id, card_id, serial, foil}] → les id à recycler : ni les brillants, ni l'exemplaire gardé de chaque carte."""
    by_card = {}
    for c in copies:
        by_card.setdefault(c["card_id"], []).append(c)
    out = []
    for group in by_card.values():
        group.sort(key=lambda c: (not c["foil"], c["serial"]))          # gardé = group[0]
        out += [c["id"] for c in group[1:] if not c["foil"]]
    return sorted(out)


async def buy_with_shards(owner_id: str, kind: str) -> dict:
    cfg = (await get_config())["recycle"]
    cost = next((a for a, b in cfg["shop"] if b == kind), None)
    if cost is None:
        raise ValueError("Ce booster ne s'échange pas contre des éclats.")
    await ensure_tables()
    async with get_db_connection() as db:
        row = await (await db.execute("UPDATE tcg_shards SET shards = shards - $1, updated_at = now() WHERE owner_id = $2 AND shards >= $1 "
                                      "RETURNING shards, owner_name", (cost, str(owner_id)))).fetchone()
    if not row:
        raise ValueError(f"Il te faut {cost} éclats pour un {KINDS[kind]['name']}.")
    await grant_booster(owner_id, row["owner_name"], kind, "éclats recyclés")
    return {"shards": row["shards"], "kind": kind, "name": KINDS[kind]["name"]}


async def shard_balances() -> list:
    await ensure_tables()
    async with get_db_connection() as db:
        cur = await db.execute("SELECT s.owner_id, s.owner_name, s.shards, (SELECT count(*) FROM tcg_recycled r WHERE r.owner_id = s.owner_id) AS recycled "
                               "FROM tcg_shards s ORDER BY s.shards DESC")
        return [dict(r) for r in await cur.fetchall()]


async def set_shards(owner_id: str, shards: int):
    await ensure_tables()
    async with get_db_connection() as db:
        await db.execute("UPDATE tcg_shards SET shards = $1, updated_at = now() WHERE owner_id = $2", (max(0, int(shards)), str(owner_id)))


async def on_trophy(user_id: str, user_name: str, tier: str, label: str) -> str:
    """Un trophée gagné = un booster, plus rare selon le palier du trophée. Renvoie le texte à ajouter à l'annonce."""
    try:
        cfg = await get_config()
        kind = cfg["trophy"].get(tier or "Standard", cfg["trophy"].get("Standard", ""))
        if not kind or not await grant_booster(user_id, user_name, kind, f"trophée {label}"):
            return ""
        return f"🃏 +1 {KINDS[kind]['name']} (!{cfg['open_command']} pour l'ouvrir en live)"
    except Exception as e:
        logger.error(f"❌ [TCG] Booster de trophée non donné à {user_name} : {e}")
        return ""


async def free_uniques() -> list:
    """1 of 1 publiées que personne n'a encore, avec le viewer pour qui elles sont réservées (ou None)."""
    await ensure_tables()
    async with get_db_connection() as db:
        rows = await (await db.execute("SELECT id, title FROM tcg_cards c WHERE status = 'published' AND rarity = 'unique' "
                                       "AND NOT EXISTS (SELECT 1 FROM tcg_copies k WHERE k.card_id = c.id) ORDER BY title")).fetchall()
        taken = await _reserved_uniques(db)
    return [{"id": r["id"], "title": r["title"], "reserved_for": taken.get(r["id"])} for r in rows]


async def give_god_pack(owner_id: str, owner_name: str, unique: str = "") -> dict:
    """Le streamer offre un God Pack… sans le donner directement : un booster pas encore ouvert du viewer devient un
    God Pack caché ; s'il n'en a aucun, c'est le PROCHAIN booster qu'il gagnera. Il ne le découvre qu'en l'ouvrant.
    unique : "" = 1 of 1 selon la chance habituelle, "random" = une 1 of 1 libre au hasard, ou l'id de la 1 of 1 garantie."""
    await ensure_tables()
    async with _lock:
        return await _give_god_pack(str(owner_id), owner_name, str(unique or "").strip())


async def _give_god_pack(owner_id: str, owner_name: str, unique: str) -> dict:
    card = None
    if unique:
        free = [c for c in await free_uniques() if not c["reserved_for"]]
        if not free:
            raise ValueError("Il n'y a plus aucune 1 of 1 libre.")
        card = random.choice(free) if unique == "random" else next((c for c in free if str(c["id"]) == unique), None)
        if not card:
            raise ValueError("Cette 1 of 1 n'est plus libre : choisis-en une autre.")
    card_id, title = (card["id"], card["title"]) if card else (None, None)
    async with get_db_connection() as db:
        if await (await db.execute("SELECT 1 FROM tcg_boosters WHERE owner_id = $1 AND opened_at IS NULL AND god_secret", (owner_id,))).fetchone() \
                or await (await db.execute("SELECT 1 FROM tcg_god_promises WHERE owner_id = $1", (owner_id,))).fetchone():
            raise ValueError(f"{owner_name} a déjà un God Pack en attente.")
        b = await (await db.execute("SELECT id, kind FROM tcg_boosters WHERE owner_id = $1 AND opened_at IS NULL AND kind <> 'god' "
                                    "ORDER BY created_at LIMIT 1", (owner_id,))).fetchone()
        if b:
            # ouvert entre-temps ? alors rien n'est caché (et rien n'est réservé) : on le dit
            if not await (await db.execute("UPDATE tcg_boosters SET god_secret = TRUE, god_card = $1 WHERE id = $2 AND opened_at IS NULL RETURNING id",
                                           (card_id, b["id"]))).fetchone():
                raise ValueError(f"{owner_name} vient d'ouvrir ce booster : réessaie.")
            logger.info(f"🌈 [TCG] God Pack caché dans le booster n°{b['id']} de {owner_name} (cadeau du streamer).")
            return {"mode": "booster", "owner": owner_name, "booster": KINDS.get(b["kind"], {}).get("name", b["kind"]), "unique": title}
        await db.execute("INSERT INTO tcg_god_promises (owner_id, owner_name, god_card) VALUES ($1, $2, $3)", (owner_id, owner_name, card_id))
    logger.info(f"🌈 [TCG] God Pack promis à {owner_name} : son prochain booster.")
    return {"mode": "next", "owner": owner_name, "unique": title}


async def pending_god_packs() -> list:
    """God Packs offerts pas encore ouverts : cachés dans un booster, ou promis pour le prochain."""
    await ensure_tables()
    async with get_db_connection() as db:
        hid = await (await db.execute("SELECT b.owner_id, b.owner_name, b.kind, c.title AS card FROM tcg_boosters b LEFT JOIN tcg_cards c ON c.id = b.god_card "
                                      "WHERE b.opened_at IS NULL AND b.god_secret ORDER BY b.created_at")).fetchall()
        pro = await (await db.execute("SELECT p.owner_id, p.owner_name, p.created_at, c.title AS card FROM tcg_god_promises p LEFT JOIN tcg_cards c ON c.id = p.god_card "
                                      "ORDER BY p.created_at")).fetchall()
    return ([{"owner_id": r["owner_id"], "owner": r["owner_name"], "mode": "booster", "booster": KINDS.get(r["kind"], {}).get("name", r["kind"]), "unique": r["card"]} for r in hid]
            + [{"owner_id": r["owner_id"], "owner": r["owner_name"], "mode": "next", "since": r["created_at"].isoformat(), "unique": r["card"]} for r in pro])


async def cancel_god_pack(owner_id: str) -> int:
    await ensure_tables()
    async with get_db_connection() as db:
        a = await (await db.execute("UPDATE tcg_boosters SET god_secret = FALSE, god_card = NULL WHERE owner_id = $1 AND opened_at IS NULL AND god_secret RETURNING id", (str(owner_id),))).fetchall()
        b = await (await db.execute("DELETE FROM tcg_god_promises WHERE owner_id = $1 RETURNING owner_id", (str(owner_id),))).fetchall()
    return len(a) + len(b)


async def _paid_booster(user_id: str, user_name: str, kind: str, source: str, count: int = 1):
    """Boosters achetés avec un sub, des subs offerts ou des bits : chacun a une petite chance d'être un God Pack."""
    full = await get_config()
    chance = float((full.get("god_pack") or {}).get("chance", 0.3))
    count = max(1, int(count or 1))
    gods = sum(1 for _ in range(count) if random.random() * 100 < chance)
    normal = count - gods
    if normal and await grant_booster(user_id, user_name, kind, source, normal):
        await _say(f"🃏 @{user_name} +{normal} {KINDS[kind]['name']} pour le TCG Fel-X ! " + open_hint(full))
    for _ in range(gods):
        if await grant_booster(user_id, user_name, "god", f"God Pack ({source})"):
            logger.info(f"🌈 [TCG] GOD PACK pour {user_name} ({source})")
            god_reveal(user_name, kind)
            await _say(f"🌈✨ GOD PACK !!! @{user_name} décroche un God Pack : que des Mythiques… et peut-être une 1 of 1 ! " + open_hint(full))


# ─────────────── booster gratuit du jour (fel-x.icu) ───────────────
DAILY_SOURCE = "booster gratuit du jour"
_daily_lock = asyncio.Lock()


def _daily_window(hour: int) -> tuple:
    """Début de la « journée » du booster gratuit (le dernier passage à `hour` h, heure de Paris) et le prochain."""
    now = datetime.now(PARIS)
    start = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    if now < start:
        start -= timedelta(days=1)
    return start, start + timedelta(days=1)


async def daily_state(owner_id: str) -> dict:
    """Le viewer peut-il récupérer son booster gratuit ? Un par jour, remis à zéro à `hour` h (10 h par défaut, heure de Paris)."""
    cfg = (await get_config())["daily"]
    hour = int(cfg.get("hour", 10))
    start, nxt = _daily_window(hour)
    async with get_db_connection() as db:
        claims = [r["created_at"] for r in await (await db.execute(
            "SELECT created_at FROM tcg_boosters WHERE owner_id = $1 AND source = $2 AND created_at >= $3",
            (str(owner_id), DAILY_SOURCE, start - timedelta(days=400)))).fetchall()]
    # combo : jours de suite où le viewer a récupéré son booster (une « journée » commence à `hour` h)
    day = lambda t: (t.astimezone(PARIS) - timedelta(hours=hour)).date()
    days, today = {day(c) for c in claims}, day(datetime.now(PARIS))
    got = today in days
    n = 1                                   # le combo du booster de ce jour (récupéré ou à récupérer)
    while today - timedelta(days=n) in days:
        n += 1
    kind, nxt_tier = combo_kind(cfg, n)
    return {"enabled": cfg["enabled"], "kind": kind, "name": KINDS[kind]["name"], "available": cfg["enabled"] and not got,
            "next_at": nxt.isoformat(), "hour": hour, "combo": n,
            "next_tier": {"at": nxt_tier[0], "name": KINDS[nxt_tier[1]]["name"]} if nxt_tier else None}


_daily_alert = {"cfg": None, "advent": None, "read": 0.0, "test": 0.0}


def _advent_day(cfg: dict | None) -> int:
    """La case de l'Avent ouverte aujourd'hui (1 à 24), ou 0."""
    from app.services import tcg_advent as A
    now = datetime.now(PARIS)
    if not cfg or not cfg["enabled"] or now.year != int(cfg["year"]) or now.month != 12 or now.day > A.DAYS:
        return 0
    return now.day if now >= A._opens_at(cfg, now.day) else 0


async def daily_alert() -> dict | None:
    """Petite alerte de l'overlay : le booster gratuit du jour vient de revenir (pendant `alert_sec` s après l'heure ; 0 = jamais).
    « advent » = la case de l'Avent à ouvrir aussi ce jour-là (0 = aucune)."""
    now = time.time()
    if not _daily_alert["cfg"] or now - _daily_alert["read"] > 20:     # l'overlay interroge chaque seconde
        from app.services import tcg_advent as A
        _daily_alert.update(cfg=(await get_config())["daily"], advent=await A.get_config(), read=now)
    cfg = _daily_alert["cfg"]
    alert = {"advent": _advent_day(_daily_alert["advent"])}
    if now < _daily_alert["test"]:
        return alert
    if not cfg["enabled"]:
        return None
    start, _ = _daily_window(int(cfg.get("hour", 10)))
    return alert if (datetime.now(PARIS) - start).total_seconds() < int(cfg.get("alert_sec", 60)) else None


def test_daily_alert(seconds: int = 15) -> dict:
    _daily_alert["test"] = time.time() + seconds
    return {"seconds": seconds}


async def claim_daily(owner_id: str, login: str) -> dict:
    owner_id = str(owner_id)
    async with _daily_lock:                     # deux clics d'affilée ne donnent pas deux boosters
        st = await daily_state(owner_id)
        if not st["enabled"]:
            raise ValueError("Le booster gratuit du jour n'est pas disponible en ce moment.")
        if not st["available"]:
            raise ValueError(f"Tu as déjà récupéré ton booster gratuit : le prochain arrive à {st['hour']} h !")
        async with get_db_connection() as db:
            row = await (await db.execute("SELECT owner_name FROM tcg_copies WHERE owner_id = $1 AND owner_name <> '' "
                                          "UNION ALL SELECT owner_name FROM tcg_boosters WHERE owner_id = $1 AND owner_name <> '' LIMIT 1", (owner_id,))).fetchone()
        await grant_booster(owner_id, (row["owner_name"] if row else "") or login or "?", st["kind"], DAILY_SOURCE)
    return {**(await daily_state(owner_id)), "boosters": await list_boosters(owner_id)}


def buy_info(cfg: dict) -> dict:
    """Ce que rapportent les subs, les subs offerts et les bits (pour le bouton « Acheter un booster » du site)."""
    name = lambda k: KINDS.get(k, {}).get("name", "")
    return {"sub": [{"tier": t, "name": name(cfg["sub"].get(f"t{t}"))} for t in ("1", "2", "3") if cfg["sub"].get(f"t{t}")],
            "gifts": [{"from": t[0], "name": name(t[1]), "count": int(t[2]) if len(t) > 2 else 1} for t in cfg["gifts"]],
            "gift_weight": cfg.get("gift_weight") or {"t1": 1, "t2": 2, "t3": 5},
            "bits": [{"from": t[0], "name": name(t[1]), "count": int(t[2]) if len(t) > 2 else 1} for t in cfg["bits"]]}


async def on_sub(user_id: str, user_name: str, tier: str):
    kind = (await get_config())["sub"].get(f"t{tier}")
    if kind:
        await _paid_booster(user_id, user_name, kind, f"sub tier {tier}")


async def on_gift(user_id: str, user_name: str, count: int, tier: str = "1"):
    """Subs offerts : le booster dépend du nombre de subs ET de leur tier (un tier 3 compte pour 5 tier 1, par défaut)."""
    cfg = await get_config()
    weight = int((cfg.get("gift_weight") or {}).get(f"t{tier}", 1) or 1)
    kind, n = tier_pick(cfg["gifts"], count * weight)
    if kind:
        await _paid_booster(user_id, user_name, kind, f"{count} subs offerts" + (f" tier {tier}" if str(tier) != "1" else ""), n)


async def on_bits(user_id: str, user_name: str, bits: int):
    kind, n = tier_pick((await get_config())["bits"], bits)
    if kind:
        await _paid_booster(user_id, user_name, kind, f"{bits} bits", n)


_raid = {"until": 0.0, "raider": "", "cards": 3}
_seen_chatters: set = set()          # viewers qui ont déjà parlé (pour repérer les nouveaux venus du raid)
_raid_rewarded: set = set()


async def on_raid(raider_id: str, raider_name: str, viewers: int):
    cfg = (await get_config())["raid"]
    if not cfg["enabled"]:
        return
    if cfg["raider_card_per_viewer"] and viewers > 0:
        boosters, rest = divmod(viewers, CARDS_PER_BOOSTER)      # 12 viewers = 2 boosters + 2 cartes
        await grant_booster(raider_id, raider_name, "booster", f"raid de {viewers}", boosters)
        await grant_hidden_cards(raider_id, raider_name, rest, f"raid de {viewers}")
        parts = ([f"{boosters} booster{'s' if boosters > 1 else ''}"] if boosters else []) + ([f"{rest} carte{'s' if rest > 1 else ''} à découvrir"] if rest else [])
        full = await get_config()
        await _say(f"🃏 Merci pour le raid @{raider_name} ! Tu gagnes {' + '.join(parts)} du TCG Fel-X (fel-x.icu/boosters)."
                   + (f" !{full['open_command']} pour ouvrir un booster en live !" if boosters else ""))
    if cfg["viewer_cards"]:
        _raid.update(until=time.time() + cfg["window_min"] * 60, raider=raider_name, cards=cfg["viewer_cards"])
        _raid_rewarded.clear()


async def on_chat(user_id: str, name: str, display: str, content_lower: str, channel) -> bool:
    """Appelé pour chaque message du t'chat. True si le message était une commande TCG traitée ici."""
    uid = str(user_id)
    try:
        if time.time() < _raid["until"] and uid not in _seen_chatters and uid not in _raid_rewarded \
                and name.lower() != settings.TWITCH_CHANNEL.replace("#", "").lower():
            _raid_rewarded.add(uid)
            n = await grant_hidden_cards(uid, display, _raid["cards"], f"raid de {_raid['raider']}")
            if n:
                await _say(f"🃏 Bienvenue @{display} ! Tu repars avec {n} cartes à découvrir sur fel-x.icu/boosters.")
    except Exception as e:
        logger.error(f"❌ [TCG] Cartes du raid : {e}")
    _seen_chatters.add(uid)

    if not content_lower.startswith("!"):
        await _note_talker(uid, name, display)
        return False
    word = content_lower.split(" ", 1)[0][1:]
    cfg = await get_config()
    if word == cfg["drop"]["command"]:
        await catch_drop(uid, display)
        return True
    if word == cfg["open_command"]:
        arg = content_lower.split()[1:2]
        n = int(arg[0]) if arg and arg[0].isdigit() else 1
        await open_many_on_stream(uid, display, n) if n > 1 else await open_on_stream(uid, display)
        return True
    if word in INFO_COMMANDS:
        await say_status(uid, display)
        return True
    if word in RANK_COMMANDS:
        await say_rank(uid, display)
        return True
    g = giveaway["current"]
    if g and not g.get("done") and word == g["command"]:
        if uid == settings.TWITCH_BROADCASTER_ID or T.is_bot_name(name) or uid in g["entries"]:
            return True
        g["entries"][uid] = display          # tout le monde peut participer (le « a parlé » ne vaut que pour le cadeau à tous)
        return True
    return False


INFO_COMMANDS = ("cartes",)
HELP_COMMANDS = ("tcg",)       # !tcg est une commande personnalisée (admin › Commandes) : un giveaway ne peut pas prendre ce nom
RANK_COMMANDS = ("collection", "classement")


# ─────────────────────────── giveaway de boosters ───────────────────────────
giveaway = {"current": None, "seq": 0}


async def start_giveaway(kind: str, winners: int, duration_sec: int, command: str) -> dict:
    """Les viewers tapent la commande pendant le temps donné ; à la fin, des gagnants au hasard reçoivent un booster chacun."""
    if kind not in KINDS:
        raise ValueError("Booster inconnu.")
    g = giveaway["current"]
    if g and not g.get("done"):
        raise ValueError("Un giveaway est déjà en cours.")
    if not await _is_live():
        raise ValueError("Le giveaway se lance pendant le live (les viewers participent dans le t'chat).")
    command = (command or "participer").strip().lstrip("!").lower()[:25] or "participer"
    cfg = await get_config()
    if command in (cfg["drop"]["command"], cfg["open_command"], *INFO_COMMANDS, *HELP_COMMANDS, *RANK_COMMANDS):
        raise ValueError(f"!{command} est déjà une commande du TCG.")
    winners, duration_sec = max(1, min(50, int(winners))), max(20, min(1800, int(duration_sec)))
    giveaway["seq"] += 1
    gid = giveaway["seq"]
    giveaway["current"] = g = {"id": gid, "kind": kind, "name": KINDS[kind]["name"], "winners_n": winners, "command": command,
                               "until": time.time() + duration_sec, "entries": {}, "refused": set(), "winners": [], "done": False}
    dur = f"{duration_sec // 60} min" + (f" {duration_sec % 60} s" if duration_sec % 60 else "") if duration_sec >= 60 else f"{duration_sec} s"
    await _say(f"🎁 GIVEAWAY ! {winners} × {g['name']} à gagner ! Tape !{command} pour participer — tirage dans {dur}.")
    asyncio.create_task(_giveaway_timer(gid, duration_sec))
    return giveaway_state()


async def _giveaway_timer(gid: int, duration_sec: int):
    if duration_sec >= 60:          # petit rappel à mi-parcours
        await asyncio.sleep(duration_sec / 2)
        g = giveaway["current"]
        if not g or g["id"] != gid or g["done"]:
            return
        left = round(g["until"] - time.time())
        await _say(f"🎁 Plus que {left} s pour le giveaway ({g['winners_n']} × {g['name']}) ! Tape !{g['command']} — {len(g['entries'])} participant{'s' if len(g['entries']) > 1 else ''}.")
        await asyncio.sleep(max(0, g["until"] - time.time()))
    else:
        await asyncio.sleep(duration_sec)
    g = giveaway["current"]
    if g and g["id"] == gid and not g["done"]:
        await draw_giveaway()


async def draw_giveaway() -> dict:
    g = giveaway["current"]
    if not g or g["done"]:
        raise ValueError("Aucun giveaway en cours.")
    g["done"] = True
    g["until"] = time.time()
    entries = list(g["entries"].items())
    random.shuffle(entries)
    g["winners"] = [name for _, name in entries[:g["winners_n"]]]
    for uid, name in entries[:g["winners_n"]]:
        await grant_booster(uid, name, g["kind"], "giveaway")
    g["shown_until"] = time.time() + 15
    if g["winners"]:
        await _say(f"🎉 Giveaway terminé ({len(entries)} participant{'s' if len(entries) > 1 else ''}) ! {g['name']} pour : "
                   + ", ".join("@" + w for w in g["winners"]) + " — " + open_hint(await get_config()))
    else:
        await _say("🎁 Giveaway terminé… sans participant ! Ce sera pour la prochaine fois.")
    return giveaway_state()


def cancel_giveaway() -> dict:
    g = giveaway["current"]
    if not g or g["done"]:
        raise ValueError("Aucun giveaway en cours.")
    giveaway["current"] = None
    return {"cancelled": True}


def giveaway_state() -> dict | None:
    g = giveaway["current"]
    if not g:
        return None
    now = time.time()
    if g["done"] and now > g.get("shown_until", 0):
        return {"id": g["id"], "done": True, "over": True, "winners": g["winners"], "count": len(g["entries"]), "name": g["name"]}
    return {"id": g["id"], "kind": g["kind"], "name": g["name"], "winners_n": g["winners_n"], "command": g["command"],
            "left": max(0, round(g["until"] - now)), "count": len(g["entries"]), "done": g["done"], "winners": g["winners"]}


# ─────────────────────────── booster pour tous les présents ───────────────────────────
async def present_viewers() -> list:
    """Ceux qui ont PARLÉ dans le t'chat pendant ce live (même s'ils sont partis depuis), sans streamer ni bots."""
    bid = settings.TWITCH_BROADCASTER_ID
    out = {u: n for u, n in (await talkers()).items() if u != bid}
    return sorted(out.items(), key=lambda x: x[1].lower())


async def give_everyone(kind: str) -> dict:
    if kind not in KINDS:
        raise ValueError("Booster inconnu.")
    if not await _is_live():
        raise ValueError("Le cadeau à tous se fait pendant le live.")
    people = await present_viewers()
    if not people:
        raise ValueError("Personne n'a encore parlé dans le t'chat pendant ce live.")
    for uid, name in people:
        await grant_booster(uid, name, kind, "cadeau à tous")
    await _say(f"🎁 Cadeau ! Les {len(people)} personnes qui ont discuté dans le t'chat pendant le live reçoivent un {KINDS[kind]['name']} ! "
               + open_hint(await get_config()))
    return {"given": len(people), "kind": KINDS[kind]["name"]}
_info_last: dict = {}


async def say_status(user_id: str, display: str):
    """!cartes : où en est le viewer (cartes, boosters à ouvrir, cartes à découvrir)."""
    uid = str(user_id)
    if time.time() - _info_last.get(uid, 0) < 20:      # anti-spam
        return
    _info_last[uid] = time.time()
    async with get_db_connection() as db:
        row = await (await db.execute(
            "SELECT count(*) FILTER (WHERE k.revealed) AS cards, count(DISTINCT k.card_id) FILTER (WHERE k.revealed) AS diff, "
            "count(*) FILTER (WHERE k.revealed AND c.rarity IN ('rare','epique','legendaire','mythique','unique')) AS rares, "
            "count(*) FILTER (WHERE NOT k.revealed) AS hidden, count(*) FILTER (WHERE k.revealed AND k.foil) AS foils "
            "FROM tcg_copies k JOIN tcg_cards c ON c.id = k.card_id WHERE k.owner_id = $1", (uid,))).fetchone()
        packs = (await (await db.execute("SELECT count(*) AS n FROM tcg_boosters WHERE owner_id = $1 AND opened_at IS NULL", (uid,))).fetchone())["n"]
    cfg = await get_config()
    if not row["cards"] and not packs and not row["hidden"]:
        await _say(f"🃏 @{display} tu n'as pas encore de cartes Fel-X ! Gagne des boosters avec la récompense « {cfg['reward']['title']} », "
                   f"le podium, les subs et les bits, ou attrape les drops avec !{'DropTCG' if cfg['drop']['command'] == 'droptcg' else cfg['drop']['command']}. ➜ fel-x.icu/cartes")
        return
    parts = [f"{row['cards']} carte{'s' if row['cards'] > 1 else ''} ({row['diff']} différente{'s' if row['diff'] > 1 else ''}, dont {row['rares']} Rare ou mieux)"]
    if row["foils"]:
        parts.append(f"✨ {row['foils']} brillante{'s' if row['foils'] > 1 else ''}")
    if packs:
        parts.append(f"{packs} booster{'s' if packs > 1 else ''} à ouvrir sur le site")
    if row["hidden"]:
        parts.append(f"{row['hidden']} carte{'s' if row['hidden'] > 1 else ''} à découvrir")
    await _say(f"🃏 @{display} : " + " · ".join(parts) + " ➜ fel-x.icu/cartes")


# ─────────────────────────── récompense « booster du jour » ───────────────────────────
def _today() -> str:
    return datetime.now(PARIS).strftime("%Y-%m-%d")


async def _stream_started() -> datetime:
    """Début du live en cours (Twitch) ; à défaut, minuit (heure de Paris)."""
    try:
        async with aiohttp.ClientSession() as s:
            data = (await T._get(s, "streams", {"user_id": settings.TWITCH_BROADCASTER_ID})).get("data") or []
        if data:
            return datetime.fromisoformat(data[0]["started_at"].replace("Z", "+00:00"))
    except Exception as e:
        logger.warning(f"⚠️ [TCG] Début du live inconnu ({e}) : limite au jour.")
    return datetime.now(PARIS).replace(hour=0, minute=0, second=0, microsecond=0)


async def handle_redemption(event: dict) -> bool:
    full = await get_config()
    cfg = full["reward"]
    reward = event.get("reward") or {}
    extra = next((r for r in full.get("rewards", []) if r.get("reward_id") and r["reward_id"] == reward.get("id")), None)
    if extra:              # booster plus rare : la limite par live est tenue par Twitch
        from app.services import podium_service as P
        uid, name = str(event.get("user_id") or ""), event.get("user_name") or "?"
        if not await grant_booster(uid, name, extra["kind"], f"récompense {extra['title']}"):
            await P._resolve_redemption(event.get("id") or "", extra["reward_id"], ok=False)
            await _chat(full, "failed", name, extra["kind"])
            return True
        await P._resolve_redemption(event.get("id") or "", extra["reward_id"], ok=True)
        await _chat(full, "bought", name, extra["kind"])
        return True
    if not cfg["reward_id"] or reward.get("id") != cfg["reward_id"]:
        return False
    uid, name = str(event.get("user_id") or ""), event.get("user_name") or "?"
    since = await _stream_started()          # une fois par stream (pas par jour : il peut y avoir deux lives le même jour)
    async with get_db_connection() as db:
        cur = await db.execute("SELECT 1 FROM tcg_boosters WHERE owner_id = $1 AND source = 'récompense du jour' AND created_at >= $2", (uid, since))
        already = await cur.fetchone()
    from app.services import podium_service as P
    if already:
        await P._resolve_redemption(event.get("id") or "", cfg["reward_id"], ok=False)
        await _chat(full, "already", name, cfg["kind"])
        return True
    combo = 1
    try:
        combo = await _note_live_and_combo(uid, since)
    except Exception as e:
        logger.error(f"❌ [TCG] Combo du booster du live : {e}")
    kind, nxt = combo_kind(cfg, combo)
    await grant_booster(uid, name, kind, "récompense du jour")
    await P._resolve_redemption(event.get("id") or "", cfg["reward_id"], ok=True)
    await _chat(full, "live", name, kind)
    if combo >= 2:                           # le combo n'est annoncé qu'à partir de 2 lives de suite
        msg = f"🔥 @{name} combo : {combo} lives de suite !"
        if nxt:
            left = nxt[0] - combo
            msg += f" Encore {left} live{'s' if left > 1 else ''} de suite pour un {KINDS[nxt[1]]['name']}."
        await _say(msg)
    return True


COMBO_GAP = timedelta(minutes=90)       # un live relancé moins de 1 h 30 après le précédent compte comme le même live


def combo_kind(cfg: dict, combo: int) -> tuple:
    """Booster du palier atteint, et le palier suivant ([N, booster]) s'il y en a un."""
    kind, nxt = cfg["kind"], None
    for t in sorted(cfg.get("combo") or [], key=lambda t: t[0]):
        if combo >= t[0]:
            kind = t[1]
        elif nxt is None:
            nxt = t
    return (kind if kind in KINDS else "booster"), nxt


async def _note_live_and_combo(uid: str, since: datetime) -> int:
    """Note le live en cours puis compte les lives de suite où le viewer a pris son booster (celui-ci compris)."""
    live = await _live_id() or f"t{int(since.timestamp())}"
    async with get_db_connection() as db:
        await db.execute("INSERT INTO tcg_lives (live_id, started_at) VALUES ($1, $2) "
                         "ON CONFLICT (live_id) DO UPDATE SET started_at = LEAST(tcg_lives.started_at, EXCLUDED.started_at)", (live, since))
        lives = await (await db.execute(
            "SELECT l.started_at, GREATEST(l.started_at, max(t.first_at)) AS last_at FROM tcg_lives l "
            "LEFT JOIN tcg_talkers t ON t.live_id = l.live_id GROUP BY l.live_id, l.started_at ORDER BY l.started_at")).fetchall()
        claims = [r["created_at"] for r in await (await db.execute(
            "SELECT created_at FROM tcg_boosters WHERE owner_id = $1 AND source = 'récompense du jour'", (uid,))).fetchall()]
    starts, last = [], None                 # un live relancé juste après le précédent = le même live
    for r in lives:
        if last is None or r["started_at"] - last > COMBO_GAP:
            starts.append(r["started_at"])
        last = r["last_at"] if last is None else max(last, r["last_at"])
    got = {bisect.bisect_right(starts, c) - 1 for c in claims}
    cur = len(starts) - 1                   # le live en cours est le dernier
    n = 1
    while cur - n >= 0 and (cur - n) in got:
        n += 1
    return n


async def _push_one(cfg: dict, per_stream: int, color: str) -> tuple:
    """Crée ou met à jour une récompense de points sur Twitch. Renvoie (ok, message) ; l'id est noté dans cfg."""
    from app.services import podium_service as P
    _, _, broadcaster = P._creds()
    body = {"title": cfg["title"], "cost": int(cfg["cost"]), "prompt": cfg.get("prompt", ""), "is_enabled": bool(cfg["enabled"]),
            "background_color": color, "is_max_per_user_per_stream_enabled": per_stream > 0, "should_redemptions_skip_request_queue": False}
    if per_stream > 0:
        body["max_per_user_per_stream"] = per_stream
    cd, mx = int(cfg.get("cooldown_sec") or 0), int(cfg.get("max_per_stream") or 0)
    body["is_global_cooldown_enabled"] = cd > 0          # pas de rafale d'échanges (ni d'annonces) d'affilée
    if cd > 0:
        body["global_cooldown_seconds"] = cd
    body["is_max_per_stream_enabled"] = mx > 0           # nombre total d'échanges par live, tous viewers confondus
    if mx > 0:
        body["max_per_stream"] = mx
    status, data = 0, {}
    if cfg.get("reward_id"):
        status, data = await P._helix("PATCH", "/channel_points/custom_rewards", {"broadcaster_id": broadcaster, "id": cfg["reward_id"]}, body)
        if status == 404:
            cfg["reward_id"] = ""
    if not cfg.get("reward_id"):
        status, data = await P._helix("POST", "/channel_points/custom_rewards", {"broadcaster_id": broadcaster}, body)
        if status == 200 and data.get("data"):
            cfg["reward_id"] = data["data"][0]["id"]
    return status == 200, (data.get("message") or f"erreur {status}")


async def push_reward() -> dict:
    """Crée (ou met à jour) sur Twitch la récompense « booster du live » et les récompenses de boosters plus rares."""
    full = await get_config()
    todo = []
    if full["reward"]["enabled"] or full["reward"]["reward_id"]:
        todo.append((full["reward"], 1, "#1B1F2E"))
    colors = ["#1A4F8F", "#4B2A9A", "#7A1F4F"]
    for i, r in enumerate(full.get("rewards", [])):
        if r.get("enabled") or r.get("reward_id"):
            todo.append((r, int(r.get("per_stream") or 0), colors[i % len(colors)]))
    errors = []
    for cfg, per_stream, color in todo:
        ok, msg = await _push_one(cfg, per_stream, color)
        if not ok:
            errors.append(f"« {cfg['title']} » : {msg}")
    await save_config(full)
    if not todo:
        return {"ok": True, "message": "Aucune récompense active."}
    return {"ok": not errors, "message": "Récompenses à jour sur Twitch." if not errors else " · ".join(errors)}


# ─────────────────────────── drops & ouvertures à l'écran ───────────────────────────
overlay = {"drop": None, "opening": None, "queue": [], "seq": 0, "show": None, "shows": [], "god": None, "gods": []}

# La file d'attente de l'écran (ouvertures, cartes montrées, God Packs) survit à un redémarrage du bot :
# elle est recopiée dans ce fichier à chaque changement et rechargée au démarrage (si elle date de moins de 2 h).
_OVERLAY_FILE = Path(__file__).resolve().parents[2] / "data" / "tcg_overlay_queue.json"
_overlay_saved = ""


def _save_overlay():
    global _overlay_saved
    try:
        pending = [x for x in ([overlay["opening"]] if overlay["opening"] else []) + overlay["queue"]]
        data = json.dumps({"seq": overlay["seq"], "queue": [{k: v for k, v in x.items() if k != "until"} for x in pending],
                           "shows": overlay["shows"] + ([{k: v for k, v in overlay["show"].items() if k != "until"}] if overlay["show"] else []),
                           "gods": ([{k: v for k, v in overlay["god"].items() if k != "until"}] if overlay["god"] else []) + overlay["gods"]},
                          ensure_ascii=False, default=str)
        if data == _overlay_saved:
            return
        _OVERLAY_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = _OVERLAY_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"saved_at": time.time(), **json.loads(data)}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(_OVERLAY_FILE)
        _overlay_saved = data
    except Exception as e:
        logger.error(f"❌ [TCG] Sauvegarde de la file de l'écran : {e}")


def _load_overlay():
    try:
        d = json.loads(_OVERLAY_FILE.read_text(encoding="utf-8"))
        if time.time() - float(d.get("saved_at", 0)) > 2 * 3600:
            return
        overlay["seq"] = max(overlay["seq"], int(d.get("seq", 0)))
        overlay["queue"] = list(d.get("queue") or [])        # l'ouverture coupée par le redémarrage est rejouée en entier
        overlay["shows"] = list(d.get("shows") or [])
        overlay["gods"] = list(d.get("gods") or [])
        n = len(overlay["queue"]) + len(overlay["shows"]) + len(overlay["gods"])
        if n:
            logger.info(f"🃏 [TCG] File de l'écran rechargée après redémarrage : {n} en attente")
    except FileNotFoundError:
        pass
    except Exception as e:
        logger.error(f"❌ [TCG] Rechargement de la file de l'écran : {e}")


_load_overlay()
GOD_SEC = 11          # révélation d'un God Pack à l'écran (le booster gagné se secoue puis devient un God Pack)


_BURST_HOLD = {"epique": .6, "legendaire": 1.2, "mythique": 2.0, "unique": 3.0}   # lumière du booster (overlay)
_ANTICIPATION = {"legendaire": 1.3, "mythique": 1.9, "unique": 2.7}                  # carte qui s'éveille avant de se retourner


def _opening_sec(cards) -> float:
    """Durée d'affichage d'une ouverture : déchirure (~4 s) + 5 cartes retournées + temps pour les voir,
    plus la lumière du booster et l'éveil de chaque carte Légendaire et plus."""
    rars = [c.get("rarity") for c in (cards or []) if isinstance(c, dict)]
    return 18 + max([_BURST_HOLD.get(r, 0) for r in rars] or [0]) + sum(_ANTICIPATION.get(r, 0) for r in rars)


def god_reveal(owner: str, from_kind: str):
    """Animation « GOD PACK ! » sur l'overlay : le booster qu'on aurait eu se secoue et laisse place au God Pack."""
    overlay["seq"] += 1
    k = from_kind if from_kind in KINDS and from_kind != "god" else "booster"
    overlay["gods"].append({"id": overlay["seq"], "owner": owner, "from": {"kind": k, "name": KINDS[k]["name"]}})
    _save_overlay()
SHOW_RARITIES = ("rare", "epique", "legendaire", "mythique", "unique")   # cartes qu'un viewer peut montrer sur le stream
SHOW_SEC = 10          # durée à l'écran
SHOW_COOLDOWN = 60     # une carte par minute et par viewer
_show_last: dict = {}


async def _live_id() -> str:
    from app.core import settings_cache
    try:
        row = await settings_cache.get_settings()
        return str(row["personal_last_live_id"] or "") if row else ""
    except Exception:
        return ""


_talk = {"live": None, "ids": set()}


async def _note_talker(uid: str, name: str, display: str):
    """Note la première vraie prise de parole du viewer pendant ce live (une écriture en base par viewer et par live)."""
    live = await _live_id()
    if not live or uid == settings.TWITCH_BROADCASTER_ID or T.is_bot_name(name):
        return
    if _talk["live"] != live:
        _talk.update(live=live, ids=set())
    if uid in _talk["ids"]:
        return
    _talk["ids"].add(uid)
    try:
        await ensure_tables()
        async with get_db_connection() as db:
            await db.execute("INSERT INTO tcg_talkers (live_id, user_id, user_name) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING", (live, uid, display))
    except Exception as e:
        logger.error(f"❌ [TCG] Viewer qui parle : {e}")


async def talkers() -> dict:
    """{user_id: pseudo} de ceux qui ont parlé pendant le live en cours."""
    live = await _live_id()
    if not live:
        return {}
    await ensure_tables()
    async with get_db_connection() as db:
        rows = await (await db.execute("SELECT user_id, user_name FROM tcg_talkers WHERE live_id = $1", (live,))).fetchall()
    return {r["user_id"]: r["user_name"] for r in rows}


async def _is_live() -> bool:
    from app.core import settings_cache
    try:
        row = await settings_cache.get_settings()
        return bool(row and row["personal_last_live_id"])
    except Exception:
        return False


async def start_drop() -> dict | None:
    """Fait apparaître une carte à l'écran ; le premier qui tape la commande la gagne."""
    cfg = (await get_config())["drop"]
    async with _lock:
        async with get_db_connection() as db:
            card_id = _take(await _pool(db), pick_rarity())
    if card_id is None:
        return None
    card = await T.get_card(card_id)
    overlay["seq"] += 1
    overlay["drop"] = {"id": overlay["seq"], "card": card, "until": time.time() + cfg["window_sec"], "winner": None,
                       "command": "DropTCG" if cfg["command"] == "droptcg" else cfg["command"]}
    await _say(f"🃏 Une carte {T.RARITIES[ORDER.index(card['rarity'])][1]} vient d'apparaître ! Le premier qui tape !{cfg['command']} la gagne ({cfg['window_sec']} s).")
    return overlay["drop"]


async def catch_drop(user_id: str, display: str):
    d = overlay["drop"]
    if not d or d["winner"] or time.time() > d["until"] or d.get("test"):
        return
    d["winner"] = display          # réservé tout de suite : un seul gagnant même si plusieurs tapent en même temps
    foil = await foil_chance()
    try:
        async with _lock:
            async with get_db_connection() as db:
                pool = await _pool(db)
                if not any(c[0] == d["card"]["id"] for c in pool.get(d["card"]["rarity"], [])):
                    raise ValueError("carte épuisée entre-temps")
                copy_id = await _mint(db, d["card"]["id"], user_id, display, "drop", revealed=True, foil_chance=foil)
                shiny = (await (await db.execute("SELECT foil FROM tcg_copies WHERE id = $1", (copy_id,))).fetchone())["foil"]
    except Exception as e:
        logger.error(f"❌ [TCG] Drop : {e}")
        d["winner"] = None
        return
    d["until"] = time.time() + 8           # le gagnant reste affiché quelques secondes
    d["foil"] = shiny
    asyncio.create_task(check_series(str(user_id)))
    await _say(f"🎉 @{display} attrape « {d['card']['title']} » ({T.RARITIES[ORDER.index(d['card']['rarity'])][1]}{' ✨ BRILLANTE' if shiny else ''}) ! "
               "Elle est dans sa collection sur fel-x.icu/cartes.")


async def test_opening(best: str) -> dict:
    """Démo d'une ouverture de booster dont la meilleure carte a la rareté voulue (lumière du booster + éveil de la carte),
    sans rien donner à personne. S'il n'existe aucune carte publiée de cette rareté, une autre carte est affichée avec."""
    if best not in ORDER:
        raise ValueError("Rareté inconnue.")
    lower = ORDER[:ORDER.index(best)]
    async with get_db_connection() as db:
        rows = await (await db.execute(
            "SELECT id, rarity FROM tcg_cards WHERE status = 'published' ORDER BY random() LIMIT 300")).fetchall()
    top = next((r["id"] for r in rows if r["rarity"] == best), None)
    low = [r["id"] for r in rows if r["rarity"] in lower and r["rarity"] not in ("epique", "legendaire", "mythique", "unique")][:4]
    fill = [r["id"] for r in rows if r["id"] != top and r["id"] not in low]
    ids = (low + fill)[:4]
    if top is None and fill:
        top = fill[-1]
    if len(ids) < 4 or top is None:
        raise ValueError("Pas assez de cartes publiées pour la démo.")
    hand = [await T.get_card(i) for i in ids]
    for c in hand:
        if c["rarity"] not in lower:
            c["rarity"] = lower[min(2, len(lower) - 1)] if lower else c["rarity"]
    hand = sorted(hand, key=lambda c: ORDER.index(c["rarity"])) + [{**(await T.get_card(top)), "rarity": best}]
    for n, c in enumerate(hand):
        c.update(serial=n + 1, owner="Test", copy_id=0)
    overlay["seq"] += 1
    overlay["queue"].append({"id": overlay["seq"], "booster": {"id": 0, "kind": "premium", "name": KINDS["premium"]["name"]},
                             "owner": "Test", "cards": hand})
    return {"status": "ok", "seconds": round(_opening_sec(hand))}


async def test_overlay() -> dict:
    """Démo à l'écran sans rien donner à personne : un drop (attrapé par « Test »), une ouverture de booster, puis une carte montrée."""
    async with get_db_connection() as db:
        ids = [r["id"] for r in await (await db.execute(
            "SELECT id FROM tcg_cards WHERE status = 'published' ORDER BY random() LIMIT 6")).fetchall()]
        best = await (await db.execute("SELECT id FROM tcg_cards WHERE status = 'published' AND rarity IN ('legendaire', 'epique') "
                                       "ORDER BY random() LIMIT 1")).fetchone()
    if len(ids) < 6:
        raise ValueError("Il faut au moins 6 cartes publiées pour la démo.")
    cards = [await T.get_card(i) for i in ids]
    hand = sorted(cards[:5], key=lambda c: ORDER.index(c["rarity"]))      # la plus rare se retourne en dernier
    for n, c in enumerate(hand):
        c.update(serial=n + 1, owner="Test", copy_id=0)
    shown = await T.get_card(best["id"]) if best else cards[5]
    cfg = (await get_config())["drop"]
    now = time.time()
    overlay["seq"] += 1
    drop_id = overlay["seq"]
    overlay["drop"] = {"id": drop_id, "card": cards[5], "until": now + 14, "winner": None, "test": True,
                       "command": "DropTCG" if cfg["command"] == "droptcg" else cfg["command"]}
    overlay["seq"] += 1
    overlay["queue"].append({"id": overlay["seq"], "booster": {"id": 0, "kind": "premium", "name": KINDS["premium"]["name"]},
                             "owner": "Test", "cards": hand})
    overlay["seq"] += 1
    overlay["shows"].append({"id": overlay["seq"], "owner": "Test", "card": {**shown, "serial": 1, "owner": "Test", "copy_id": -1}, "copy_id": -1})

    async def _fake_catch():
        await asyncio.sleep(7)
        d = overlay["drop"]
        if d and d["id"] == drop_id:
            d["winner"] = "Test"; d["until"] = time.time() + 7
    asyncio.create_task(_fake_catch())
    return {"drop": cards[5]["title"], "opening": [c["title"] for c in hand], "show": shown["title"]}


async def test_show() -> dict:
    """Démo d'une carte montrée à l'écran (Rare ou plus, au hasard), sans rien donner à personne."""
    async with get_db_connection() as db:
        r = await (await db.execute("SELECT id FROM tcg_cards WHERE status = 'published' AND rarity = ANY($1) "
                                    "ORDER BY random() LIMIT 1", (list(SHOW_RARITIES),))).fetchone()
    if not r:
        raise ValueError("Aucune carte Rare ou plus publiée pour la démo.")
    c = await T.get_card(r["id"])
    overlay["seq"] += 1
    overlay["shows"].append({"id": overlay["seq"], "owner": "Test", "card": {**c, "serial": 1, "owner": "Test", "copy_id": -1}, "copy_id": -1})
    _save_overlay()
    return {"show": c["title"]}


async def open_on_stream(user_id: str, display: str, booster_id: int | None = None):
    if not await _is_live():
        return
    try:
        res = await open_booster(user_id, booster_id)
    except ValueError:
        await _say(f"@{display} tu n'as aucun booster à ouvrir. Ils se gagnent avec la récompense de points de chaîne, le podium, les subs et les bits !")
        return
    try:
        left = len(await list_boosters(user_id))
    except Exception:
        left = None
    rest = "" if left is None else (" C'était ton dernier booster !" if left == 0 else f" Il t'en reste {left}.")
    if res.get("secret_from"):
        was = res.pop("secret_from")
        god_reveal(res["owner"] or display, was)
        await _say(f"🌈✨ GOD PACK !!! @{display} ouvre son {KINDS.get(was, {}).get('name', 'booster')}… il cachait un God Pack : que des Mythiques, et peut-être une 1 of 1 !{rest}")
    else:
        await _say(f"🃏 @{display} ouvre son {res['booster']['name']} à l'écran !{rest}")
    res.pop("secret_from", None)
    overlay["seq"] += 1
    overlay["queue"].append({"id": overlay["seq"], **res})
    _save_overlay()


async def open_many_on_stream(user_id: str, display: str, n: int):
    """!ouvrir N : ouvre N boosters d'un coup à l'écran si le viewer en a assez, sinon lui dit combien il en a."""
    if not await _is_live():
        return
    have = len(await list_boosters(user_id))
    if have < n:
        await _say(f"@{display} tu n'as pas assez de boosters : tu n'en as que {have}." if have
                   else f"@{display} tu n'as aucun booster à ouvrir. Ils se gagnent avec la récompense de points de chaîne, le podium, les subs et les bits !")
        return
    opened, gods = 0, 0
    for _ in range(n):
        try:
            res = await open_booster(user_id, None)
        except ValueError:
            break
        opened += 1
        if res.get("secret_from"):
            gods += 1
            god_reveal(res["owner"] or display, res.pop("secret_from"))
        res.pop("secret_from", None)
        overlay["seq"] += 1
        overlay["queue"].append({"id": overlay["seq"], **res})
    _save_overlay()
    if not opened:
        return
    left = have - opened
    rest = " C'étaient tes derniers boosters !" if left == 0 else f" Il t'en reste {left}."
    god = f" 🌈✨ Et il y a {'un God Pack' if gods == 1 else f'{gods} God Packs'} dedans !!!" if gods else ""
    await _say(f"🃏 @{display} ouvre {opened} boosters d'un coup à l'écran !{god}{rest}")


async def show_on_stream(user_id: str, copy_id: int) -> dict:
    """Un viewer montre une de ses cartes (Rare ou plus) à l'écran pendant le live."""
    uid = str(user_id)
    if not await _is_live():
        raise ValueError("Pas de live en ce moment : tu pourras la montrer pendant le prochain stream !")
    cards = await copies_by_id([int(copy_id)])
    c = cards[0] if cards else None
    if not c or c.get("owner_id") != uid or not c.get("revealed") or c.get("status") != "published":
        raise ValueError("Cette carte n'est pas dans ta collection.")
    if c["rarity"] not in SHOW_RARITIES:
        raise ValueError("Seules les cartes Rare, Épique, Légendaire, Mythique et 1 of 1 peuvent passer à l'écran.")
    wait = SHOW_COOLDOWN - (time.time() - _show_last.get(uid, 0))
    if wait > 0:
        raise ValueError(f"Patiente encore {int(wait) + 1} s avant de montrer une autre carte.")
    if any(x["copy_id"] == c["copy_id"] for x in overlay["shows"]) or (overlay["show"] and overlay["show"]["card"]["copy_id"] == c["copy_id"]):
        raise ValueError("Cette carte est déjà dans la file d'attente.")
    if len(overlay["shows"]) >= 6:
        raise ValueError("Il y a déjà plein de cartes en attente, réessaie dans une minute !")
    _show_last[uid] = time.time()
    overlay["seq"] += 1
    overlay["shows"].append({"id": overlay["seq"], "owner": c["owner"], "card": c, "copy_id": c["copy_id"]})
    _save_overlay()
    rname = T.RARITIES[T.RARITY_KEYS.index(c["rarity"])][1]
    await _say(f"✨ {c['owner']} montre sa carte {rname}{' BRILLANTE' if c.get('foil') else ''} « {c['title']} » à l'écran !")
    return {"position": len(overlay["shows"]) + (1 if overlay["opening"] or overlay["show"] else 0)}


def overlay_state() -> dict:
    now = time.time()
    d = overlay["drop"]
    if d and now > d["until"]:
        overlay["drop"] = d = None
    gd = overlay["god"]
    if gd and now > gd["until"]:
        overlay["god"] = gd = None
    if not gd and overlay["gods"]:
        overlay["god"] = gd = {**overlay["gods"].pop(0), "until": now + GOD_SEC}
    op = overlay["opening"]
    if gd and op and now > op["until"]:          # la révélation du God Pack passe avant l'ouverture suivante
        overlay["opening"] = op = None
    if gd:
        pass
    elif (not op or now > op["until"]) and overlay["queue"]:
        nxt = overlay["queue"].pop(0)
        overlay["opening"] = op = {**nxt, "until": now + _opening_sec(nxt.get("cards"))}
    elif op and now > op["until"]:
        overlay["opening"] = op = None
    sh = overlay["show"]
    if sh and now > sh["until"]:
        overlay["show"] = sh = None
    if not sh and not op and overlay["shows"]:   # une carte montrée attend la fin d'une ouverture de booster
        overlay["show"] = sh = {**overlay["shows"].pop(0), "until": now + SHOW_SEC}
    _save_overlay()
    drop = None
    if d:   # la carte reste face cachée à l'écran tant qu'elle n'est pas gagnée (seule sa rareté se voit)
        drop = {"id": d["id"], "rarity": d["card"]["rarity"], "left": max(0, round(d["until"] - now)), "winner": d["winner"], "command": d.get("command", "DropTCG"),
                "card": {**d["card"], "foil": bool(d.get("foil"))} if d["winner"] else None}
    return {"drop": drop, "opening": op and {k: op[k] for k in ("id", "booster", "owner", "cards")},
            "show": sh and {"id": sh["id"], "owner": sh["owner"], "card": sh["card"], "left": max(0, round(sh["until"] - now))},
            "giveaway": (lambda gs: gs if gs and not gs.get("over") else None)(giveaway_state()),
            "foil_hour": (lambda fh: fh if fh["active"] else None)(foil_hour_state()),
            "god": gd and {"id": gd["id"], "owner": gd["owner"], "from": gd["from"]}}


async def drop_routine():
    """Pendant le live : une carte apparaît toutes les N minutes."""
    await asyncio.sleep(90)
    last = time.time()
    while True:
        await asyncio.sleep(30)
        try:
            cfg = (await get_config())["drop"]
            if not cfg["enabled"] or not await _is_live():
                last = time.time()
                continue
            if time.time() - last >= cfg["interval_min"] * 60:
                last = time.time()
                await start_drop()
        except Exception as e:
            logger.error(f"❌ [TCG] Drop automatique : {e}")


async def _say(message: str):
    from app.services import podium_service as P
    await P._say(message)


async def enforce_quotas() -> dict | None:
    """Après une publication : fait respecter les quotas de rareté (si activés)."""
    q = (await get_config()).get("quotas") or {}
    if not q.get("enabled"):
        return None
    try:
        return await T.rebalance_rarities({k: q.get(k) for k in T.QUOTA_STEPS})
    except Exception:
        logger.exception("❌ [TCG] Quotas de rareté")
        return None
