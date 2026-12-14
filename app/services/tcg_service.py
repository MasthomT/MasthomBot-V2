"""TCG Fel-X : cartes à collectionner tirées de la chaîne (viewers, clips, clippers, catégories, streamer, moments).

- Catalogue : tcg_cards. Une carte « brouillon » suit les chiffres de la chaîne à chaque synchronisation ;
  une fois publiée, elle est figée (ses vues, son rang… sont ceux du jour de sa sortie).
- Rareté relative à la chaîne : rang de la carte parmi celles de son type (un clip à 1 000 vues est
  légendaire ici s'il fait partie du top 1 %). Elle fixe le nombre d'exemplaires. Modifiable à la main
  (elle est alors verrouillée et la synchronisation n'y touche plus).
- Exemplaires : tcg_copies (numéro de série, propriétaire).
"""
import ast
import asyncio
import json
import logging
import math
import re
import zlib
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import aiohttp

from app.core.config import settings
from app.core.database import get_db_connection

logger = logging.getLogger("masthbot.tcg")

# (clé, nom, exemplaires, chance d'apparition en %)
RARITIES = [
    ("base", "Base", 1000, 56.4),
    ("commune", "Commune", 500, 27.8),
    ("rare", "Rare", 100, 10.0),
    ("epique", "Épique", 50, 5.0),
    ("legendaire", "Légendaire", 10, 0.5),
    ("mythique", "Mythique", 5, 0.2),
    ("unique", "1 of 1", 1, 0.1),
]
RARITY_KEYS = [r[0] for r in RARITIES]
COPIES = {r[0]: r[2] for r in RARITIES}
TYPES = ["viewer", "moderateur", "clip", "clipper", "categorie", "streamer", "emote", "commande", "record", "felix", "masthou", "champion", "citation", "moment"]
PEOPLE = ("viewer", "moderateur")   # cartes d'une personne du t'chat (un modo a une carte Modérateur)
STATUSES = ["draft", "published", "proposed", "rejected", "retired", "avent"]
# « avent » : carte exclusive du calendrier de l'Avent (look 1 of 1, exemplaires illimités, jamais dans un booster,
# hors classeur, hors trophées de rareté et hors score du classement)
# Part des cartes d'un type (du meilleur au moins bon) pour chaque rareté calculée.
# « 1 of 1 » n'est jamais attribuée automatiquement : seulement à la main (et à la carte Streamer).
TIERS = [("legendaire", 0.01), ("epique", 0.05), ("rare", 0.15), ("commune", 0.45)]
BONUS = {"base": 0, "commune": 25, "rare": 60, "epique": 100, "legendaire": 160, "mythique": 190, "unique": 220}
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
PARIS = ZoneInfo("Europe/Paris")

sync_state = {"running": False, "step": "", "last": None, "error": None, "counts": {}}


# ─────────────────────────── tables ───────────────────────────
_ready = False


async def ensure_tables():
    global _ready
    if _ready:
        return
    async with get_db_connection() as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS tcg_cards (
                id SERIAL PRIMARY KEY,
                type TEXT NOT NULL,
                ref TEXT,
                title TEXT NOT NULL DEFAULT '',
                subtitle TEXT NOT NULL DEFAULT '',
                image TEXT NOT NULL DEFAULT '',
                avatar TEXT NOT NULL DEFAULT '',
                info TEXT NOT NULL DEFAULT '[]',
                flavor TEXT NOT NULL DEFAULT '',
                link TEXT NOT NULL DEFAULT '',
                link_label TEXT NOT NULL DEFAULT '',
                signature TEXT NOT NULL DEFAULT '',
                attack INTEGER NOT NULL DEFAULT 0,
                defense INTEGER NOT NULL DEFAULT 0,
                rarity TEXT NOT NULL DEFAULT 'base',
                rarity_locked BOOLEAN NOT NULL DEFAULT FALSE,
                edited BOOLEAN NOT NULL DEFAULT FALSE,
                status TEXT NOT NULL DEFAULT 'draft',
                score DOUBLE PRECISION NOT NULL DEFAULT 0,
                proposed_by TEXT NOT NULL DEFAULT '',
                season INTEGER NOT NULL DEFAULT 1,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                published_at TIMESTAMPTZ
            )""")
        await db.execute("CREATE UNIQUE INDEX IF NOT EXISTS tcg_cards_type_ref ON tcg_cards (type, ref) WHERE ref IS NOT NULL")
        await db.execute("""
            CREATE TABLE IF NOT EXISTS tcg_copies (
                id SERIAL PRIMARY KEY,
                card_id INTEGER NOT NULL REFERENCES tcg_cards(id) ON DELETE CASCADE,
                serial INTEGER NOT NULL,
                owner_id TEXT NOT NULL,
                owner_name TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT '',
                obtained_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                UNIQUE (card_id, serial)
            )""")
        await db.execute("CREATE INDEX IF NOT EXISTS tcg_copies_owner ON tcg_copies (owner_id)")
        # son / vidéo joué par la carte (cartes Commande)
        await db.execute("ALTER TABLE tcg_cards ADD COLUMN IF NOT EXISTS media TEXT NOT NULL DEFAULT ''")
        # version d'une carte (« fullart » : l'illustration remplit toute la carte) — une carte à part, plus rare
        await db.execute("ALTER TABLE tcg_cards ADD COLUMN IF NOT EXISTS variant TEXT NOT NULL DEFAULT ''")
        # carte Champion : le viewer dont elle montre le portrait (champion du moment)
        await db.execute("ALTER TABLE tcg_cards ADD COLUMN IF NOT EXISTS holder_id TEXT")
        # combien de fois chaque emote de la chaîne passe dans le t'chat (compté depuis l'arrivée des cartes Emote)
        # cartes supprimées à la main : la synchronisation ne les recrée plus jamais
        await db.execute("CREATE TABLE IF NOT EXISTS tcg_banned (type TEXT NOT NULL, ref TEXT NOT NULL, title TEXT NOT NULL DEFAULT '', "
                         "banned_at TIMESTAMPTZ NOT NULL DEFAULT now(), PRIMARY KEY (type, ref))")
        # carte de viewer retirée pour inactivité : elle revient (en brouillon) dès que le viewer reparle dans le t'chat
        await db.execute("ALTER TABLE tcg_banned ADD COLUMN IF NOT EXISTS inactive BOOLEAN NOT NULL DEFAULT FALSE")
        await db.execute("ALTER TABLE tcg_banned ADD COLUMN IF NOT EXISTS msgs_at_ban INTEGER NOT NULL DEFAULT 0")
        await db.execute("CREATE TABLE IF NOT EXISTS tcg_emote_uses (emote_id TEXT PRIMARY KEY, uses INTEGER NOT NULL DEFAULT 0, "
                         "updated_at TIMESTAMPTZ NOT NULL DEFAULT now())")
    _ready = True


# ─────────────────────────── utilitaires ───────────────────────────
def fr_date(iso_or_dt) -> str:
    if not iso_or_dt:
        return ""
    d = iso_or_dt if isinstance(iso_or_dt, datetime) else datetime.fromisoformat(str(iso_or_dt).replace("Z", "+00:00"))
    d = d.astimezone(PARIS)
    return f"{d.day} {MOIS[d.month - 1]} {d.year}"


def fmt_int(n) -> str:
    return f"{int(n or 0):,}".replace(",", " ")


def duration_label(days: float) -> str:
    if days >= 365:
        y = int(days // 365)
        return f"{y} an{'s' if y > 1 else ''}"
    if days >= 30:
        return f"{int(days // 30)} mois"
    return f"{max(1, int(days))} j"


def crown(rarities: dict, scores: dict) -> dict:
    """La meilleure carte d'un type (score le plus haut), si elle est Légendaire, devient Mythique."""
    top = max((r for r in rarities if rarities[r] == "legendaire"), key=lambda r: scores.get(r, 0), default=None)
    if top is not None and scores.get(top, 0) >= max(scores.values(), default=0):
        rarities[top] = "mythique"
    return rarities


def rank_rarities(scores: dict) -> dict:
    """{ref: score} → {ref: rareté} selon le rang dans le type (top 1 % légendaire, puis 4 % épique…)."""
    refs = sorted(scores, key=lambda r: -scores[r])
    n = len(refs)
    out, start = {}, 0
    for key, share in TIERS:
        end = round(n * share)
        if key == "legendaire" and n >= 10:
            end = max(end, 1)       # au moins une légendaire dès 10 cartes
        end = max(end, start)
        for r in refs[start:end]:
            out[r] = key
        start = end
    for r in refs[start:]:
        out[r] = "base"
    return out


# Clips : rareté selon les vues, par rapport à la moyenne des vues des clips de la chaîne
CLIP_STEPS = [("legendaire", 6.0), ("epique", 4.0), ("rare", 2.0), ("commune", 1.0)]   # ≥ 6× la moyenne → Légendaire…


def clip_rarities(views: dict) -> dict:
    """{ref: vues} → {ref: rareté} : Base sous la moyenne, Commune dès la moyenne, Rare 2×, Épique 4×, Légendaire 6×."""
    if not views:
        return {}
    mean = max(1.0, sum(views.values()) / len(views))
    return {r: next((k for k, m in CLIP_STEPS if v >= mean * m), "base") for r, v in views.items()}


# Catégories : rareté selon les heures de live passées dessus (de Commune à Légendaire)
CATEGORY_STEPS = [("legendaire", 150), ("epique", 60), ("rare", 20), ("commune", 0)]
CATEGORY_MIN_HOURS = 1          # en dessous : passage éclair, pas de carte
CATEGORY_SKIP = {"unlisted on twitch"}


PARTNER_TIERS = [("legendaire", 0.07), ("epique", 0.18), ("rare", 0.30)]   # selon les followers ; le reste Commune


def partner_rarities(followers: dict) -> dict:
    refs = sorted(followers, key=lambda r: -followers[r])
    out, start = {}, 0
    for key, share in PARTNER_TIERS:
        end = max(start, start + round(len(refs) * share))
        for r in refs[start:end]:
            out[r] = key
        start = end
    for r in refs[start:]:
        out[r] = "commune"
    return out


# Emotes : selon ce qu'il faut pour pouvoir les utiliser (follow < sub T1 < T2 < T3), une animée monte d'un cran
EMOTE_BASE = {"follower": "commune", "bitstier": "rare", "1000": "commune", "2000": "epique", "3000": "legendaire"}
EMOTE_KIND = {"follower": "Follower", "bitstier": "Bits", "1000": "Sub tier 1", "2000": "Sub tier 2", "3000": "Sub tier 3"}


def emote_rarity(emote: dict) -> str:
    key = emote.get("tier") if emote.get("emote_type") == "subscriptions" else emote.get("emote_type")
    r = EMOTE_BASE.get(key, "commune")
    if "animated" in (emote.get("format") or []) and r in ("commune", "rare", "epique"):
        r = RARITY_KEYS[RARITY_KEYS.index(r) + 1]
    return r


def emote_counts(tag: str) -> dict:
    """Tag IRC « emotes » (id:0-4,6-10/id2:…) → {emote_id: utilisations dans le message}."""
    out = {}
    for part in (tag or "").split("/"):
        eid, _, pos = part.partition(":")
        if eid and pos:
            out[eid] = out.get(eid, 0) + len(pos.split(","))
    return out


