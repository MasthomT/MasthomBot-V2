"""Bandeau des réseaux sociaux : overlay /overlay/reseaux (OBS) + réglages /admin/reseaux (voir app/services/socials_service.py)."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from app.core.security import require_admin
from app.services import socials_service as R

public_router = APIRouter(tags=["socials_overlay"])
admin_router = APIRouter(tags=["socials_admin"], dependencies=[Depends(require_admin)])
templates = Jinja2Templates(directory="app/templates")
NO_CACHE = {"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"}


@public_router.get("/overlay/reseaux", response_class=HTMLResponse)
async def overlay_socials(request: Request):
    return templates.TemplateResponse(request=request, name="overlays/socials_overlay.html", headers=NO_CACHE)


@public_router.get("/api/reseaux")
async def api_socials():
    cfg = await R.get_config()
    return {**cfg, "networks": R.NETWORKS}


@admin_router.get("/admin/reseaux", response_class=HTMLResponse)
async def admin_socials_page(request: Request, embed: int = 0):
    return templates.TemplateResponse(request=request, name="admin/socials_manager.html", context={"embed": bool(embed)})


class SocialsPayload(BaseModel):
    config: dict


@admin_router.put("/admin/api/reseaux")
async def admin_socials_save(payload: SocialsPayload):
    await R.save_config(payload.config)
    return {**await R.get_config(), "networks": R.NETWORKS}
