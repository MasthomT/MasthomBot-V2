"""TCG Fel-X : page admin (catalogue, synchronisation, moments proposés, exemplaires) et API publique pour fel-x.icu."""
import asyncio
import os
import re
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from app.core.security import require_admin
from app.core.viewer_auth import ViewerIdentity, require_viewer
from app.services import tcg_service as T

templates = Jinja2Templates(directory="app/templates")
public_router = APIRouter(tags=["tcg"])
admin_router = APIRouter(tags=["tcg_admin"], dependencies=[Depends(require_admin)])
UPLOAD_DIR = os.path.join("app", "static", "tcg", "uploads")
PUBLIC_FIELDS = ("id", "type", "rarity", "title", "subtitle", "image", "avatar", "info", "flavor", "link", "link_label",
                 "signature", "attack", "defense", "copies", "minted", "season", "published_at", "media", "variant")


def _public(card: dict, extra: tuple = ()) -> dict:
    return {k: card.get(k) for k in PUBLIC_FIELDS + extra}


def _err(e: Exception):
    raise HTTPException(status_code=400, detail=str(e))


# ─────────────── public (site fel-x.icu) ───────────────
@public_router.get("/api/tcg/cards")
async def api_cards():
    """Les viewers ne voient jamais le catalogue : seulement combien de cartes existent par rareté."""
    cards = await T.list_cards(status="published")
    totals = {}
    for c in cards:
        totals[c["rarity"]] = totals.get(c["rarity"], 0) + 1
    return {"cards": [], "total": len(cards), "totals": totals, "rarities": T.RARITIES}


@public_router.get("/api/tcg/collection")
async def api_collection(identity: ViewerIdentity = Depends(require_viewer)):
    copies = await T.list_copies(owner_id=identity.user_id)
    from app.services import tcg_trades
    await tcg_trades.ensure_tables()
    async with T.get_db_connection() as db:
        locked = await tcg_trades.locked_copies(db)
    for c in copies:
        c["locked"] = c["copy_id"] in locked          # engagé dans un échange en attente
    return {"copies": [_public(c, ("copy_id", "serial", "owner", "obtained_at", "foil", "locked")) for c in copies
                       if c.get("status") == "published" and c.get("revealed") is not False]}   # cartes de raid : visibles une fois retournées


# ─────────────── admin ───────────────
@admin_router.get("/admin/tcg", response_class=HTMLResponse)
async def admin_tcg_page(request: Request):
    return templates.TemplateResponse(request=request, name="admin/tcg_manager.html")


@admin_router.get("/admin/api/tcg/overview")
async def admin_overview():
    return await T.overview()


@admin_router.get("/admin/api/tcg/cards")
async def admin_cards(status: str | None = None, type: str | None = None):
    return {"cards": await T.list_cards(status=status or None, type_=type or None)}


@admin_router.post("/admin/api/tcg/sync")
async def admin_sync():
    if not T.sync_state["running"]:
        asyncio.create_task(T.sync_all())
        await asyncio.sleep(0.2)
    return T.sync_state


class CardPayload(BaseModel):
    data: dict


class ViewerExtraPayload(BaseModel):
    username: str


@admin_router.get("/admin/api/tcg/viewers/extra")
async def admin_viewer_extra():
    return {"viewers": [{**v, "added_at": v["added_at"].isoformat()} for v in await T.get_viewer_extra()]}


@admin_router.post("/admin/api/tcg/viewers/extra")
async def admin_add_viewer_extra(p: ViewerExtraPayload):
    try:
        v = await T.add_viewer_extra(p.username)
    except ValueError as e:
        _err(e)
    res = await T.sync_viewers()
    return {"viewer": v, "sync": res}


@admin_router.delete("/admin/api/tcg/viewers/extra/{twitch_id}")
async def admin_remove_viewer_extra(twitch_id: str):
    await T.remove_viewer_extra(twitch_id)
    return {"sync": await T.sync_viewers()}


@admin_router.put("/admin/api/tcg/cards/{card_id}")
async def admin_update(card_id: int, payload: CardPayload):
    try:
        before = await T.get_card(card_id)
        card = await T.update_card(card_id, payload.data)
        # quotas seulement quand la carte vient d'être publiée (pas à chaque retouche d'une carte déjà publiée :
        # sinon baisser une rareté à la main ferait aussitôt remonter une autre carte)
        if payload.data.get("status") == "published" and before and before["status"] != "published":
            await B.enforce_quotas()
        return {"card": card}
    except ValueError as e:
        _err(e)


@admin_router.post("/admin/api/tcg/cards")
async def admin_create(payload: CardPayload):
    try:
        card = await T.create_card(payload.data, status=payload.data.get("status") or "draft")
        if payload.data.get("status") == "published":
            await B.enforce_quotas()
        return {"card": card}
    except ValueError as e:
        _err(e)