async def count_emotes(tag: str):
    counts = emote_counts(tag)
    if not counts:
        return
    try:
        await ensure_tables()
        async with get_db_connection() as db:
            for eid, n in counts.items():
                await db.execute("INSERT INTO tcg_emote_uses (emote_id, uses) VALUES ($1, $2) ON CONFLICT (emote_id) "
                                 "DO UPDATE SET uses = tcg_emote_uses.uses + EXCLUDED.uses, updated_at = now()", (eid[:60], n))
    except Exception as e:
        logger.debug(f"[TCG] Comptage des emotes : {e}")


# Commandes : les commandes du t'chat qui jouent un son à elles (le « ding » générique des commandes d'info ne compte pas)
COMMAND_SOUND_SKIP = {"ding ding.mp3"}


async def _command_rows() -> list:
    async with get_db_connection() as db:
        cur = await db.execute("SELECT c.name, c.response, c.use_count, c.category, c.created_at, c.vip_owner_twitch_id, v.username AS owner "
                               "FROM custom_commands c LEFT JOIN viewers v ON v.twitch_id = c.vip_owner_twitch_id "
                               "WHERE c.is_active AND NOT c.hide_from_list AND c.vip_owner_twitch_id IS NULL")     # pas les sons perso des viewers
        rows = [dict(r) for r in await cur.fetchall()]
    out = []
    for r in rows:
        try:
            resp = json.loads(r["response"] or "{}")
        except Exception:
            continue
        sound = str(resp.get("sound") or "").strip() if isinstance(resp, dict) else ""
        if not sound or sound.casefold() in COMMAND_SOUND_SKIP or "/" in sound or ".." in sound:
            continue
        text = re.sub(r"\bmastho[12]\w+", "", str(resp.get("text") or "")).replace("{username}", "toi").replace("{input}", "…")
        out.append({**r, "sound": sound, "text": re.sub(r"\s+", " ", text).strip()})
    return out


# Classeur : une série par type (les Streamers partenaires à part de Masthou, la série Masthou avec ses cartes Streamer, les Full Art ensemble).
SERIES = {"viewer": "Viewers", "moderateur": "Modérateurs", "clip": "Clips", "clipper": "Clippers", "categorie": "Catégories",
          "streamer": "Masthou", "partenaire": "Streamers partenaires", "emote": "Emotes", "commande": "Commandes",
          "record": "Records", "felix": "Félix", "champion": "Champions", "citation": "Citations", "moment": "Moments", "fullart": "Full Art"}
SERIES_SQL = ("(CASE WHEN c.variant = 'fullart' THEN 'fullart' WHEN c.type = 'streamer' AND c.ref LIKE 'partner-%' THEN 'partenaire' "
              "WHEN c.type = 'masthou' THEN 'streamer' "
              "ELSE c.type END)")


# Full Art : toutes les Emotes et les Catégories Rare ou mieux, un cran au-dessus de la carte normale (Épique au minimum)
FULLART_FROM = {"emote": "base", "categorie": "rare"}


def fullart_rarity(rarity: str) -> str:
    up = RARITY_KEYS[min(RARITY_KEYS.index(rarity) + 1, RARITY_KEYS.index("mythique"))]
    return up if RARITY_KEYS.index(up) >= RARITY_KEYS.index("epique") else "epique"


def fullart_cards(cards: list) -> list:
    """Les versions Full Art des cartes (déjà à leur vraie rareté) : même contenu, ref « fa-… »."""
    out = []
    for c in cards:
        need = FULLART_FROM.get(c["type"])
        if need is None or c.get("variant") or RARITY_KEYS.index(c["rarity"]) < RARITY_KEYS.index(need):
            continue
        r = fullart_rarity(c["rarity"])
        out.append({**c, "ref": "fa-" + c["ref"], "variant": "fullart", "rarity": r,
                    "attack": min(999, c["attack"] + BONUS[r] - BONUS[c["rarity"]]), "defense": min(999, c["defense"] + BONUS[r] - BONUS[c["rarity"]])})
    return out


def category_rarity(hours: float) -> str:
    return next(k for k, h in CATEGORY_STEPS if hours >= h)


def percentiles(values: dict) -> dict:
    """{ref: valeur} → {ref: 0..1} (1 = la plus haute)."""
    refs = sorted(values, key=lambda r: values[r])
    n = len(refs)
    return {r: (i / (n - 1) if n > 1 else 1.0) for i, r in enumerate(refs)}


def power(p: float, rarity: str, salt: str) -> int:
    """Attaque / défense : 150 à 750 selon le rang, + bonus de rareté, + petite variation stable."""
    jitter = zlib.crc32(salt.encode()) % 41 - 20
    return max(50, min(999, 150 + round(p * 600) + BONUS.get(rarity, 0) + jitter))


def row_to_card(r, extra: dict | None = None) -> dict:
    d = dict(r)
    try:
        d["info"] = json.loads(d.get("info") or "[]")
    except Exception:
        d["info"] = []
    d["copies"] = 0 if d.get("status") == "avent" else COPIES.get(d.get("rarity"), 0)     # exclusive Avent : illimitée
    for k in ("created_at", "published_at", "obtained_at"):
        if d.get(k):
            d[k] = d[k].isoformat()
    if extra:
        d.update(extra)
    return d


# ─────────────────────────── Twitch ───────────────────────────
def _headers() -> dict:
    token = (settings.TWITCH_OAUTH_TOKEN or "").replace("oauth:", "").strip()
    return {"Client-ID": settings.TWITCH_CLIENT_ID, "Authorization": f"Bearer {token}"}


async def _get(session, path: str, params) -> dict:
    async with session.get(f"https://api.twitch.tv/helix/{path}", params=params, headers=_headers(),
                           timeout=aiohttp.ClientTimeout(total=15)) as r:
        if r.status != 200:
            raise RuntimeError(f"Twitch {path} : HTTP {r.status}")
        return await r.json()


async def _users(session, ids: list) -> dict:
    out = {}
    ids = [i for i in dict.fromkeys(ids) if i]
    for k in range(0, len(ids), 100):
        data = await _get(session, "users", [("id", i) for i in ids[k:k + 100]])
        out.update({u["id"]: u for u in data.get("data", [])})
    return out


async def _users_by_login(session, logins: list) -> dict:
    out = {}
    logins = [l for l in dict.fromkeys(x.lower() for x in logins if x) if re.fullmatch(r"\w{2,25}", l)]
    for k in range(0, len(logins), 100):
        data = await _get(session, "users", [("login", l) for l in logins[k:k + 100]])
        out.update({u["login"]: u for u in data.get("data", [])})
    return out


def event_details(raw) -> dict:
    """stream_events.details : JSON, dict Python (anciens événements) ou phrase (« A offert 5 abonnement(s) »)."""
    if not raw:
        return {}
    for parse in (json.loads, ast.literal_eval):
        try:
            d = parse(raw)
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    m = re.search(r"(\d+)\s*(abonnement|bits|personne)", raw, re.I)
    if not m:
        return {}
    n, what = int(m.group(1)), m.group(2).lower()
    return {"viewers": n} if what == "personne" else {"count": n} if what == "abonnement" else {"bits": n}


def _int(v) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


async def _raid_rows() -> list:
    """Raids reçus (avec le streamer qui raide connu) : [{login, viewers, at}] du plus ancien au plus récent."""
    async with get_db_connection() as db:
        cur = await db.execute("SELECT id, username, details, timestamp FROM stream_events WHERE event_type = 'raid' "
                               "AND coalesce(username, '') NOT IN ('', 'None') ORDER BY timestamp")
        rows = await cur.fetchall()
    out = []
    for r in rows:
        v = _int(event_details(r["details"]).get("viewers"))
        if v > 0:
            out.append({"id": r["id"], "login": r["username"].strip(), "viewers": v, "at": r["timestamp"]})
    return out


async def _record_rows(categories: list) -> list:
    """Les records de la chaîne : [{key, title, value, label, who, at, game, rarity}] (un nouveau record = une nouvelle carte)."""
    out = []
    async with get_db_connection() as db:
        async def events(t):
            return [dict(r) for r in await (await db.execute(
                "SELECT username, details, timestamp FROM stream_events WHERE event_type = $1", (t,))).fetchall()]
        raids = await _raid_rows()
        if raids:
            r = max(raids, key=lambda x: x["viewers"])
            out.append(dict(key="raid", title="Plus gros raid reçu", value=r["viewers"], label=f"{r['viewers']} viewers", who=r["login"], at=r["at"], rarity="epique"))
        bits = [(e, _int(event_details(e["details"]).get("bits"))) for e in await events("cheer")]
        if bits and max(b for _, b in bits) > 0:
            e, b = max(bits, key=lambda x: x[1])
            out.append(dict(key="bits", title="Plus gros don de bits", value=b, label=f"{fmt_int(b)} bits", who=e["username"], at=e["timestamp"], rarity="epique"))
        gifts = [(e, _int(event_details(e["details"]).get("count"))) for e in await events("subgift")]
        if gifts and max(g for _, g in gifts) > 0:
            e, g = max(gifts, key=lambda x: (x[1], -x[0]["timestamp"].timestamp()))
            out.append(dict(key="subgift", title="Plus de subs offerts d'un coup", value=g, label=f"{g} sub{'s' if g > 1 else ''}", who=e["username"], at=e["timestamp"], rarity="epique"))
        hts = [(e, event_details(e["details"])) for e in await events("hype_train")]
        if hts:
            e, d = max(hts, key=lambda x: (_int(x[1].get("level")), _int(x[1].get("total"))))
            lv = _int(d.get("level"))
            if lv:
                out.append(dict(key="hypetrain", title="Plus gros Hype Train", value=lv, label=f"niveau {lv}", who=e["username"], at=e["timestamp"], rarity="epique"))
        day = await (await db.execute("SELECT day, sum(messages) AS n FROM viewer_daily_stats GROUP BY day ORDER BY n DESC, day LIMIT 1")).fetchone()
        if day and day["n"]:
            out.append(dict(key="chatday", title="Journée la plus bavarde", value=day["n"], label=f"{fmt_int(day['n'])} messages", who="", at=day["day"], rarity="rare"))
        top = await (await db.execute("SELECT d.day, d.messages, v.username FROM viewer_daily_stats d JOIN viewers v ON v.twitch_id = d.twitch_id "
                                      "ORDER BY d.messages DESC, d.day LIMIT 1")).fetchone()
        if top and top["messages"]:
            out.append(dict(key="chatter", title="Plus de messages en un jour", value=top["messages"], label=f"{fmt_int(top['messages'])} messages", who=top["username"], at=top["day"], rarity="rare"))
        fol = await (await db.execute("SELECT timestamp::date AS d, count(*) AS n FROM stream_events WHERE event_type = 'follow' GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 1")).fetchone()
        if fol and fol["n"] > 1:
            out.append(dict(key="follows", title="Plus de follows en un jour", value=fol["n"], label=f"{fol['n']} follows", who="", at=fol["d"], rarity="rare"))
    if categories:
        c = max(categories, key=lambda x: x["max"])
        if c["max"]:
            out.append(dict(key="viewers", title="Record de viewers", value=int(c["max"]), label=f"{fmt_int(c['max'])} viewers", who="", at=None, game=c["name"], box=c["box"], rarity="legendaire"))
    return out


