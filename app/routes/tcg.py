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
                 "signature", "attack", "defense", "copies", "minted", "season", "published_at")


def _public(card: dict, extra: tuple = ()) -> dict:
    return {k: card.get(k) for k in PUBLIC_FIELDS + extra}


def _err(e: Exception):
    raise HTTPException(status_code=400, detail=str(e))


# ─────────────── public (site fel-x.icu) ───────────────
@public_router.get("/api/tcg/cards")
async def api_cards():
    cards = await T.list_cards(status="published")
    return {"cards": [_public(c) for c in cards], "rarities": T.RARITIES}


@public_router.get("/api/tcg/collection")
async def api_collection(identity: ViewerIdentity = Depends(require_viewer)):
    copies = await T.list_copies(owner_id=identity.user_id)
    return {"copies": [_public(c, ("serial", "owner", "obtained_at")) for c in copies if c.get("status") == "published"]}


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


@admin_router.put("/admin/api/tcg/cards/{card_id}")
async def admin_update(card_id: int, payload: CardPayload):
    try:
        return {"card": await T.update_card(card_id, payload.data)}
    except ValueError as e:
        _err(e)


@admin_router.post("/admin/api/tcg/cards")
async def admin_create(payload: CardPayload):
    try:
        return {"card": await T.create_card(payload.data, status=payload.data.get("status") or "draft")}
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
    return {"published": await T.publish_drafts(payload.type or None)}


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
    return {"copies": [{k: c[k] for k in ("copy_id", "serial", "owner", "owner_id", "source", "obtained_at")} for c in await T.list_copies(card_id=card_id)]}


@admin_router.delete("/admin/api/tcg/copies/{copy_id}")
async def admin_remove_copy(copy_id: int):
    await T.remove_copy(copy_id)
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