@admin_router.delete("/admin/api/tcg/cards/{card_id}")
async def admin_delete(card_id: int):
    card = await T.get_card(card_id)
    if card and card["minted"]:
        raise HTTPException(status_code=400, detail="Des viewers possèdent cette carte : retire-la (statut « Retirée ») au lieu de la supprimer.")
    await T.delete_card(card_id)
    return {"status": "ok"}


class PublishPayload(BaseModel):
    type: str | None = None


@admin_router.post("/admin/api/tcg/publish")
async def admin_publish(payload: PublishPayload):
    n = await T.publish_drafts(payload.type or None)
    q = await B.enforce_quotas() if n else None
    return {"published": n, "quotas": q}


class GivePayload(BaseModel):
    username: str


@admin_router.post("/admin/api/tcg/cards/{card_id}/give")
async def admin_give(card_id: int, payload: GivePayload):
    try:
        return await T.give_copy(card_id, payload.username)
    except ValueError as e:
        _err(e)


@admin_router.get("/admin/api/tcg/cards/{card_id}/copies")
async def admin_card_copies(card_id: int):
    return {"copies": [{k: c[k] for k in ("copy_id", "serial", "owner", "owner_id", "source", "obtained_at", "foil")} for c in await T.list_copies(card_id=card_id)]}


@admin_router.delete("/admin/api/tcg/copies/{copy_id}")
async def admin_remove_copy(copy_id: int):
    await T.remove_copy(copy_id)
    return {"status": "ok"}


class FoilPayload(BaseModel):
    foil: bool


@admin_router.put("/admin/api/tcg/copies/{copy_id}/foil")
async def admin_copy_foil(copy_id: int, body: FoilPayload):
    await T.set_copy_foil(copy_id, body.foil)
    return {"status": "ok"}


@admin_router.post("/admin/api/tcg/upload")
async def admin_upload(file: UploadFile = File(...)):
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        raise HTTPException(status_code=400, detail="Image PNG, JPG, WEBP ou GIF uniquement.")
    data = await file.read()
    if len(data) > 8 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Image trop lourde (8 Mo max).")
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    name = uuid.uuid4().hex[:12] + ext
    with open(os.path.join(UPLOAD_DIR, name), "wb") as f:
        f.write(data)
    return {"url": f"/static/tcg/uploads/{name}"}


# ─────────────── boosters (site + overlay) ───────────────
from app.services import tcg_boosters as B  # noqa: E402


@public_router.get("/api/tcg/lineage/{copy_id}")
async def tcg_lineage(copy_id: int):
    """Dos des 1 of 1 : la lignée des propriétaires d'un exemplaire (premier propriétaire puis chaque échange accepté)."""
    from app.core.database import get_db_connection
    async with get_db_connection() as db:
        k = await (await db.execute("SELECT k.id, k.owner_name, k.obtained_at, c.rarity, c.published_at FROM tcg_copies k JOIN tcg_cards c ON c.id = k.card_id "
                                    "WHERE k.id = $1", (copy_id,))).fetchone()
        if not k or k["rarity"] != "unique":
            raise HTTPException(status_code=404, detail="Exemplaire introuvable.")
        trades = await (await db.execute("SELECT from_name, to_name, $1 = ANY(give) AS gave, resolved_at FROM tcg_trades "
                                         "WHERE status IN ('accepted', 'gift') AND ($1 = ANY(give) OR $1 = ANY(want)) ORDER BY resolved_at", (copy_id,))).fetchall()
        born = await (await db.execute("SELECT opened_at FROM tcg_boosters WHERE opened_at IS NOT NULL AND cards::jsonb @> to_jsonb($1::int) "
                                       "ORDER BY opened_at LIMIT 1", (copy_id,))).fetchone()
    owners = []
    if trades:
        t = trades[0]
        owners.append({"name": t["from_name"] if t["gave"] else t["to_name"], "since": born["opened_at"].isoformat() if born and born["opened_at"] else None})
        for t in trades:
            owners.append({"name": t["to_name"] if t["gave"] else t["from_name"], "since": t["resolved_at"].isoformat() if t["resolved_at"] else None})
    if not owners or owners[-1]["name"] != k["owner_name"]:
        owners.append({"name": k["owner_name"], "since": k["obtained_at"].isoformat() if k["obtained_at"] else None})
    return {"owners": owners, "created": k["published_at"].isoformat() if k["published_at"] else None}