def _record_card(r: dict, holders: dict, channel_name: str, me: dict) -> dict:
    k = f"{r['key']}-{r['value']}"
    raw_who = "" if str(r.get("who") or "") in ("", "None") else str(r["who"])
    u = holders.get(raw_who.lower()) or {}
    who = u.get("display_name") or raw_who
    when = fr_date(r["at"]) if r.get("at") else ""
    sub = " · ".join(x for x in (who, when or r.get("game", "")) if x)
    return dict(
        type="record", ref=k, key=r["key"], title=r["title"], subtitle=sub or channel_name,
        image=r.get("box") or u.get("offline_image_url") or u.get("profile_image_url", "") or me.get("offline_image_url", ""),
        avatar=u.get("profile_image_url", ""), info=[["Record", r["label"]], ["Le", when or "—"]],
        flavor=(f"{r['label']} : le record de {channel_name}" + (f", signé {who}" if who else "") + (f" le {when}" if when else "")
                + (f" sur {r['game']}" if r.get("game") else "") + ".\nÀ battre !"),
        rarity=r["rarity"], score=r["value"], attack=power(.85, r["rarity"], k + "a"), defense=power(.75, r["rarity"], k + "d"))


async def _apply_records(db, rec_cards: list) -> int:
    """Records battus : les cartes déjà existantes de ce record (publiées ou non) prennent le nouveau chiffre, le nouveau détenteur
    et la nouvelle date. La rareté, l'attaque et la défense ne bougent pas (pas d'effet sur les trophées). Un record sans carte → brouillon."""
    n = 0
    for c in rec_cards:
        rows = [dict(r) for r in await (await db.execute(
            "SELECT id, ref, edited, image, avatar, info, score, title, subtitle, flavor FROM tcg_cards "
            "WHERE type = 'record' AND split_part(ref, '-', 1) = $1 ORDER BY id DESC", (c["key"],))).fetchall()]
        if not rows:
            await _upsert(db, c)
            continue
        info = json.dumps(c["info"], ensure_ascii=False)
        taken = any(r["ref"] == c["ref"] for r in rows)
        for i, r in enumerate(rows):
            new = {"ref": c["ref"] if (i == 0 and not taken) else r["ref"],     # (type, ref) est unique : la plus récente porte le nouveau ref
                   "image": c["image"] or r["image"], "avatar": c["avatar"], "info": info, "score": float(c["score"])}
            if not r["edited"]:                                                # textes retouchés à la main : on n'y touche pas
                new.update(title=c["title"], subtitle=c["subtitle"], flavor=c["flavor"])
            diff = {k: v for k, v in new.items() if r.get(k) != v}
            if not diff:
                continue
            ks = list(diff)
            await db.execute(f"UPDATE tcg_cards SET {', '.join(f'{k} = ${j + 1}' for j, k in enumerate(ks))} WHERE id = ${len(ks) + 1}",
                             tuple(diff[k] for k in ks) + (r["id"],))
            n += 1
    return n


_records_task = None


async def refresh_records(delay: float = 0) -> int:
    """Met à jour les cartes Record juste après un raid, des bits, des subs offerts ou un Hype Train dès que l'évènement arrive (sans attendre la synchro des 6 h).
    Le record de viewers, lui, suit la synchro complète."""
    if delay:
        await asyncio.sleep(delay)
    try:
        records = [r for r in await _record_rows([]) if r["key"] != "viewers"]
        bid = settings.TWITCH_BROADCASTER_ID
        async with aiohttp.ClientSession() as s:
            me = (await _users(s, [bid])).get(bid) or {}
            holders = await _users_by_login(s, [r["who"] for r in records if r.get("who")])
        rec_cards = [_record_card(r, holders, me.get("display_name") or "Masthom", me) for r in records]
        async with get_db_connection() as db:
            n = await _apply_records(db, rec_cards)
        if n:
            logger.info(f"🏆 [TCG] Cartes Record mises à jour : {n}")
        return n
    except Exception as e:
        logger.error(f"❌ [TCG] Mise à jour des records : {e}")
        return 0


_records_again = False


async def _records_loop():
    global _records_again
    while True:
        _records_again = False
        await refresh_records()
        if not _records_again:
            return


def schedule_records_refresh():
    """Appelé à chaque raid / bits / subs offerts / Hype Train : la carte Record se met à jour tout de suite.
    Si une mise à jour tourne déjà, on en relance une juste après (pour ne rater aucun évènement)."""
    global _records_task, _records_again
    if _records_task and not _records_task.done():
        _records_again = True
        return
    _records_task = asyncio.create_task(_records_loop())


async def _prune_records(db, current: set, keys: set) -> int:
    """Un record battu : l'ancienne carte encore en brouillon (jamais publiée) disparaît. Les publiées restent, en souvenir."""
    cur = await db.execute("SELECT id, ref FROM tcg_cards WHERE type = 'record' AND status = 'draft' AND ref IS NOT NULL "
                           "AND NOT EXISTS (SELECT 1 FROM tcg_copies k WHERE k.card_id = tcg_cards.id)")
    gone = [r["id"] for r in await cur.fetchall() if r["ref"] not in current and r["ref"].rsplit("-", 1)[0] in keys]
    if gone:
        await db.execute("DELETE FROM tcg_cards WHERE id = ANY($1::int[])", (gone,))
    return len(gone)


async def _games(session, ids: list) -> dict:
    out = {}
    ids = [i for i in dict.fromkeys(ids) if i]
    for k in range(0, len(ids), 100):
        data = await _get(session, "games", [("id", i) for i in ids[k:k + 100]])
        out.update({g["id"]: g["name"] for g in data.get("data", [])})
    return out


async def _partner_streamers(session) -> list:
    """Streamers partenaires suivis par le bot (lives annoncés) : profil Twitch, followers, dernière catégorie, raids échangés."""
    async with get_db_connection() as db:
        logins = [r["login"].lower() for r in await (await db.execute("SELECT login FROM tracked_streamers WHERE is_active = 1")).fetchall()]
        raids = {r["u"]: r["n"] for r in await (await db.execute(
            "SELECT lower(username) AS u, count(*) AS n FROM stream_events WHERE event_type IN ('raid', 'raid_in', 'raid_sent') GROUP BY 1")).fetchall()}
    out = []
    for k in range(0, len(logins), 100):
        users = (await _get(session, "users", [("login", l) for l in logins[k:k + 100]])).get("data") or []
        chans = {c["broadcaster_id"]: c for c in (await _get(session, "channels", [("broadcaster_id", u["id"]) for u in users])).get("data") or []} if users else {}
        for u in users:
            try:
                fol = (await _get(session, "channels/followers", [("broadcaster_id", u["id"]), ("first", "1")])).get("total", 0)
            except Exception:
                fol = 0
            out.append(dict(user=u, followers=fol, game=(chans.get(u["id"]) or {}).get("game_name", ""), raids=raids.get(u["login"].lower(), 0)))
    return out


SULLY = "https://sullygnome.com"
SULLY_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; FelX-TCG)", "X-Requested-With": "XMLHttpRequest"}


async def _category_hours(session, login: str) -> list:
    """Heures de live par catégorie depuis toujours (stats publiques de SullyGnome) : [{name, game_id, hours, avg, max, box}]."""
    async with session.get(f"{SULLY}/channel/{login}/365/games", headers=SULLY_HEADERS, timeout=aiohttp.ClientTimeout(total=20)) as r:
        page = await r.text()
    m = re.search(r'PageInfo = \{.*?"id":(\d+)', page)
    if not m:
        raise RuntimeError("SullyGnome : chaîne introuvable")
    sid, rows, start = m.group(1), [], 0
    while True:
        url = f"{SULLY}/api/tables/channeltables/games/3650/{sid}/%20/1/2/desc/{start}/100"
        async with session.get(url, headers=SULLY_HEADERS, timeout=aiohttp.ClientTimeout(total=20)) as r:
            data = await r.json(content_type=None)
        page_rows = data.get("data") or []
        rows += page_rows
        start += 100
        if not page_rows or start >= int(data.get("recordsTotal") or 0):
            break
    out = []
    for r in rows:
        parts = (r.get("gamesplayed") or "").split("|")
        name = parts[0].strip()
        gid = (re.search(r"ttv-boxart/(\d+)", parts[2]) or [None, ""])[1] if len(parts) > 2 else ""
        out.append(dict(name=name, game_id=gid, hours=(r.get("streamtime") or 0) / 60, avg=r.get("avgviewers") or 0, max=r.get("maxviewers") or 0,
                        box=f"https://static-cdn.jtvnw.net/ttv-boxart/{gid}-285x380.jpg" if gid else ""))
    # jaquettes officielles de Twitch (celles de SullyGnome sont parfois périmées)
    arts = {}
    ids = [o["game_id"] for o in out if o["game_id"]]
    for k in range(0, len(ids), 100):
        for g in (await _get(session, "games", [("id", i) for i in ids[k:k + 100]])).get("data") or []:
            arts[g["id"]] = g
    names = [o["name"] for o in out if o["game_id"] not in arts]      # id inconnu de Twitch (jeu fusionné…) : on cherche par nom
    for k in range(0, len(names), 100):
        for g in (await _get(session, "games", [("name", n) for n in names[k:k + 100]])).get("data") or []:
            arts[g["name"].casefold()] = g
    for o in out:
        g = arts.get(o["game_id"]) or arts.get(o["name"].casefold())
        if g:
            o["game_id"] = o["game_id"] or g["id"]
            if g.get("box_art_url"):
                o["box"] = g["box_art_url"].replace("{width}", "285").replace("{height}", "380")
    return out


async def _all_clips(session, broadcaster_id: str, since: datetime) -> list:
    from app.services.clip_discord_service import _fetch_window, _is_ignored
    clips, start, now = {}, since, datetime.now(timezone.utc)
    while start < now:
        end = min(start + timedelta(days=7), now)
        for c in await _fetch_window(session, _headers(), broadcaster_id, start, end):
            clips[c["id"]] = c
        start = end
        sync_state["step"] = f"Clips : {len(clips)} trouvés (jusqu'au {fr_date(end)})"
    return [c for c in clips.values() if not _is_ignored(c)]


async def _follow_date(session, broadcaster_id: str, user_id: str):
    try:
        data = await _get(session, "channels/followers", [("broadcaster_id", broadcaster_id), ("user_id", user_id)])
        rows = data.get("data") or []
        return rows[0]["followed_at"] if rows else None
    except Exception:
        return None


# ─────────────────────────── viewers ───────────────────────────
# Comptes jamais mis en carte (bots du t'chat).
BOT_NAMES = {"streamelements", "nightbot", "streamlabs", "moobot", "fossabot", "wizebot", "sery_bot", "soundalerts",
             "commanderroot", "streamforlovebot", "kofistreambot", "botrixoficial", "own3d", "blerp", "pokemoncommunitygame"}
