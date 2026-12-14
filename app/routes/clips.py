import logging
import os
import re
import subprocess
import threading
import time
import uuid
import aiohttp
import asyncio
import yt_dlp
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from app.routes.overlays import trigger_overlay_event
from app.core.config import settings
from app.core.security import require_admin

logger = logging.getLogger("masthbot.clips")
router = APIRouter(prefix="/admin", tags=["clips"])
templates = Jinja2Templates(directory="app/templates")

BROADCASTER_ID = settings.TWITCH_BROADCASTER_ID
LAST_PLAYED_CLIPS = []

# Fonction magique qui extrait le vrai .mp4 (contourne toutes les sécurités Twitch)
def extract_mp4_url(clip_id: str):
    clip_url = f"https://clips.twitch.tv/{clip_id}"
    ydl_opts = {'quiet': True, 'format': 'best[ext=mp4]/best'}
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(clip_url, download=False)
            return info.get('url')
    except Exception as e:
        logger.error(f"Erreur yt-dlp pour {clip_id}: {e}")
        return None

# Twitch encode désormais les clips récents en HEVC (H.265) : le navigateur d'OBS ne sait pas les lire (cadres vides).
# Ces clips-là sont convertis en H.264 sur le serveur et servis par le bot ; les anciens clips (déjà en H.264) restent en direct.
CLIP_CACHE = os.path.join("app", "static", "clips_cache")


def _clean_cache(days: int = 7):
    limit = time.time() - days * 86400
    for f in os.listdir(CLIP_CACHE):
        fp = os.path.join(CLIP_CACHE, f)
        if f.endswith(".mp4") and (os.path.getmtime(fp) < limit or (".part." in f and os.path.getmtime(fp) < time.time() - 900)):
            try:
                os.remove(fp)
            except OSError:
                pass


_locks: dict = {}
_locks_guard = threading.Lock()


def _valid_mp4(path: str) -> bool:
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name",
                            "-of", "csv=p=0", path], capture_output=True, text=True, timeout=30)
        return r.returncode == 0 and r.stdout.strip() == "h264"
    except Exception:
        return False


def prepare_clip(clip_id: str):
    """Lien lisible par OBS : direct si le clip est en H.264, sinon converti en H.264 (gardé en cache quelques jours)."""
    url = extract_mp4_url(clip_id)
    if not url or "/hevc/" not in url:
        return url
    name = re.sub(r"[^A-Za-z0-9_-]", "", clip_id)[:120] + ".mp4"
    out = os.path.join(CLIP_CACHE, name)
    with _locks_guard:
        lock = _locks.setdefault(name, threading.Lock())
    with lock:                       # deux envois en même temps : le second attend la conversion du premier au lieu de l'écraser
        if os.path.exists(out) and not _valid_mp4(out):
            os.remove(out)
        if not os.path.exists(out):
            tmp = f"{out}.{uuid.uuid4().hex}.part.mp4"
            try:
                r = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", url, "-c:v", "libx264",
                                    "-preset", "veryfast", "-crf", "21", "-vf", "scale=-2:'min(1080,ih)'", "-c:a", "aac", "-b:a", "160k",
                                    "-movflags", "+faststart", tmp], timeout=240, capture_output=True, text=True)
                if r.returncode != 0 or not _valid_mp4(tmp):
                    raise RuntimeError((r.stderr or "").strip()[-300:] or f"code {r.returncode}")
                os.replace(tmp, out)
            except Exception as e:
                logger.error(f"Conversion H.264 impossible pour {clip_id}: {e}")
                return None
            finally:
                if os.path.exists(tmp):
                    os.remove(tmp)
    return f"/static/clips_cache/{name}?v={int(os.path.getmtime(out))}"