@public_router.get("/api/tcg/me")
async def api_me(identity: ViewerIdentity = Depends(require_viewer)):
    full = await B.get_config()
    rc = full["recycle"]
    return {"boosters": await B.list_boosters(identity.user_id), "hidden": await B.hidden_cards(identity.user_id),
            "kinds": {k: v["name"] for k, v in B.KINDS.items()}, "live": await B._is_live(), "show_rarities": list(B.SHOW_RARITIES),
            "fusion": full["fusion"], "foil_hour": B.foil_hour_state(), "showcase": await B.showcase_ids(identity.user_id),
            "showcase_max": B.SHOWCASE_MAX, "daily": await B.daily_state(identity.user_id), "buy": B.buy_info(full),
            "recycle": {"enabled": rc["enabled"], "values": rc["shards"], "shards": await B.get_shards(identity.user_id), "foil_mult": full["foil"]["mult"],
                        "shop": [{"cost": a, "kind": b, "name": B.KINDS[b]["name"]} for a, b in rc["shop"]]}}


# ─────────────── échanges entre viewers ───────────────
from app.services import tcg_trades as X  # noqa: E402


class TradePayload(BaseModel):
    to: str
    give: list[int]


class TradeAnswer(BaseModel):
    cards: list[int]


def _trade_out(t: dict) -> dict:
    return {**t, "give": [_public(c, ("copy_id", "serial", "owner", "obtained_at", "foil")) for c in t["give"]],
            "want": [_public(c, ("copy_id", "serial", "owner", "obtained_at", "foil")) for c in t["want"]]}


@public_router.get("/api/tcg/trades")
async def api_trades(identity: ViewerIdentity = Depends(require_viewer)):
    res = await X.list_for(identity.user_id)
    return {k: [_trade_out(t) for t in v] for k, v in res.items()}


@public_router.post("/api/tcg/trades")
async def api_trade_new(p: TradePayload, identity: ViewerIdentity = Depends(require_viewer)):
    try:
        return await X.propose(identity.user_id, p.to, p.give)
    except ValueError as e:
        _err(e)


@public_router.post("/api/tcg/gift")
async def api_gift(p: TradePayload, identity: ViewerIdentity = Depends(require_viewer)):
    """Offrir des exemplaires (avec leur numéro) à un autre viewer : la propriété change tout de suite."""
    try:
        return await X.gift(identity.user_id, p.to, p.give)
    except ValueError as e:
        _err(e)


@public_router.post("/api/tcg/trades/{trade_id}/respond")
async def api_trade_respond(trade_id: int, p: TradeAnswer, identity: ViewerIdentity = Depends(require_viewer)):
    try:
        return await X.respond(trade_id, identity.user_id, p.cards)
    except ValueError as e:
        _err(e)


@public_router.post("/api/tcg/trades/{trade_id}/{action}")
async def api_trade_action(trade_id: int, action: str, identity: ViewerIdentity = Depends(require_viewer)):
    fn = {"accept": X.accept, "refuse": X.refuse, "cancel": X.cancel}.get(action)
    if not fn:
        raise HTTPException(status_code=404)
    try:
        return await fn(trade_id, identity.user_id)
    except ValueError as e:
        _err(e)


@admin_router.get("/admin/api/tcg/trades")
async def admin_trades():
    return {"trades": await X.all_trades()}


@admin_router.post("/admin/api/tcg/trades/{trade_id}/cancel")
async def admin_trade_cancel(trade_id: int):
    await X.admin_cancel(trade_id)
    return {"status": "ok"}


@public_router.get("/api/tcg/leaderboard")
async def api_leaderboard():
    """Tous les collectionneurs, du meilleur score au moins bon (public)."""
    board = await B.leaderboard()
    shown = await B.owners_with_showcase([x["owner_id"] for x in board])
    return {"top": [{**{k: x[k] for k in ("rank", "name", "cards", "mythics", "series", "foils", "score", "boosters", "gods", "uniques")},
                     **({"vid": x["owner_id"]} if x["owner_id"] in shown else {})} for x in board], "players": len(board),
            "points": {"rarity": B.SCORE_RARITY, "foil": B.SCORE_FOIL, "series": B.SCORE_SERIES}}


@public_router.get("/api/tcg/rank")
async def api_rank(identity: ViewerIdentity = Depends(require_viewer)):
    board = await B.leaderboard()
    me = next((x for x in board if x["owner_id"] == str(identity.user_id)), None)
    return {"me": me and {k: me[k] for k in ("rank", "name", "cards", "mythics", "series", "foils", "score", "boosters", "gods", "uniques")}, "players": len(board)}


@public_router.post("/api/tcg/fuse/{card_id}")
async def api_fuse(card_id: int, identity: ViewerIdentity = Depends(require_viewer)):
    try:
        res = await B.fuse(identity.user_id, card_id)
    except ValueError as e:
        _err(e)
    return {"used": res["used"], "card": _public(res["card"], ("copy_id", "serial", "owner", "obtained_at", "foil"))}


@public_router.get("/api/tcg/binder")
async def api_binder(identity: ViewerIdentity = Depends(require_viewer)):
    """Classeur : pour chaque série, le nombre de cartes publiées et celles que le viewer possède (les autres restent secrètes)."""
    return {"series": await B.binder(identity.user_id)}