# Les viewers « normaux » se répartissent entre Commune et Épique selon leur rang.
VIEWER_TIERS = [("rare", 0.40)]   # non-VIP : top 40 % Rare, le reste Commune (Épique réservé aux VIP)


def is_bot_name(name: str) -> bool:
    n = (name or "").lower()
    return n in BOT_NAMES or n == (settings.TWITCH_BOT_USERNAME or "").lower() or n.endswith("bot")


def viewer_rarities(scores: dict, roles: dict) -> dict:
    """Modo → Légendaire, VIP → Épique, les autres Commune ou Rare selon leur rang (score)."""
    out = {k: "legendaire" for k, r in roles.items() if r == "mod"}
    out.update({k: "epique" for k, r in roles.items() if r == "vip"})
    rest = sorted((k for k in scores if k not in out), key=lambda k: -scores[k])
    n, start = len(rest), 0
    for key, share in VIEWER_TIERS:
        end = max(start, start + round(n * share))
        for k in rest[start:end]:
            out[k] = key
        start = end
    for k in rest[start:]:
        out[k] = "commune"
    return out


def viewer_score(sub_months: int, follow_days: float, seen_days: float) -> float:
    """Ancienneté de sub (le plus fort), ancienneté de follow, et fraîcheur de la dernière visite."""
    recency = max(0.0, 1 - min(seen_days, 365) / 365)          # 1 = vu aujourd'hui, 0 = pas vu depuis un an
    return min(sub_months, 60) * 12 + min(follow_days, 3650) / 3 + recency * 400


async def _paged(session, path: str, params: list) -> list:
    out, cursor = [], None
    while True:
        data = await _get(session, path, params + [("first", "100")] + ([("after", cursor)] if cursor else []))
        out += data.get("data") or []
        cursor = (data.get("pagination") or {}).get("cursor")
        if not cursor or not data.get("data"):
            return out


async def _role_ids(session, bid: str) -> tuple[set, set]:
    """Modos et VIP selon Twitch (None si les droits manquent : on garde alors ceux de la base)."""
    mods = vips = None
    try:
        mods = {u["user_id"] for u in await _paged(session, "moderation/moderators", [("broadcaster_id", bid)])}
    except Exception as e:
        logger.info(f"[TCG] Modos via Twitch indisponibles ({e}) : rôles de la base.")
    try:
        vips = {u["user_id"] for u in await _paged(session, "channels/vips", [("broadcaster_id", bid)])}
    except Exception as e:
        logger.info(f"[TCG] VIP via Twitch indisponibles ({e}) : rôles de la base.")
    return mods, vips


async def get_viewer_extra() -> list:
    """Viewers ajoutés à la main dans l'admin (carte même sans message ni follow)."""
    async with get_db_connection() as db:
        await db.execute("CREATE TABLE IF NOT EXISTS tcg_viewer_extra (twitch_id TEXT PRIMARY KEY, username TEXT NOT NULL, "
                         "added_at TIMESTAMPTZ NOT NULL DEFAULT now())")
        return [dict(r) for r in await (await db.execute("SELECT twitch_id, username, added_at FROM tcg_viewer_extra ORDER BY lower(username)")).fetchall()]


async def add_viewer_extra(username: str) -> dict:
    name = (username or "").strip().lstrip("@").lower()
    if not re.fullmatch(r"[a-z0-9_]{2,25}", name):
        raise ValueError("Pseudo Twitch invalide.")
    async with aiohttp.ClientSession() as s:
        data = await _get(s, "users", [("login", name)])
    u = (data.get("data") or [None])[0]
    if not u:
        raise ValueError(f"« {name} » n'existe pas sur Twitch.")
    await get_viewer_extra()
    async with get_db_connection() as db:
        await db.execute("INSERT INTO tcg_viewer_extra (twitch_id, username) VALUES ($1, $2) ON CONFLICT (twitch_id) DO UPDATE SET username = $2",
                         (u["id"], u["display_name"] or u["login"]))
        await db.execute("INSERT INTO viewers (twitch_id, username) VALUES ($1, $2) ON CONFLICT (twitch_id) DO NOTHING", (u["id"], u["login"]))
    return {"twitch_id": u["id"], "username": u["display_name"] or u["login"]}


async def remove_viewer_extra(twitch_id: str):
    await get_viewer_extra()
    async with get_db_connection() as db:
        await db.execute("DELETE FROM tcg_viewer_extra WHERE twitch_id = $1", (str(twitch_id),))


# 2e ligne des cartes Viewer : une phrase sympa, tirée au hasard (mais toujours la même pour un viewer) parmi celles qui collent à ses infos
VIEWER_LINES = [
    "Félixien certifié, tamponné par la patte de Félix.",
    "Soupçonné d'avoir volé les croquettes de Félix.",
    "A déjà vu Masthom rater le même saut 47 fois.",
    "Karma : en cours de calcul…",
    "Approuvé par Félix après trois reniflages.",
    "Lit le t'chat plus vite que Masthom.",
    "Fait semblant de ne pas avoir vu le dernier rage quit.",
    "Félix l'a déjà ignoré : c'est plutôt bon signe.",
    "Croit encore Masthom quand il dit « dernière partie ».",
    "Ronronnement validé par la direction.",
    "Sait très bien que Masthom ne dort pas vraiment.",
    "Membre officiel de la secte des Félixiens.",
]


def viewer_line(ref: str, role: str, artist: bool, sub_months: int, follow_days, account_years: int, away_days) -> str:
    specific = []
    if role == "mod":
        specific += ["Garde le t'chat propre pendant que Masthom dort.", "Le ban facile, le cœur tendre."]
    elif role == "vip":
        specific += ["VIP : a le droit de caresser Félix. Parfois.", "VIP : passe devant tout le monde à la gamelle."]
    if artist:
        specific.append("Artiste de la chaîne : Félix pose gratuitement.")
    if sub_months >= 12:
        specific.append(f"{sub_months} mois de sub : une place réservée sur le canapé de Félix.")
    elif sub_months >= 3:
        specific.append(f"{sub_months} mois de sub : les croquettes de Félix, c'est un peu grâce à ça.")
    elif sub_months >= 1:
        specific.append("Sub tout neuf : Félix renifle encore la nouvelle recrue.")
    if follow_days is not None and follow_days >= 3 * 365:
        specific.append("Fait partie des meubles (et Félix dort dessus).")
    elif follow_days is not None and follow_days < 30:
        specific.append("Arrivée toute fraîche : Félix n'a pas encore tranché.")
    if account_years >= 10:
        specific.append(f"Sur Twitch depuis {account_years} ans : une relique vivante.")
    if away_days is not None and away_days > 90:
        specific.append("Porté disparu : Félix surveille la porte.")
    pool = specific * 2 + VIEWER_LINES      # les phrases liées au profil sortent plus souvent
    return pool[zlib.crc32(f"line-{ref}".encode()) % len(pool)]


async def _viewer_cards(session, bid: str) -> list:
    """Une carte par follower qui a déjà écrit dans le t'chat, plus TOUS les modos et VIP, plus les ajouts de l'admin."""
    follows = {f["user_id"]: f for f in await _paged(session, "channels/followers", [("broadcaster_id", bid)])}
    mods, vips = await _role_ids(session, bid)
    extra = {e["twitch_id"] for e in await get_viewer_extra()}
    async with get_db_connection() as db:
        cur = await db.execute("SELECT twitch_id, username, watchtime, messages, sub_months, is_mod, is_vip, is_artist, last_seen "
                               "FROM viewers WHERE twitch_id <> $1", (bid,))
        rows = {r["twitch_id"]: dict(r) for r in await cur.fetchall()}
    if mods is None:
        mods = {k for k, v in rows.items() if v["is_mod"]}
    if vips is None:
        vips = {k for k, v in rows.items() if v["is_vip"]}
    forced = (mods | vips | extra) - {bid}
    for k in forced - set(rows):    # modo / VIP jamais vu par le bot : carte quand même
        rows[k] = dict(twitch_id=k, username="", watchtime=0, messages=0, sub_months=0, is_mod=0, is_vip=0, is_artist=0, last_seen=None)
    users = await _users(session, [k for k, v in rows.items() if k in forced or ((v["messages"] or 0) > 0 and k in follows)])
    viewers = []
    for k, v in rows.items():
        v["username"] = v["username"] or (users.get(k) or {}).get("login", "")
        if k in forced:
            if v["username"].lower() not in BOT_NAMES:      # tous les modos/VIP (Félix compris), sauf les bots tiers
                viewers.append(v)
        elif (v["messages"] or 0) > 0 and k in follows and not is_bot_name(v["username"]):
            viewers.append(v)
    viewers = [v for v in viewers if v["twitch_id"] in users]      # compte Twitch supprimé : pas de carte
    now = datetime.now(timezone.utc)
    scores, roles, presence = {}, {}, {}
    for v in viewers:
        k = v["twitch_id"]
        f = follows.get(k)
        fd = datetime.fromisoformat(f["followed_at"].replace("Z", "+00:00")) if f else None
        v["_fdays"] = max(0, (now - fd).days) if fd else 0
        v["_fdate"] = fd
        seen = v["last_seen"].replace(tzinfo=timezone.utc) if v["last_seen"] else None
        v["_seen"] = seen
        roles[k] = "mod" if k in mods else "vip" if k in vips else ""
        scores[k] = viewer_score(v["sub_months"] or 0, v["_fdays"], (now - seen).total_seconds() / 86400 if seen else 365)
        presence[k] = (v["watchtime"] or 0) / 3600 * 10 + (v["messages"] or 0)
    rar, pl, pp = viewer_rarities(scores, roles), percentiles(scores), percentiles(presence)
    cards = []
    for v in viewers:
        k = v["twitch_id"]
        u = users.get(k) or {}
        role = "Modérateur" if roles[k] == "mod" else "VIP" if roles[k] == "vip" else "Artiste" if v["is_artist"] else "Viewer"
        subm = v["sub_months"] or 0
        hours = round((v["watchtime"] or 0) / 3600)   # watchtime en secondes
        acc = fr_date(u.get("created_at")) if u.get("created_at") else ""
        acc_years = (now - datetime.fromisoformat(u["created_at"].replace("Z", "+00:00"))).days // 365 if u.get("created_at") else 0
        cards.append(dict(
            type="moderateur" if roles[k] == "mod" else "viewer", ref=k, title=u.get("display_name") or v["username"],
            subtitle="Modo de la chaîne" if roles[k] == "mod" else role,
            image=u.get("profile_image_url", ""),
            info=[["Follow", duration_label(v["_fdays"]) if v["_fdate"] else "—"], ["Sub", f"{subm} mois" if subm else "non"]],
            flavor=(f"Follow depuis le {fr_date(v['_fdate'])}." if v["_fdate"] else (f"Compte créé le {acc}." if acc else ""))
                   + "\n" + viewer_line(k, roles[k], bool(v["is_artist"]), subm, v["_fdays"] if v["_fdate"] else None, acc_years,
                                         (now - v["_seen"]).days if v["_seen"] else None),
            rarity=rar[k], score=round(scores[k], 1), attack=power(pp[k], rar[k], k + "a"), defense=power(pl[k], rar[k], k + "d")))
    return cards