@router.get("/clips_manager", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
async def clips_manager_page(request: Request, start_date: str = None, end_date: str = None):
    clips = []
    if start_date and end_date:
        started_at = f"{start_date}T00:00:00Z"
        ended_at = f"{end_date}T23:59:59Z"
        
        headers = {
            "Client-Id": settings.TWITCH_CLIENT_ID,
            "Authorization": f"Bearer {settings.TWITCH_OAUTH_TOKEN}"
        }

        try:
            raw_clips = []
            cursor = ""
            async with aiohttp.ClientSession() as session:
                # Twitch limite à 100 clips par page : on suit la pagination pour ne pas
                # silencieusement perdre des clips au-delà de la première page.
                while True:
                    url = f"https://api.twitch.tv/helix/clips?broadcaster_id={BROADCASTER_ID}&started_at={started_at}&ended_at={ended_at}&first=100"
                    if cursor:
                        url += f"&after={cursor}"
                    async with session.get(url, headers=headers) as resp:
                        if resp.status != 200:
                            break
                        data = await resp.json()
                        raw_clips.extend(data.get("data", []))
                        cursor = data.get("pagination", {}).get("cursor")
                        if not cursor:
                            break
            clips = sorted(raw_clips, key=lambda c: c["created_at"])

        except Exception as e:
            logger.error(f"❌ Erreur critique : {e}")

    return templates.TemplateResponse(
        request=request, name="admin/clips_manager.html", 
        context={"request": request, "clips": clips, "start_date": start_date, "end_date": end_date}
    )

class ClipData(BaseModel):
    id: str
    thumb: str
    duration: float
    title: str       
    creator: str     
    created_at: str = ""

class QuadClipsPayload(BaseModel):
    clips: list[ClipData] # Doit accepter une liste (peu importe le nombre d'éléments)

@router.post("/clips/trigger_quad", dependencies=[Depends(require_admin)])
async def trigger_quad_clips(payload: QuadClipsPayload):
    global LAST_PLAYED_CLIPS # On signale qu'on utilise la variable globale

    if len(payload.clips) < 1 or len(payload.clips) > 4:
        return {"error": "Tu dois sélectionner entre 1 et 4 clips."}

    # 🧠 ON MÉMORISE LES CLIPS POUR LE SONDAGE (Limité à 25 caractères par Twitch !)
    LAST_PLAYED_CLIPS = []
    for i, c in enumerate(payload.clips):
        # On crée un titre du genre "1. Mon super titre" et on coupe à 25 lettres max
        choice_title = f"{i+1}. {c.title}"[:25]
        LAST_PLAYED_CLIPS.append(choice_title)

    # --- LE RESTE DE TA FONCTION NE CHANGE PAS ---
    await asyncio.to_thread(_clean_cache)
    mp4_urls = await asyncio.gather(
        *[asyncio.to_thread(prepare_clip, c.id) for c in payload.clips]
    )

    if None in mp4_urls:
        return {"error": "Twitch a bloqué l'extraction d'un clip. Réessayez."}

    meta_data = [{"title": c.title, "creator": c.creator, "created_at": c.created_at} for c in payload.clips]

    sse_data = {
        "type": "start_quad_clips",
        "urls": mp4_urls,
        "meta": meta_data,
        "ids": [c.id for c in payload.clips],
    }
    await trigger_overlay_event(sse_data)
    
    return {"status": "success"}

@router.get("/overlay/clips", response_class=HTMLResponse)
async def overlay_clips_quad(request: Request):
    return templates.TemplateResponse(
        request=request, name="clips_quad_overlay.html", context={"request": request}
    )

@router.post("/clips/start_poll", dependencies=[Depends(require_admin)])
async def start_clips_poll():
    global LAST_PLAYED_CLIPS
    
    if not LAST_PLAYED_CLIPS:
        return {"error": "Aucun clip n'a été lancé récemment !"}

    url = "https://api.twitch.tv/helix/polls"
    headers = {
        "Client-Id": settings.TWITCH_CLIENT_ID,
        "Authorization": f"Bearer {settings.TWITCH_OAUTH_TOKEN}",
        "Content-Type": "application/json"
    }
    
    # Préparation des données pour l'API Twitch
    data = {
        "broadcaster_id": BROADCASTER_ID,
        "title": "Quel est votre clip préféré ?",
        "choices": [{"title": title} for title in LAST_PLAYED_CLIPS],
        "duration": 180 # Durée en secondes (3 minutes)
    }

    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, headers=headers, json=data) as resp:
                if resp.status == 200:
                    return {"status": "success", "message": "Sondage lancé sur le t'chat !"}
                else:
                    error_msg = await resp.text()
                    logger.error(f"❌ Erreur Twitch Poll ({resp.status}): {error_msg}")
                    return {"error": f"Twitch a refusé la création du sondage."}
    except Exception as e:
        logger.error(f"❌ Erreur critique sondage: {e}")
        return {"error": "Erreur de connexion à Twitch."}