@public_router.post("/api/tcg/recycle/{copy_id}")
async def api_recycle(copy_id: int, identity: ViewerIdentity = Depends(require_viewer)):
    """Recycler un exemplaire en double contre des éclats."""
    try:
        return await B.recycle(identity.user_id, [copy_id])
    except ValueError as e:
        _err(e)


@public_router.post("/api/tcg/recycle-all")
async def api_recycle_all(identity: ViewerIdentity = Depends(require_viewer)):
    try:
        return await B.recycle_all(identity.user_id)
    except ValueError as e:
        _err(e)


# ─────────────── calendrier de l'Avent (fel-x.icu/avent) ───────────────
@public_router.get("/api/tcg/advent")
async def api_advent(identity: ViewerIdentity = Depends(require_viewer)):
    from app.services import tcg_advent as A
    return await A.state(identity.user_id)


class AdventClaim(BaseModel):
    day: int


@public_router.post("/api/tcg/advent/claim")
async def api_advent_claim(body: AdventClaim, identity: ViewerIdentity = Depends(require_viewer)):
    from app.services import tcg_advent as A
    try:
        res = await A.claim(identity.user_id, identity.login, body.day)
    except ValueError as e:
        _err(e)
    if res.get("card"):
        res["card"] = _public(res["card"], ("serial", "owner", "copy_id", "foil"))
    return res


_diag_last: dict = {}


@public_router.post("/api/tcg/advent/diag")
async def api_advent_diag(request: Request):
    """Rapport envoyé par la page fel-x.icu/avent quand elle reste vide ou plante chez un viewer (lu dans les logs du bot)."""
    import json, logging, time
    ip = (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "?")).split(",")[0].strip()
    now = time.time()
    if now - _diag_last.get(ip, 0) < 20:          # pas plus d'un rapport toutes les 20 s par visiteur
        return {"ok": True}
    _diag_last[ip] = now
    if len(_diag_last) > 2000:
        _diag_last.clear()
    try:
        raw = (await request.body())[:3000].decode("utf-8", "replace")
        data = json.loads(raw) if raw else {}
    except Exception:
        data = {"brut": raw[:300] if "raw" in locals() else ""}
    ident = None
    try:
        from app.core.viewer_auth import get_viewer
        ident = await get_viewer(request)
    except Exception:
        pass
    who = (ident.login or ident.user_id) if ident else "non connecté"
    ua = (request.headers.get("user-agent") or "")[:160]
    logging.getLogger("masthbot.tcg").warning(f"🩺 [AVENT DIAG] {who} : {json.dumps(data, ensure_ascii=False)[:1500]} | {ua}")
    return {"ok": True}


@admin_router.get("/admin/tcg/avent", response_class=HTMLResponse)
async def admin_advent_page(request: Request):
    return templates.TemplateResponse(request=request, name="admin/tcg_advent.html")


@admin_router.get("/admin/api/tcg/advent")
async def admin_advent():
    from app.services import tcg_advent as A
    return {"config": await A.get_config(), "stats": await A.admin_stats(), "kinds": {k: v["name"] for k, v in B.KINDS.items() if k != "god"}}


@admin_router.post("/admin/api/tcg/advent")
async def admin_advent_save(request: Request):
    from app.services import tcg_advent as A
    await A.save_config(await request.json())
    return await admin_advent()


@public_router.get("/api/tcg/pending")
async def api_pending(identity: ViewerIdentity = Depends(require_viewer)):
    """Pastille du menu de fel-x.icu : nombre de boosters pas encore ouverts (et si le booster gratuit du jour attend)."""
    from app.core.database import get_db_connection
    async with get_db_connection() as db:
        row = await (await db.execute("SELECT count(*) AS n FROM tcg_boosters WHERE owner_id = $1 AND opened_at IS NULL", (str(identity.user_id),))).fetchone()
    try:
        from app.services import tcg_advent as A
        adv = sum(1 for d in (await A.state(identity.user_id))["days"] if d["claimable"])
    except Exception:
        adv = 0
    return {"boosters": int(row["n"]), "daily": (await B.daily_state(identity.user_id))["available"], "advent": adv}


@public_router.post("/api/tcg/daily")
async def api_daily(identity: ViewerIdentity = Depends(require_viewer)):
    """Booster gratuit du jour : un par jour et par viewer, remis à zéro à minuit (heure de Paris)."""
    try:
        return await B.claim_daily(identity.user_id, identity.login)
    except ValueError as e:
        _err(e)


# ─────────────── défis de la semaine ───────────────
@public_router.get("/api/tcg/sapin")
async def api_sapin(identity: ViewerIdentity = Depends(require_viewer)):
    from app.services import tcg_sapin as SP
    return await SP.state(identity.user_id)