async def _retype_people(db, cards: list):
    """Un viewer devenu modo (ou l'inverse) : sa carte change de type, tant que personne n'en a d'exemplaire."""
    for c in cards:
        await db.execute(
            "UPDATE tcg_cards SET type = $1 WHERE ref = $2 AND type IN ('viewer', 'moderateur') AND type <> $1 "
            "AND NOT EXISTS (SELECT 1 FROM tcg_copies x WHERE x.card_id = tcg_cards.id) "
            "AND NOT EXISTS (SELECT 1 FROM tcg_cards o WHERE o.type = $1 AND o.ref = $2)", (c["type"], c["ref"]))
    # un modo redevenu simple viewer : sa carte ne reste pas Légendaire (sauf rareté fixée à la main dans l'admin)
    for t, cap in RARITY_CAP.items():
        above = RARITY_KEYS[RARITY_KEYS.index(cap) + 1:]
        cur = await db.execute("SELECT id, rarity FROM tcg_cards WHERE type = $1 AND rarity = ANY($2::text[]) AND NOT rarity_locked", (t, above))
        for r in await cur.fetchall():
            d = BONUS[cap] - BONUS[r["rarity"]]
            await db.execute("UPDATE tcg_cards SET rarity = $1, attack = GREATEST(0, attack + $2), defense = GREATEST(0, defense + $2) WHERE id = $3",
                             (cap, d, r["id"]))


async def _prune_viewers(db, keep: set) -> int:
    """Retire les brouillons Viewer qui ne remplissent plus les conditions (jamais parlé, plus follower…)."""
    cur = await db.execute("SELECT id, ref FROM tcg_cards WHERE type IN ('viewer', 'moderateur') AND status = 'draft' AND NOT edited "
                           "AND NOT EXISTS (SELECT 1 FROM tcg_copies c WHERE c.card_id = tcg_cards.id)")
    gone = [r["id"] for r in await cur.fetchall() if r["ref"] not in keep]
    for i in gone:
        await db.execute("DELETE FROM tcg_cards WHERE id = $1", (i,))
    return len(gone)


async def refresh_viewer_lines() -> int:
    """Remet le texte (Follow + phrase) des cartes Viewer / Modérateur déjà publiées, sauf celles retouchées à la main."""
    async with aiohttp.ClientSession() as s:
        cards = await _viewer_cards(s, settings.TWITCH_BROADCASTER_ID)
    n = 0
    async with get_db_connection() as db:
        for c in cards:
            cur = await db.execute("UPDATE tcg_cards SET flavor = $1 WHERE type = $2 AND ref = $3 AND NOT edited AND flavor <> $1 RETURNING id",
                                   (c["flavor"], c["type"], c["ref"]))
            n += len(await cur.fetchall())
    return n


async def sync_viewers() -> dict:
    """Synchronisation des seules cartes Viewer (après un follow ou le premier message d'un follower)."""
    if sync_state["running"]:
        return {}
    await ensure_tables()
    bid = settings.TWITCH_BROADCASTER_ID
    async with aiohttp.ClientSession() as s:
        cards = await _viewer_cards(s, bid)
    counts = {"new": 0, "updated": 0, "frozen": 0, "banned": 0, "revived": 0}
    async with get_db_connection() as db:
        await _retype_people(db, cards)
        locked = await _locked_rarities(db)
        auto_pub = (await (await db.execute("SELECT count(*) AS n FROM tcg_cards WHERE type IN ('viewer', 'moderateur') AND status = 'published'")).fetchone())["n"] > 0
        for c in cards:
            if (c["type"], c["ref"]) in locked:
                lr = locked[(c["type"], c["ref"])]
                c["attack"] += BONUS[lr] - BONUS[c["rarity"]]; c["defense"] += BONUS[lr] - BONUS[c["rarity"]]
                c["rarity"] = lr
            res = await _upsert(db, c)
            counts[res] += 1
            if res == "new" and auto_pub:       # les cartes Viewer sont déjà en circulation : la nouvelle sort direct (une carte revenue reste en brouillon)
                await db.execute("UPDATE tcg_cards SET status = 'published', published_at = now() WHERE type = $1 AND ref = $2", (c["type"], c["ref"]))
        counts["removed"] = await _prune_viewers(db, {c["ref"] for c in cards})
    if counts["new"] or counts["revived"]:
        logger.info(f"🃏 [TCG] Cartes Viewer : {counts}")
    return counts


_viewer_sync_task = None
_follow_checked: set = set()


def request_viewer_sync(delay: int = 60):
    """Programme une synchro Viewer (regroupe les demandes rapprochées)."""
    global _viewer_sync_task
    if _viewer_sync_task and not _viewer_sync_task.done():
        return

    async def _run():
        await asyncio.sleep(delay)
        try:
            await sync_viewers()
        except Exception as e:
            logger.error(f"❌ [TCG] Synchro Viewer : {e}")
    _viewer_sync_task = asyncio.create_task(_run())


_viewer_refs: set | None = None


async def on_chatter(user_id: str, name: str):
    """Premier message vu d'un viewer sans carte : s'il follow, sa carte est créée."""
    global _viewer_refs
    uid = str(user_id)
    if uid in _follow_checked or uid == settings.TWITCH_BROADCASTER_ID or is_bot_name(name):
        return
    _follow_checked.add(uid)
    try:
        if _viewer_refs is None:
            async with get_db_connection() as db:
                _viewer_refs = {r["ref"] for r in await (await db.execute("SELECT ref FROM tcg_cards WHERE type IN ('viewer', 'moderateur')")).fetchall()}
        if uid in _viewer_refs:
            return
        async with aiohttp.ClientSession() as s:
            if await _follow_date(s, settings.TWITCH_BROADCASTER_ID, uid):
                _viewer_refs.add(uid)
                request_viewer_sync()
    except Exception as e:
        logger.error(f"❌ [TCG] Carte du viewer {name} : {e}")


# ─────────────────────────── synchronisation ───────────────────────────
async def _upsert(db, card: dict):
    """Crée la carte, ou met à jour un brouillon. Une carte publiée (ou retirée) n'est plus modifiée."""
    cur = await db.execute("SELECT id, status, rarity_locked, edited FROM tcg_cards WHERE type = $1 AND ref = $2", (card["type"], card["ref"]))
    row = await cur.fetchone()
    info = json.dumps(card.get("info", []), ensure_ascii=False)
    revived = False
    if not row and await _is_banned(db, card["type"], card["ref"]):
        if not await _revive_inactive(db, card["type"], card["ref"]):
            return "banned"
        revived = True
    if not row:
        await db.execute(
            "INSERT INTO tcg_cards (type, ref, title, subtitle, image, avatar, info, flavor, link, link_label, signature, "
            "attack, defense, rarity, score, media, variant) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17)",
            (card["type"], card["ref"], card["title"], card.get("subtitle", ""), card.get("image", ""), card.get("avatar", ""), info,
             card.get("flavor", ""), card.get("link", ""), card.get("link_label", ""), card.get("signature", ""),
             card["attack"], card["defense"], card["rarity"], float(card.get("score", 0)), card.get("media", ""), card.get("variant", "")))
        if revived:
            logger.info(f"🃏 [TCG] {card['title']} reparle dans le t'chat : sa carte Viewer revient en brouillon.")
        return "revived" if revived else "new"
    if row["status"] != "draft":
        return "frozen"
    sets = ["image = $1", "avatar = $2", "info = $3", "attack = $4", "defense = $5", "score = $6", "link = $7", "media = $8"]
    vals = [card.get("image", ""), card.get("avatar", ""), info, card["attack"], card["defense"], float(card.get("score", 0)), card.get("link", ""), card.get("media", "")]
    if not row["rarity_locked"]:
        vals.append(card["rarity"]); sets.append(f"rarity = ${len(vals)}")
    if not row["edited"]:   # textes retouchés à la main : on ne les écrase pas
        for k in ("title", "subtitle", "flavor", "link_label"):
            vals.append(card.get(k, "")); sets.append(f"{k} = ${len(vals)}")
    vals.append(row["id"])
    await db.execute(f"UPDATE tcg_cards SET {', '.join(sets)} WHERE id = ${len(vals)}", tuple(vals))
    return "updated"


async def _revive_inactive(db, type_: str, ref: str) -> bool:
    """Carte retirée pour inactivité : si le viewer a écrit dans le t'chat depuis, on la lève de la liste noire."""
    if type_ not in PEOPLE:
        return False
    row = await (await db.execute(
        "SELECT b.type FROM tcg_banned b JOIN viewers v ON v.twitch_id = b.ref WHERE b.ref = $1 AND b.type = ANY($2::text[]) "
        "AND b.inactive AND coalesce(v.messages, 0) > b.msgs_at_ban", (ref, list(PEOPLE)))).fetchone()
    if not row:
        return False
    await db.execute("DELETE FROM tcg_banned WHERE ref = $1 AND type = ANY($2::text[])", (ref, list(PEOPLE)))
    return True


async def ban_inactive(card_ids: list) -> int:
    """Retire des cartes Viewer pour inactivité (elles reviendront en brouillon si le viewer reparle)."""
    async with get_db_connection() as db:
        cur = await db.execute(
            "INSERT INTO tcg_banned (type, ref, title, inactive, msgs_at_ban) SELECT c.type, c.ref, c.title, TRUE, coalesce(v.messages, 0) "
            "FROM tcg_cards c LEFT JOIN viewers v ON v.twitch_id = c.ref WHERE c.id = ANY($1::int[]) AND c.ref IS NOT NULL "
            "ON CONFLICT (type, ref) DO UPDATE SET inactive = TRUE, msgs_at_ban = EXCLUDED.msgs_at_ban RETURNING ref", (list(card_ids),))
        return len(await cur.fetchall())


async def _is_banned(db, type_: str, ref: str) -> bool:
    """Carte supprimée à la main (ou sa Full Art) : on ne la recrée pas."""
    refs = [ref, ref[3:]] if (ref or "").startswith("fa-") else [ref]
    types = [type_] + (["viewer", "moderateur"] if type_ in PEOPLE else [])     # un viewer devenu modo reste banni
    cur = await db.execute("SELECT 1 FROM tcg_banned WHERE type = ANY($1::text[]) AND ref = ANY($2::text[])", (types, refs))
    return await cur.fetchone() is not None


async def ban_card(type_: str, ref: str, title: str = ""):
    await ensure_tables()
    async with get_db_connection() as db:
        await db.execute("INSERT INTO tcg_banned (type, ref, title) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING", (type_, str(ref), title))


async def unban_card(type_: str, ref: str):
    async with get_db_connection() as db:
        await db.execute("DELETE FROM tcg_banned WHERE type = $1 AND ref = $2", (type_, str(ref)))


async def list_banned() -> list:
    await ensure_tables()
    async with get_db_connection() as db:
        return [dict(r) for r in await (await db.execute("SELECT type, ref, title, banned_at, inactive FROM tcg_banned ORDER BY banned_at DESC")).fetchall()]


async def _locked_rarities(db) -> dict:
    cur = await db.execute("SELECT type, ref, rarity FROM tcg_cards WHERE ref IS NOT NULL AND (rarity_locked OR status <> 'draft')")
    return {(r["type"], r["ref"]): r["rarity"] for r in await cur.fetchall()}