@public_router.post("/api/tcg/sapin/claim")
async def api_sapin_claim(identity: ViewerIdentity = Depends(require_viewer)):
    from app.services import tcg_sapin as SP
    try:
        return await SP.claim(identity.user_id, identity.login)
    except ValueError as e:
        _err(e)


@public_router.post("/api/tcg/sapin/share")
async def api_sapin_share(identity: ViewerIdentity = Depends(require_viewer)):
    from app.services import tcg_sapin as SP
    try:
        return await SP.share(identity.user_id, identity.login)
    except ValueError as e:
        _err(e)


@admin_router.get("/admin/api/tcg/sapin")
async def admin_sapin():
    from app.services import tcg_sapin as SP
    return await SP.admin_stats()


@public_router.get("/api/tcg/challenges")
async def api_challenges(period: str = "week", identity: ViewerIdentity = Depends(require_viewer)):
    from app.services import tcg_challenges as C
    try:
        return await C.state(identity.user_id, period)
    except ValueError as e:
        _err(e)


@public_router.post("/api/tcg/challenges/{cid}/claim")
async def api_challenge_claim(cid: str, period: str = "week", identity: ViewerIdentity = Depends(require_viewer)):
    from app.services import tcg_challenges as C
    try:
        return await C.claim(identity.user_id, identity.login, cid, period)
    except ValueError as e:
        _err(e)


@admin_router.get("/admin/api/tcg/challenges")
async def admin_challenges(period: str = "week"):
    from app.services import tcg_challenges as C
    try:
        return await C.admin_state(period)
    except ValueError as e:
        _err(e)


class ChallengesPayload(BaseModel):
    config: dict


@admin_router.put("/admin/api/tcg/challenges")
async def admin_challenges_save(payload: ChallengesPayload, period: str = "week"):
    from app.services import tcg_challenges as C
    try:
        await C.save_config(payload.config, period)
    except (ValueError, TypeError) as e:
        _err(e)
    return await C.admin_state(period)


class ChallengesWeek(BaseModel):
    ids: list[str] | None = None        # None = nouveau tirage au sort


@admin_router.post("/admin/api/tcg/challenges/week")
async def admin_challenges_week(payload: ChallengesWeek, period: str = "week"):
    """Change les défis en cours (du jour ou de la semaine) : tirage au sort, ou ceux choisis par le streamer."""
    from app.services import tcg_challenges as C
    try:
        cfg = await C.get_config(period)
    except ValueError as e:
        _err(e)
    start, _ = C.bounds(period)
    await C.week_ids(cfg, start, redraw=payload.ids is None, force=payload.ids, period=period)
    return await C.admin_state(period)


@public_router.post("/api/tcg/shards/buy/{kind}")
async def api_shards_buy(kind: str, identity: ViewerIdentity = Depends(require_viewer)):
    try:
        return await B.buy_with_shards(identity.user_id, kind)
    except ValueError as e:
        _err(e)


@public_router.post("/api/tcg/boosters/{booster_id}/open")
async def api_open(booster_id: int, identity: ViewerIdentity = Depends(require_viewer)):
    try:
        res = await B.open_booster(identity.user_id, booster_id)
    except ValueError as e:
        _err(e)
    return {**res, "cards": [_public(c, ("copy_id", "serial", "owner", "obtained_at", "foil")) for c in res["cards"]]}


@public_router.post("/api/tcg/hidden/{copy_id}/reveal")
async def api_reveal(copy_id: int, identity: ViewerIdentity = Depends(require_viewer)):
    try:
        return {"card": _public(await B.reveal(identity.user_id, copy_id), ("copy_id", "serial", "owner", "obtained_at", "foil"))}
    except ValueError as e:
        _err(e)


@public_router.post("/api/tcg/show/{copy_id}")
async def api_show(copy_id: int, identity: ViewerIdentity = Depends(require_viewer)):
    """Montrer une de ses cartes (Rare ou plus) sur le stream."""
    try:
        return await B.show_on_stream(identity.user_id, copy_id)
    except ValueError as e:
        _err(e)


@public_router.get("/api/tcg/overlay")
async def api_overlay():
    state = B.overlay_state()
    try:
        state["daily"] = await B.daily_alert()
    except Exception:            # l'alerte du booster du jour ne doit jamais bloquer le reste de l'overlay
        state["daily"] = None
    return state


@public_router.get("/overlay/tcg", response_class=HTMLResponse)
async def overlay_page(request: Request):
    return templates.TemplateResponse(request=request, name="overlays/tcg_overlay.html",
                                      headers={"Cache-Control": "no-store, no-cache, must-revalidate"})


@admin_router.get("/admin/api/tcg/config")
async def admin_config():
    return {"config": await B.get_config(), "kinds": {k: v["name"] for k, v in B.KINDS.items()}, "history": await B.history(60)}


@admin_router.get("/admin/api/tcg/shards")
async def admin_shards():
    return {"viewers": await B.shard_balances()}


class ShardsPayload(BaseModel):
    shards: int


@admin_router.put("/admin/api/tcg/shards/{owner_id}")
async def admin_set_shards(owner_id: str, p: ShardsPayload):
    await B.set_shards(owner_id, p.shards)
    return {"viewers": await B.shard_balances()}


class ConfigPayload(BaseModel):
    config: dict


@admin_router.put("/admin/api/tcg/config")
async def admin_config_save(payload: ConfigPayload):
    try:
        cfg = B.clean_config(payload.config, await B.get_config())
    except (ValueError, TypeError) as e:
        _err(e)
    await B.save_config(cfg)
    active = [cfg["reward"]] + list(cfg.get("rewards") or [])
    twitch = await B.push_reward() if any(x.get("enabled") or x.get("reward_id") for x in active) else None
    return {"config": await B.get_config(), "twitch": twitch}


class BoosterGift(BaseModel):
    username: str
    kind: str
    count: int = 1


@admin_router.post("/admin/api/tcg/give-booster")
async def admin_give_booster(payload: BoosterGift):
    from app.core.database import get_db_connection
    async with get_db_connection() as db:
        v = await (await db.execute("SELECT twitch_id, username FROM viewers WHERE lower(username) = $1",
                                    (payload.username.strip().lstrip("@").lower(),))).fetchone()
    if not v:
        raise HTTPException(status_code=400, detail=f"Viewer « {payload.username} » inconnu du bot.")
    n = await B.grant_booster(v["twitch_id"], v["username"], payload.kind, "cadeau du streamer", max(1, min(50, payload.count)))
    if not n:
        raise HTTPException(status_code=400, detail="Booster inconnu.")
    return {"given": n, "owner": v["username"]}


class GiveawayPayload(BaseModel):
    kind: str
    winners: int = 1
    duration_sec: int = 120
    command: str = "participer"


@admin_router.get("/admin/api/tcg/giveaway")
async def admin_giveaway_state():
    return {"giveaway": B.giveaway_state()}


@admin_router.post("/admin/api/tcg/giveaway")
async def admin_giveaway_start(p: GiveawayPayload):
    try:
        return {"giveaway": await B.start_giveaway(p.kind, p.winners, p.duration_sec, p.command)}
    except ValueError as e:
        _err(e)


@admin_router.post("/admin/api/tcg/giveaway/draw")
async def admin_giveaway_draw():
    try:
        return {"giveaway": await B.draw_giveaway()}
    except ValueError as e:
        _err(e)


@admin_router.post("/admin/api/tcg/giveaway/cancel")
async def admin_giveaway_cancel():
    try:
        return B.cancel_giveaway()
    except ValueError as e:
        _err(e)


@admin_router.get("/admin/api/tcg/present")
async def admin_present():
    """Ceux qui recevraient le cadeau à tous : ils ont parlé pendant ce live (même partis depuis)."""
    people = await B.present_viewers()
    return {"live": await B._is_live(), "count": len(people), "names": [n for _, n in people]}


class EveryonePayload(BaseModel):
    kind: str


@admin_router.post("/admin/api/tcg/give-everyone")
async def admin_give_everyone(p: EveryonePayload):
    try:
        return await B.give_everyone(p.kind)
    except ValueError as e:
        _err(e)


@admin_router.post("/admin/api/tcg/test-overlay")
async def admin_test_overlay():
    """Démo à l'écran (drop, ouverture, carte montrée) sans rien donner à personne."""
    try:
        return await B.test_overlay()
    except ValueError as e:
        _err(e)


@admin_router.post("/admin/api/tcg/test-daily")
async def admin_test_daily():
    """Démo de l'alerte « booster gratuit du jour » sur l'overlay."""
    return B.test_daily_alert()


@admin_router.post("/admin/api/tcg/test-show")
async def admin_test_show():
    """Démo d'une carte montrée à l'écran, sans rien donner à personne."""
    try:
        return await B.test_show()
    except ValueError as e:
        _err(e)


@admin_router.post("/admin/api/tcg/test-opening/{rarity}")
async def admin_test_opening(rarity: str):
    """Démo d'ouverture dont la meilleure carte a cette rareté (animations de lumière), sans rien donner à personne."""
    try:
        return await B.test_opening(rarity)
    except ValueError as e:
        _err(e)


class GodGift(BaseModel):
    username: str
    unique: str = ""      # "" = hasard habituel, "random" = une 1 of 1 garantie au hasard, ou l'id de la carte


@admin_router.get("/admin/api/tcg/god-pack/pending")
async def admin_god_pending():
    return {"pending": await B.pending_god_packs(), "uniques": await B.free_uniques()}