async def sync_all() -> dict:
    """Génère / met à jour les cartes Viewer, Clip, Clipper et Streamer depuis Twitch et la base."""
    if sync_state["running"]:
        return sync_state
    sync_state.update(running=True, error=None, step="Démarrage…", counts={})
    try:
        await ensure_tables()
        bid = settings.TWITCH_BROADCASTER_ID
        async with aiohttp.ClientSession() as s:
            me = (await _users(s, [bid])).get(bid) or {}
            channel_name = me.get("display_name") or "Masthom"
            created = datetime.fromisoformat(me["created_at"].replace("Z", "+00:00")) if me.get("created_at") else datetime(2016, 1, 1, tzinfo=timezone.utc)
            try:
                followers = (await _get(s, "channels/followers", [("broadcaster_id", bid), ("first", "1")])).get("total", 0)
            except Exception:
                followers = 0

            sync_state["step"] = "Clips…"
            clips = await _all_clips(s, bid, created)
            sync_state["step"] = "Jeux et avatars…"
            games = await _games(s, [c.get("game_id") for c in clips])

            users = await _users(s, [c["creator_id"] for c in clips])
            sync_state["step"] = "Viewers (followers qui ont déjà parlé)…"
            viewer_cards = await _viewer_cards(s, bid)
            try:                                    # les Clippers aussi doivent suivre la chaîne
                follow_ids = {f["user_id"] for f in await _paged(s, "channels/followers", [("broadcaster_id", bid)])}
            except Exception as e:
                logger.warning(f"⚠️ [TCG] Followers indisponibles ({e}) : Clippers non filtrés cette fois.")
                follow_ids = None
            sync_state["step"] = "Streamers partenaires…"
            partners = await _partner_streamers(s)
            sync_state["step"] = "Emotes de la chaîne…"
            try:
                emotes = (await _get(s, "chat/emotes", [("broadcaster_id", bid)])).get("data", [])
            except Exception as e:
                logger.warning(f"⚠️ [TCG] Emotes indisponibles ({e}) : cartes Emote inchangées.")
                emotes = []
            sync_state["step"] = "Catégories (heures de live)…"
            try:
                categories = await _category_hours(s, me.get("login") or settings.TWITCH_CHANNEL.replace("#", ""))
            except Exception as e:      # site externe indisponible : on garde les cartes Catégorie existantes
                logger.warning(f"⚠️ [TCG] Heures par catégorie indisponibles ({e}) : cartes Catégorie inchangées.")
                categories = []

        now = datetime.now(timezone.utc)
        cards = []

        # ── Clips ──
        views = {c["id"]: c.get("view_count", 0) for c in clips}
        age = {c["id"]: -datetime.fromisoformat(c["created_at"].replace("Z", "+00:00")).timestamp() for c in clips}
        rar, pv, pa = crown(clip_rarities(views), views), percentiles(views), percentiles(age)
        for c in clips:
            game = games.get(c.get("game_id"), "")
            dur = int(round(c.get("duration") or 0))
            cards.append(dict(
                type="clip", ref=c["id"], title=c["title"].strip() or "Clip sans titre", subtitle=game,
                image=c.get("thumbnail_url", ""), avatar=(users.get(c["creator_id"]) or {}).get("profile_image_url", ""),
                info=[["Vues", fmt_int(c["view_count"])], ["Durée", f"{dur // 60}:{dur % 60:02d}"]],
                flavor=f"Clippé par {c['creator_name']} le {fr_date(c['created_at'])}.\n{fmt_int(c['view_count'])} vues au tirage.",   # le jeu est déjà en sous-titre
                link=c.get("url", ""), link_label="Replay", rarity=rar[c["id"]], score=c["view_count"],
                attack=power(pv[c["id"]], rar[c["id"]], c["id"] + "a"), defense=power(pa[c["id"]], rar[c["id"]], c["id"] + "d")))

        # ── Clippers ──
        by = {}
        for c in clips:
            if c["creator_id"] == bid:      # le streamer a déjà sa carte Streamer
                continue
            if follow_ids is not None and c["creator_id"] not in follow_ids:     # plus (ou pas) follower : pas de carte Clipper
                continue
            b = by.setdefault(c["creator_id"], {"name": c["creator_name"], "clips": [], "views": 0})
            b["clips"].append(c); b["views"] += c.get("view_count", 0)
        tot = {k: b["views"] for k, b in by.items()}
        cnt = {k: len(b["clips"]) for k, b in by.items()}
        rar, pv, pc = crown(rank_rarities(tot), tot), percentiles(tot), percentiles(cnt)
        ranking = sorted(tot, key=lambda k: -tot[k])
        for k, b in by.items():
            best = max(b["clips"], key=lambda c: c.get("view_count", 0))
            first = min(b["clips"], key=lambda c: c["created_at"])
            u = users.get(k) or {}
            cards.append(dict(
                type="clipper", ref=k, title=u.get("display_name") or b["name"], subtitle=("1ᵉʳ" if ranking.index(k) == 0 else f"{ranking.index(k) + 1}ᵉ") + " clippeur de la chaîne",
                image=best.get("thumbnail_url", ""), avatar=u.get("profile_image_url", ""),
                info=[["Clips", fmt_int(len(b["clips"]))], ["Vues", fmt_int(b["views"])]],
                flavor=f"Meilleur clip : « {best['title'].strip()} » ({fmt_int(best['view_count'])} vues).\nPremier clip le {fr_date(first['created_at'])}.",
                rarity=rar[k], score=b["views"], attack=power(pv[k], rar[k], k + "a"), defense=power(pc[k], rar[k], k + "d")))

        # ── Catégories : selon les heures de live passées dessus ──
        cats = [c for c in categories if c["hours"] >= CATEGORY_MIN_HOURS and c["name"].casefold() not in CATEGORY_SKIP and (c["game_id"] or c["name"])]
        hrs = {c["game_id"] or c["name"]: c["hours"] for c in cats}
        avg = {c["game_id"] or c["name"]: c["avg"] for c in cats}
        ph, pa = percentiles(hrs), percentiles(avg)
        for i, c in enumerate(sorted(cats, key=lambda c: -c["hours"])):
            k, h, r = c["game_id"] or c["name"], round(c["hours"]), ("mythique" if i == 0 and category_rarity(c["hours"]) == "legendaire" else category_rarity(c["hours"]))
            cards.append(dict(
                type="categorie", ref=k, title=c["name"], subtitle=("Catégorie la plus streamée" if i == 0 else f"{i + 1}ᵉ catégorie la plus streamée"),
                image=c["box"], info=[["Heures de live", f"{fmt_int(h)} h"], ["Record", f"{fmt_int(c['max'])} viewers"]],
                flavor=f"{fmt_int(h)} h de live sur la chaîne.\nEn moyenne {fmt_int(c['avg'])} viewers, record à {fmt_int(c['max'])}.",
                rarity=r, score=c["hours"], attack=power(ph[k], r, k + "a"), defense=power(pa[k], r, k + "d")))

        # ── Emotes de la chaîne ──
        async with get_db_connection() as db:
            uses = {r["emote_id"]: r["uses"] for r in await (await db.execute("SELECT emote_id, uses FROM tcg_emote_uses")).fetchall()}
        eu = {e["id"]: uses.get(e["id"], 0) for e in emotes}
        pu = percentiles(eu)
        for e in emotes:
            k, r = e["id"], emote_rarity(e)
            kind = EMOTE_KIND.get(e.get("tier") if e.get("emote_type") == "subscriptions" else e.get("emote_type"), "Emote")
            anim = "animated" in (e.get("format") or [])
            name = e["name"][7:] if re.match(r"mastho[12]\w", e["name"]) else e["name"]      # préfixe des emotes de la chaîne (mastho1, avant mastho2)
            cards.append(dict(
                type="emote", ref=k, title=name, subtitle=f"Emote {kind.lower()}" + (" · animée" if anim else ""),
                image=f"https://static-cdn.jtvnw.net/emoticons/v2/{k}/{'animated' if anim else 'static'}/dark/3.0",
                info=[["Accès", kind], ["Dans le t'chat", fmt_int(eu[k]) + " ×"]],
                flavor=f"{e['name']}\n" + ("Réservée aux subs." if e.get("emote_type") == "subscriptions" else
                                            "Débloquée avec les bits." if e.get("emote_type") == "bitstier" else "Pour tous les followers."),
                rarity=r, score=eu[k], attack=power(pu[k], r, k + "a"), defense=power(.5 + (zlib.crc32(k.encode()) % 50) / 100, r, k + "d")))

        # ── Commandes qui jouent un son ──
        cmds = await _command_rows()
        cu = {c["name"]: c["use_count"] or 0 for c in cmds}
        crar, pc2 = crown(rank_rarities(cu), cu), percentiles(cu)
        for c in cmds:
            k, r = c["name"], crar[c["name"]]
            vip = c["vip_owner_twitch_id"]
            cards.append(dict(
                type="commande", ref=k, title="!" + k, subtitle=(f"Le son perso de {c['owner']}" if vip and c["owner"] else "Commande son du t'chat"),
                media="/static/commands/sounds/" + c["sound"],
                avatar="", info=[["Utilisée", fmt_int(cu[k]) + " ×"], ["Rubrique", (c["category"] or "Sons")[:20]]],
                flavor=(c["text"][:180] or f"Tape !{k} dans le t'chat pendant le live."),
                rarity=r, score=cu[k], attack=power(pc2[k], r, k + "a"), defense=power(1 - pc2[k] * .5, r, k + "d")))

        # ── Records de la chaîne : la carte du record se met à jour quand il est battu (même publiée) ──
        records = await _record_rows(cats if categories else [])
        async with aiohttp.ClientSession() as s2:
            holders = await _users_by_login(s2, [r["who"] for r in records if r.get("who")])
        rec_cards = [_record_card(r, holders, channel_name, me) for r in records]
        rec_refs = {c["ref"] for c in rec_cards}

        # ── Viewers : followers qui ont déjà parlé ──
        cards += viewer_cards

        # ── Masthou : la carte signature du streamer, en plusieurs versions (catégorie Masthou) ──
        years = max(1, (now - created).days // 365)
        for r, atk, dfn in (("epique", 820, 760), ("legendaire", 905, 870), ("mythique", 950, 935), ("unique", 999, 999)):
            cards.append(dict(
                type="masthou", ref=f"streamer-{r}", title=channel_name, subtitle="Streamer · la carte signature",
                image=me.get("offline_image_url") or me.get("profile_image_url", ""), avatar=me.get("profile_image_url", ""),
                info=[["Followers", fmt_int(followers)], ["Clips", fmt_int(len(clips))]],
                flavor=f"Sur Twitch depuis le {fr_date(created)} ({years} an{'s' if years > 1 else ''}).\nAccompagné de Félix, le chat noir aux yeux verts.",
                signature=channel_name if r == "unique" else "", rarity=r, score=0, attack=atk, defense=dfn))

        # ── Streamers partenaires : rareté selon leurs followers ──
        fol = {p["user"]["id"]: p["followers"] for p in partners}
        rds = {p["user"]["id"]: p["raids"] for p in partners}
        prar, pf, pr = crown(partner_rarities(fol), fol), percentiles(fol), percentiles(rds)
        for p in partners:
            u, k = p["user"], p["user"]["id"]
            created_p = datetime.fromisoformat(u["created_at"].replace("Z", "+00:00"))
            raid_txt = f"{p['raids']} raid{'s' if p['raids'] > 1 else ''} échangé{'s' if p['raids'] > 1 else ''} avec {channel_name}." if p["raids"] else f"Partenaire de {channel_name}."
            cards.append(dict(
                type="streamer", ref=f"partner-{k}", title=u.get("display_name") or u["login"], subtitle="Streamer partenaire" + (f" · {p['game']}" if p["game"] else ""),
                image=u.get("offline_image_url") or u.get("profile_image_url", ""), avatar=u.get("profile_image_url", ""),
                info=[["Followers", fmt_int(p["followers"])], ["Raids", fmt_int(p["raids"])]],
                flavor=f"Sur Twitch depuis le {fr_date(created_p)}.\n{raid_txt}",
                link=f"https://www.twitch.tv/{u['login']}", link_label="Chaîne",
                rarity=prar[k], score=p["followers"], attack=power(pf[k], prar[k], k + "a"), defense=power(pr[k], prar[k], k + "d")))

        counts = {"new": 0, "updated": 0, "frozen": 0, "banned": 0, "revived": 0}
        async with get_db_connection() as db:
            await _retype_people(db, viewer_cards)
            locked = await _locked_rarities(db)
            def fix(c):
                if (c["type"], c["ref"]) in locked:     # rareté fixée : l'attaque/défense suit la vraie rareté
                    lr = locked[(c["type"], c["ref"])]
                    c["attack"] += BONUS[lr] - BONUS[c["rarity"]]; c["defense"] += BONUS[lr] - BONUS[c["rarity"]]
                    c["rarity"] = lr
            for c in cards:
                fix(c)
            fa = fullart_cards(cards)          # d'après la vraie rareté de la carte normale
            for c in fa:
                fix(c)
            for c in cards + fa:
                counts[await _upsert(db, c)] += 1
            counts["records_updated"] = await _apply_records(db, rec_cards)
            counts["fullart"] = len(fa)
            counts["removed"] = await _prune_viewers(db, {c["ref"] for c in viewer_cards})
            counts["records_pruned"] = await _prune_records(db, rec_refs, {r["key"] for r in records})
        counts["clips"], counts["clippers"], counts["viewers"], counts["categories"], counts["partners"] = len(clips), len(by), len(viewer_cards), len(cats), len(partners)
        counts["emotes"], counts["commandes"], counts["records"] = len(emotes), len(cmds), len(records)
        sync_state.update(counts=counts, last=datetime.now(timezone.utc).isoformat(), step="Terminé")
        logger.info(f"🃏 [TCG] Synchronisation : {counts}")
    except Exception as e:
        logger.exception("❌ [TCG] Synchronisation impossible")
        sync_state.update(error=str(e), step="Erreur")
    finally:
        sync_state["running"] = False
    return sync_state


# ─────────────────────────── catalogue / exemplaires ───────────────────────────
async def list_cards(status: str | None = None, type_: str | None = None) -> list:
    await ensure_tables()
    where, vals = [], []
    if status:
        vals.append(status); where.append(f"c.status = ${len(vals)}")
    if type_:
        vals.append(type_); where.append(f"c.type = ${len(vals)}")
    sql = ("SELECT c.*, (SELECT count(*) FROM tcg_copies k WHERE k.card_id = c.id) AS minted FROM tcg_cards c"
           + (" WHERE " + " AND ".join(where) if where else "")
           + " ORDER BY array_position($" + str(len(vals) + 1) + "::text[], c.rarity) DESC, c.score DESC, c.id")
    vals.append(RARITY_KEYS)
    async with get_db_connection() as db:
        cur = await db.execute(sql, tuple(vals))
        return [row_to_card(r) for r in await cur.fetchall()]


async def get_card(card_id: int) -> dict | None:
    await ensure_tables()
    async with get_db_connection() as db:
        cur = await db.execute("SELECT c.*, (SELECT count(*) FROM tcg_copies k WHERE k.card_id = c.id) AS minted FROM tcg_cards c WHERE c.id = $1", (card_id,))
        r = await cur.fetchone()
    return row_to_card(r) if r else None


EDITABLE = {"title": str, "subtitle": str, "image": str, "avatar": str, "media": str, "flavor": str, "link": str, "link_label": str,
            "signature": str, "attack": int, "defense": int, "rarity": str, "status": str, "season": int}


async def update_card(card_id: int, data: dict) -> dict:
    card = await get_card(card_id)
    if not card:
        raise ValueError("Carte introuvable.")
    sets, vals = [], []
    for k, t in EDITABLE.items():
        if k not in data:
            continue
        v = data[k]
        if t is int:
            v = max(0, min(999 if k in ("attack", "defense") else 99, int(v)))
        else:
            v = str(v or "").strip()[:500]
        if k == "rarity":
            if v not in RARITY_KEYS:
                raise ValueError("Rareté inconnue.")
            if in_range(card["type"], v) != v:
                lo, hi = RARITY_RANGE[card["type"]]
                raise ValueError(f"Une carte {card['type']} doit être entre {lo} et {hi}.")
            if card["minted"] > COPIES[v] and card["status"] != "avent":
                raise ValueError(f"Déjà {card['minted']} exemplaires distribués : trop pour la rareté {v}.")
            if v != card["rarity"]:
                sets.append("rarity_locked = TRUE")
        if k == "status" and v not in STATUSES:
            raise ValueError("Statut inconnu.")
        if k in ("title", "subtitle", "flavor", "link_label") and v != card.get(k):
            sets.append("edited = TRUE")
        if k == "media" and v and not (v.startswith("https://") or v.startswith("/static/")):
            raise ValueError("Le son doit être une adresse https:// ou un fichier /static/…")
        if k == "link" and v and not v.startswith("https://"):
            raise ValueError("Le lien doit commencer par https://")
        vals.append(v); sets.append(f"{k} = ${len(vals)}")
    if "info" in data and isinstance(data["info"], list):
        info = [[str(a)[:20], str(b)[:30]] for a, b in data["info"][:2]]
        vals.append(json.dumps(info, ensure_ascii=False)); sets.append(f"info = ${len(vals)}")
    if data.get("status") == "published" and card["status"] != "published":
        sets.append("published_at = now()")
    if data.get("rarity_locked") is False:
        sets.append("rarity_locked = FALSE")
    if not sets:
        return card
    vals.append(card_id)
    async with get_db_connection() as db:
        await db.execute(f"UPDATE tcg_cards SET {', '.join(dict.fromkeys(sets))} WHERE id = ${len(vals)}", tuple(vals))
    return await get_card(card_id)


def parse_citation(text: str) -> tuple:
    """« !citation la phrase - auteur » ou « !citation @auteur la phrase » → (phrase, auteur)."""
    text = (text or "").strip().strip("«»\"“” ")
    author = ""
    m = re.match(r"^@(\w{2,25})\s+(.+)$", text)
    if m:
        author, text = m.group(1), m.group(2)
    else:
        m = re.match(r"^(.+?)\s+[-–—]\s*@?(\w{2,25})$", text)
        if m:
            text, author = m.group(1), m.group(2)
    return text.strip().strip("«»\"“” "), author


def unescape_tag(value: str) -> str:
    """Valeur d'un tag IRC Twitch (\\s = espace, \\: = point-virgule…) → texte normal."""
    return re.sub(r"\\(.)", lambda m: {"s": " ", ":": ";", "\\": "\\", "r": "", "n": " "}.get(m.group(1), m.group(1)), value or "")


def reply_quote(tags: dict) -> tuple:
    """Message auquel on répond (« Répondre » sur Twitch) → (phrase, pseudo affiché, login), ou ("", "", "")."""
    body = unescape_tag((tags or {}).get("reply-parent-msg-body", "")).strip()
    body = re.sub(r"^@\w+[,:]?\s+", "", body)          # le message cité était lui-même une réponse
    login = (tags or {}).get("reply-parent-user-login", "")
    name = unescape_tag((tags or {}).get("reply-parent-display-name", "")) or login
    return body, name, login


async def propose_citation(raw: str, proposer: str, author: str = "", author_login: str = "") -> dict:
    """raw = « la phrase - auteur » tapée après !citation, ou la phrase d'un message auquel on répond (author donné)."""
    if author:
        quote = (raw or "").strip().strip("«»\"“” ")
    else:
        quote, author = parse_citation(raw)
    if quote.startswith("!"):
        raise ValueError("c'est une commande, pas une citation")
    if author and is_bot_name(author_login or author):
        raise ValueError("on ne cite pas un bot")
    if len(quote) < 6:
        raise ValueError("trop courte")
    async with get_db_connection() as db:
        pending = (await (await db.execute("SELECT count(*) AS n FROM tcg_cards WHERE type = 'citation' AND status = 'proposed' AND lower(proposed_by) = lower($1)",
                                           (proposer,))).fetchone())["n"]
        if pending >= 5:
            raise ValueError("déjà 5 citations en attente")
        img = ""
        if author:
            row = await (await db.execute("SELECT c.image FROM tcg_cards c JOIN viewers v ON v.twitch_id = c.ref WHERE c.type IN ('viewer', 'moderateur') "
                                          "AND lower(v.username) = lower($1) AND c.image <> '' LIMIT 1", (author_login or author,))).fetchone()
            img = row["image"] if row else ""
    card = await create_card({"type": "citation", "title": quote[:80], "subtitle": f"— {author}" if author else "— le t'chat",
                              "flavor": f"« {quote[:300]} »", "image": img, "rarity": "rare"}, status="proposed", proposed_by=proposer)
    return await update_card(card["id"], {"info": [["Dite par", author or "le t'chat"], ["Proposée par", proposer]]})


async def create_card(data: dict, status: str = "draft", proposed_by: str = "") -> dict:
    await ensure_tables()
    t = data.get("type", "moment")
    if t not in TYPES:
        raise ValueError("Type inconnu.")
    title = str(data.get("title") or "").strip()[:120]
    if not title:
        raise ValueError("Il faut un titre.")
    rarity = in_range(t, data.get("rarity") if data.get("rarity") in RARITY_KEYS else "rare")
    atk = data.get("attack")
    seed = title + datetime.now().isoformat()
    async with get_db_connection() as db:
        cur = await db.execute(
            "INSERT INTO tcg_cards (type, ref, title, subtitle, image, flavor, rarity, rarity_locked, edited, status, proposed_by, attack, defense) "
            "VALUES ($1, NULL, $2, $3, $4, $5, $6, TRUE, TRUE, $7, $8, $9, $10) RETURNING id",
            (t, title, str(data.get("subtitle") or "")[:120], str(data.get("image") or "")[:500], str(data.get("flavor") or "")[:500],
             rarity, status, proposed_by[:60],
             int(atk) if atk not in (None, "") else power(.6, rarity, seed + "a"),
             int(data["defense"]) if data.get("defense") not in (None, "") else power(.6, rarity, seed + "d")))
        new_id = (await cur.fetchone())["id"]
    return await get_card(new_id)


async def delete_card(card_id: int):
    """Supprime la carte. Une carte générée par la synchronisation (ref) est mise sur liste noire : elle ne reviendra pas."""
    await ensure_tables()
    async with get_db_connection() as db:
        row = await (await db.execute("SELECT type, ref, title FROM tcg_cards WHERE id = $1", (card_id,))).fetchone()
        if row and row["ref"]:
            await db.execute("INSERT INTO tcg_banned (type, ref, title) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING",
                             (row["type"], row["ref"], row["title"]))
        await db.execute("DELETE FROM tcg_cards WHERE id = $1", (card_id,))


async def publish_drafts(type_: str | None = None) -> int:
    await ensure_tables()
    async with get_db_connection() as db:
        if type_:
            cur = await db.execute("UPDATE tcg_cards SET status = 'published', published_at = now() WHERE status = 'draft' AND type = $1 RETURNING id", (type_,))
        else:
            cur = await db.execute("UPDATE tcg_cards SET status = 'published', published_at = now() WHERE status = 'draft' RETURNING id")
        return len(await cur.fetchall())


async def give_copy(card_id: int, username: str, source: str = "admin") -> dict:
    """Donne le prochain exemplaire libre de la carte au viewer (pseudo connu du bot)."""
    card = await get_card(card_id)
    if not card:
        raise ValueError("Carte introuvable.")
    if card["status"] != "published":
        raise ValueError("Publie la carte avant d'en distribuer des exemplaires.")
    name = username.strip().lstrip("@").lower()
    async with get_db_connection() as db:
        cur = await db.execute("SELECT twitch_id, username FROM viewers WHERE lower(username) = $1", (name,))
        v = await cur.fetchone()
        if not v:
            raise ValueError(f"Viewer « {username} » inconnu du bot.")
        cur = await db.execute("SELECT serial FROM tcg_copies WHERE card_id = $1", (card_id,))
        used = {r["serial"] for r in await cur.fetchall()}
        free = next((n for n in range(1, card["copies"] + 1) if n not in used), None)
        if free is None:
            raise ValueError("Tous les exemplaires de cette carte sont déjà distribués.")
        await db.execute("INSERT INTO tcg_copies (card_id, serial, owner_id, owner_name, source) VALUES ($1, $2, $3, $4, $5)",
                         (card_id, free, v["twitch_id"], v["username"], source[:30]))
    return {"serial": free, "owner": v["username"], "copies": card["copies"]}


async def list_copies(card_id: int | None = None, owner_id: str | None = None) -> list:
    await ensure_tables()
    sql = "SELECT k.id AS copy_id, k.serial, k.owner_id, k.owner_name AS owner, k.source, k.obtained_at, k.revealed, k.foil, c.* FROM tcg_copies k JOIN tcg_cards c ON c.id = k.card_id"
    if card_id is not None:
        sql, vals = sql + " WHERE k.card_id = $1 ORDER BY k.serial", (card_id,)
    elif owner_id is not None:
        sql, vals = sql + " WHERE k.owner_id = $1 ORDER BY k.obtained_at DESC", (owner_id,)
    else:
        sql, vals = sql + " ORDER BY k.obtained_at DESC LIMIT 200", ()
    async with get_db_connection() as db:
        cur = await db.execute(sql, vals)
        return [row_to_card(r) for r in await cur.fetchall()]


async def remove_copy(copy_id: int):
    async with get_db_connection() as db:
        await db.execute("DELETE FROM tcg_copies WHERE id = $1", (copy_id,))


async def set_copy_foil(copy_id: int, foil: bool):
    async with get_db_connection() as db:
        await db.execute("UPDATE tcg_copies SET foil = $1 WHERE id = $2", (foil, copy_id))


async def overview() -> dict:
    await ensure_tables()
    async with get_db_connection() as db:
        cur = await db.execute("SELECT type, status, rarity, count(*) AS n FROM tcg_cards GROUP BY 1, 2, 3")
        rows = [dict(r) for r in await cur.fetchall()]
        copies = (await (await db.execute("SELECT count(*) AS n FROM tcg_copies")).fetchone())["n"]
    return {"rows": rows, "copies": copies, "sync": sync_state, "rarities": RARITIES}


async def tcg_sync_routine():
    """Resynchronise les brouillons (nouveaux clips, viewers inscrits…) toutes les 6 h. Les cartes publiées restent figées."""
    await asyncio.sleep(120)
    while True:
        try:
            await sync_all()
        except Exception as e:
            logger.error(f"❌ [TCG] Synchronisation auto : {e}")
        await asyncio.sleep(6 * 3600)


# ─────────────────────────── quotas de rareté ───────────────────────────
# Part minimale (en % des cartes publiées) de chaque rareté haute. Si une rareté passe sous son quota (nouvelles cartes publiées…),
# on fait monter d'UN cran les meilleures cartes du cran du dessous : Légendaire → Mythique, Épique → Légendaire, Rare → Épique.
# Une carte ne descend jamais. Les cartes à rareté fixée à la main ne bougent pas, et une carte ne monte que si les numéros
# déjà distribués tiennent dans le tirage de sa nouvelle rareté. La version Full Art suit sa carte normale (un cran au-dessus).
QUOTA_DEFAULT = {"mythique": 5.0, "legendaire": 10.0, "epique": 13.0}
QUOTA_STEPS = ("mythique", "legendaire", "epique")
# rareté maximale par type : Légendaire et au-dessus, c'est réservé aux Modérateurs parmi les cartes de personnes
RARITY_CAP = {"viewer": "epique"}


# raretés permises par type, y compris à la main dans l'admin : la série Félix va d'Épique à Mythique, la série Masthou d'Épique à 1 of 1
RARITY_RANGE = {"felix": ("epique", "mythique"), "masthou": ("epique", "unique")}


def in_range(type_: str, rarity: str) -> str:
    lo, hi = RARITY_RANGE.get(type_, ("base", "unique"))
    i = min(max(RARITY_KEYS.index(rarity), RARITY_KEYS.index(lo)), RARITY_KEYS.index(hi))
    return RARITY_KEYS[i]


def capped(type_: str, rarity: str) -> str:
    rarity = in_range(type_, rarity)
    cap = RARITY_CAP.get(type_)
    return cap if cap and RARITY_KEYS.index(rarity) > RARITY_KEYS.index(cap) else rarity


def _type_rank(cards: list) -> dict:
    """{id: 0..1} : la place de la carte parmi celles de son type (1 = la meilleure), pour comparer des types différents."""
    by = {}
    for c in cards:
        by.setdefault(c["type"], []).append(c)
    out = {}
    for cs in by.values():
        cs = sorted(cs, key=lambda c: (c.get("score") or 0, c.get("pw") or 0))
        for i, c in enumerate(cs):
            out[c["id"]] = (i + 1) / len(cs)
    return out


def plan_rebalance(cards: list, quota: dict | None = None) -> dict:
    """cards : cartes publiées {id, type, ref, variant, rarity, locked, score, pw, max_serial}. Renvoie {id: nouvelle rareté}."""
    quota = {**QUOTA_DEFAULT, **(quota or {})}
    n = len(cards)
    cur = {c["id"]: c["rarity"] for c in cards}
    rank = _type_rank([c for c in cards if not c.get("variant")])
    fa_of = {(c["type"], c["ref"][3:]): c for c in cards if c.get("variant") == "fullart" and (c.get("ref") or "").startswith("fa-")}
    by_ref = {(c["type"], c.get("ref")): c["id"] for c in cards if not c.get("variant")}
    norm = {fa["id"]: by_ref.get(k) for k, fa in fa_of.items()}   # Full Art → sa carte normale
    moves = {}

    def can(c, new):
        return not c.get("locked") and (c.get("max_serial") or 0) <= COPIES[new] and capped(c["type"], new) == new

    def count(r):
        return sum(1 for v in cur.values() if v == r)

    for target in QUOTA_STEPS:
        goal = math.ceil(n * float(quota.get(target) or 0) / 100)
        below = RARITY_KEYS[RARITY_KEYS.index(target) - 1]
        # d'abord les cartes normales (leur Full Art suit), puis, s'il en manque encore, les Full Art seules
        cands = sorted((c for c in cards if cur[c["id"]] == below and can(c, target)),
                       key=lambda c: (bool(c.get("variant")), -rank.get(c["id"], rank.get(norm.get(c["id"]), 0)), -(c.get("pw") or 0), c["id"]))
        for c in cands:
            if count(target) >= goal:
                break
            cur[c["id"]] = moves[c["id"]] = target
            fa = None if c.get("variant") else fa_of.get((c["type"], c.get("ref")))
            if fa:
                up = fullart_rarity(target)
                if RARITY_KEYS.index(up) > RARITY_KEYS.index(cur[fa["id"]]) and can(fa, up):
                    cur[fa["id"]] = moves[fa["id"]] = up
    return moves


async def rarity_shares() -> dict:
    await ensure_tables()
    async with get_db_connection() as db:
        rows = await (await db.execute("SELECT rarity, count(*) AS n FROM tcg_cards WHERE status = 'published' GROUP BY rarity")).fetchall()
    by = {r["rarity"]: r["n"] for r in rows}
    total = sum(by.values()) or 1
    return {"total": sum(by.values()), "counts": {k: by.get(k, 0) for k in RARITY_KEYS},
            "shares": {k: round(100 * by.get(k, 0) / total, 1) for k in RARITY_KEYS}}


async def rebalance_rarities(quota: dict | None = None, apply: bool = True) -> dict:
    """Fait respecter les quotas (voir plus haut). apply=False : simulation seulement."""
    await ensure_tables()
    async with get_db_connection() as db:
        rows = [dict(r) for r in await (await db.execute(
            "SELECT c.id, c.type, c.ref, c.variant, c.rarity, c.rarity_locked AS locked, c.score, c.attack + c.defense AS pw, c.title, "
            "COALESCE((SELECT max(k.serial) FROM tcg_copies k WHERE k.card_id = c.id), 0) AS max_serial "
            "FROM tcg_cards c WHERE c.status = 'published'")).fetchall()]
        moves = plan_rebalance(rows, quota)
        if apply:
            by = {r["id"]: r for r in rows}
            for cid, new in moves.items():
                d = BONUS[new] - BONUS[by[cid]["rarity"]]
                await db.execute("UPDATE tcg_cards SET rarity = $1, attack = LEAST(999, attack + $2), defense = LEAST(999, defense + $2) WHERE id = $3",
                                 (new, d, cid))
    by = {r["id"]: r for r in rows}
    steps = {}
    for cid, new in moves.items():
        k = f'{by[cid]["rarity"]}→{new}'
        steps[k] = steps.get(k, 0) + 1
    if moves and apply:
        logger.info(f"🃏 [TCG] Quotas de rareté : {steps}")
    return {"moved": len(moves), "steps": steps, "applied": apply,
            "cards": [{"id": cid, "title": by[cid]["title"], "type": by[cid]["type"], "from": by[cid]["rarity"], "to": new} for cid, new in moves.items()]}