@admin_router.post("/admin/api/tcg/god-pack/give")
async def admin_god_give(payload: GodGift):
    """Un booster pas encore ouvert du viewer devient un God Pack caché (sinon son prochain booster)."""
    from app.core.database import get_db_connection
    async with get_db_connection() as db:
        v = await (await db.execute("SELECT twitch_id, username FROM viewers WHERE lower(username) = $1",
                                    (payload.username.strip().lstrip("@").lower(),))).fetchone()
    if not v:
        raise HTTPException(status_code=400, detail=f"Viewer « {payload.username} » inconnu du bot.")
    try:
        return await B.give_god_pack(v["twitch_id"], v["username"], payload.unique)
    except ValueError as e:
        _err(e)


@admin_router.delete("/admin/api/tcg/god-pack/{owner_id}")
async def admin_god_cancel(owner_id: str):
    return {"cancelled": await B.cancel_god_pack(owner_id)}


@admin_router.post("/admin/api/tcg/test-god-pack")
async def admin_test_god_pack():
    """Animation « GOD PACK ! » à l'écran, sans rien donner à personne."""
    B.god_reveal("Test", "xl")
    return {"status": "ok"}


@admin_router.post("/admin/api/tcg/drop")
async def admin_drop_now():
    d = await B.start_drop()
    if not d:
        raise HTTPException(status_code=400, detail="Aucune carte publiée avec des exemplaires libres.")
    return {"card": d["card"]["title"], "rarity": d["card"]["rarity"]}


# ─────────────── « Enregistrer l'image » : une carte ou un booster sur un joli fond ───────────────
from fastapi.responses import Response  # noqa: E402
from app.services import tcg_share  # noqa: E402
import logging  # noqa: E402

logger = logging.getLogger(__name__)

_share_last: dict = {}


def _share_slow_down(user_id: str):
    import time as _t
    if _t.time() - _share_last.get(user_id, 0) < 3:
        raise HTTPException(429, "Une image toutes les 3 secondes, patiente un instant.")
    _share_last[user_id] = _t.time()


def _png(png: bytes, name: str) -> Response:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:50] or "carte"
    return Response(png, media_type="image/png",
                    headers={"Content-Disposition": f'attachment; filename="fel-x-{slug}.png"', "Cache-Control": "no-store",
                             "Access-Control-Expose-Headers": "Content-Disposition"})


@public_router.get("/api/tcg/share/copy/{copy_id}")
async def api_share_copy(copy_id: int, identity: ViewerIdentity = Depends(require_viewer)):
    cards = await B.copies_by_id([copy_id])
    c = cards[0] if cards else None
    if not c or c.get("owner_id") != identity.user_id or c.get("revealed") is False or c.get("status") != "published":
        raise HTTPException(404, "Cette carte n'est pas dans ta collection.")
    _share_slow_down(identity.user_id)
    data = _public(c, ("serial", "owner", "obtained_at", "foil"))
    data["copies"] = data.get("copies") or T.COPIES.get(c.get("rarity"), 0)
    try:
        png = await tcg_share.card_image(data)
    except Exception:
        logger.exception("TCG : image à partager impossible")
        raise HTTPException(503, "Image impossible pour le moment, réessaie dans un instant.")
    return _png(png, c.get("title") or "carte")


@public_router.get("/api/tcg/share/pull")
async def api_share_pull(copies: str, kind: str = "booster", identity: ViewerIdentity = Depends(require_viewer)):
    """Le tirage d'un booster qu'on vient d'ouvrir : ses cartes (5 au plus), toutes dans la collection du viewer."""
    try:
        ids = list(dict.fromkeys(int(x) for x in copies.split(",") if x.strip()))[:5]
    except ValueError:
        raise HTTPException(400, "Liste de cartes invalide.")
    cards = await B.copies_by_id(ids) if ids else []
    if not cards or len(cards) != len(ids) or any(c.get("owner_id") != identity.user_id or c.get("revealed") is False for c in cards):
        raise HTTPException(404, "Ces cartes ne sont pas toutes dans ta collection.")
    _share_slow_down(identity.user_id)
    data = []
    for c in cards:
        d = _public(c, ("serial", "owner", "obtained_at", "foil"))
        d["copies"] = d.get("copies") or T.COPIES.get(c.get("rarity"), 0)
        data.append(d)
    name = B.KINDS[kind]["name"] if kind in B.KINDS else "Booster Fel-X"
    try:
        png = await tcg_share.pull_image(data, name, data[0].get("owner") or "")
    except Exception:
        logger.exception("TCG : image à partager impossible")
        raise HTTPException(503, "Image impossible pour le moment, réessaie dans un instant.")
    return _png(png, "tirage " + name)


# ─────────────── vitrine : 3 cartes choisies par le viewer, visibles par tous ───────────────
class ShowcasePayload(BaseModel):
    copies: list[int]


@public_router.post("/api/tcg/showcase")
async def api_set_showcase(body: ShowcasePayload, identity: ViewerIdentity = Depends(require_viewer)):
    try:
        return {"showcase": await B.set_showcase(identity.user_id, body.copies)}
    except ValueError as e:
        _err(e)


@public_router.get("/api/tcg/showcase/{owner_id}")
async def api_showcase(owner_id: str):
    """La vitrine d'un viewer (public) : seulement les cartes qu'il a choisi de montrer."""
    cards = await B.showcase(owner_id)
    return {"name": cards[0].get("owner_name") or cards[0].get("owner") if cards else "",
            "cards": [_public(c, ("serial", "owner", "obtained_at", "foil")) for c in cards]}


# ─────────────── heure brillante (admin) ───────────────
@admin_router.get("/admin/api/tcg/foil-hour")
async def admin_foil_hour():
    return B.foil_hour_state()


class FoilHourPayload(BaseModel):
    minutes: int | None = None
    mult: int | None = None


@admin_router.post("/admin/api/tcg/foil-hour/start")
async def admin_foil_hour_start(body: FoilHourPayload | None = None):
    return await B.start_foil_hour(body.minutes if body else None, body.mult if body else None)


@admin_router.post("/admin/api/tcg/foil-hour/stop")
async def admin_foil_hour_stop():
    return await B.stop_foil_hour()


# ─────────────── quotas de rareté (admin) ───────────────
@admin_router.get("/admin/api/tcg/quotas")
async def admin_quotas():
    """Parts actuelles + ce que ferait un rééquilibrage avec les quotas enregistrés."""
    q = (await B.get_config())["quotas"]
    plan = await T.rebalance_rarities({k: q.get(k) for k in T.QUOTA_STEPS}, apply=False)
    return {**await T.rarity_shares(), "quotas": q, "plan": {"moved": plan["moved"], "steps": plan["steps"]}}


@admin_router.post("/admin/api/tcg/quotas/apply")
async def admin_quotas_apply():
    q = (await B.get_config())["quotas"]
    r = await T.rebalance_rarities({k: q.get(k) for k in T.QUOTA_STEPS})
    return {**await T.rarity_shares(), "result": {"moved": r["moved"], "steps": r["steps"]}}


# ─────────────── cartes supprimées : ne reviennent plus ───────────────
@admin_router.get("/admin/api/tcg/banned")
async def admin_banned():
    return {"banned": await T.list_banned()}


class BanPayload(BaseModel):
    type: str
    ref: str


@admin_router.post("/admin/api/tcg/banned/remove")
async def admin_unban(body: BanPayload):
    await T.unban_card(body.type, body.ref)
    return {"banned": await T.list_banned()}


# ─────────────── classement complet (admin) : chaque collectionneur et toutes ses cartes ───────────────
@admin_router.get("/admin/api/tcg/collectors")
async def admin_collectors():
    board = await B.leaderboard()
    async with T.get_db_connection() as db:
        packs = {r["owner_id"]: r["n"] for r in await (await db.execute(
            "SELECT owner_id, count(*) AS n FROM tcg_boosters WHERE opened_at IS NULL GROUP BY owner_id")).fetchall()}
        hidden = {r["owner_id"]: r["n"] for r in await (await db.execute(
            "SELECT owner_id, count(*) AS n FROM tcg_copies WHERE revealed IS FALSE GROUP BY owner_id")).fetchall()}
        names = {r["owner_id"]: r["name"] for r in await (await db.execute(
            "SELECT owner_id, max(owner_name) AS name FROM tcg_copies GROUP BY owner_id")).fetchall()}
    out = [{**x, "packs": packs.get(x["owner_id"], 0), "hidden": hidden.get(x["owner_id"], 0)} for x in board]
    known = {x["owner_id"] for x in board}
    # ceux qui n'ont encore que des cartes pas retournées : en bas du classement
    out += sorted(({"owner_id": k, "name": n, "rank": "–", "cards": 0, "mythics": 0, "series": 0, "foils": 0, "score": 0, "boosters": 0, "gods": 0, "uniques": 0,
                    "packs": packs.get(k, 0), "hidden": hidden.get(k, 0)} for k, n in names.items() if k not in known),
                  key=lambda x: (x["name"] or "").lower())
    return {"collectors": out}


@admin_router.get("/admin/api/tcg/collectors/{owner_id}")
async def admin_collector(owner_id: str):
    copies = await T.list_copies(owner_id=owner_id)
    async with T.get_db_connection() as db:
        packs = [dict(r) for r in await (await db.execute(
            "SELECT id, kind, source, created_at FROM tcg_boosters WHERE owner_id = $1 AND opened_at IS NULL ORDER BY created_at", (owner_id,))).fetchall()]
    return {"copies": copies, "packs": packs, "showcase": await B.showcase_ids(owner_id)}
