import json
import re
import os
import shutil
import base64
from datetime import datetime
from fastapi import APIRouter, Depends, Request, Form, UploadFile, File
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, FileResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from app.core.database import get_db_connection
from app.core.security import require_admin

router = APIRouter(tags=["admin_commands"], dependencies=[Depends(require_admin)])
templates = Jinja2Templates(directory="app/templates")

IMAGES_DIR = "static/commands/images"
SOUNDS_DIR = "static/commands/sounds"
ALLOWED_IMAGES = {".gif", ".png", ".jpg", ".jpeg", ".webp", ".mp4", ".webm"}
ALLOWED_SOUNDS  = {".mp3", ".wav", ".ogg"}

VARIABLES_HELP = [
    ("{username}",  "Pseudo Twitch du viewer"),
    ("{level}",     "Niveau du viewer"),
    ("{points}",    "Points EXP du viewer"),
    ("{date}",      "Date du jour"),
    ("{time}",      "Heure actuelle"),
]

# ─── Helpers ──────────────────────────────────────────────────────────────────

def _list_files(folder: str, allowed: set) -> list[str]:
    if not os.path.exists(folder):
        return []
    return sorted(f for f in os.listdir(folder) if os.path.splitext(f)[1].lower() in allowed)

def _resolve_variables(text: str, username="AdminTest", level=99, points=13370) -> str:
    now = datetime.now()
    return (text
        .replace("{username}", username)
        .replace("{level}",   str(level))
        .replace("{points}",  str(points))
        .replace("{date}",    now.strftime("%d/%m/%Y"))
        .replace("{time}",    now.strftime("%H:%M"))
    )

def _safe_name(name: str) -> str:
    return name.lower().replace("!", "").strip()


# ─── Page admin ───────────────────────────────────────────────────────────────

@router.get("/admin/commands", response_class=HTMLResponse)
async def admin_commands_page(request: Request):
    async with get_db_connection() as conn:
        c = await conn.execute("SELECT * FROM custom_commands ORDER BY name ASC")
        rows = await c.fetchall()
    commands = [dict(r) for r in rows]
    return templates.TemplateResponse(request=request, name="admin/commands_manager.html", context={
        "request":  request,
        "commands": commands,
        "images":   _list_files(IMAGES_DIR, ALLOWED_IMAGES),
        "sounds":   _list_files(SOUNDS_DIR, ALLOWED_SOUNDS),
        "variables": VARIABLES_HELP,
    })


# ─── CRUD via API JSON (utilisé par le JS de la page) ─────────────────────────

@router.get("/api/admin/commands")
async def api_get_commands():
    try:
        async with get_db_connection() as conn:
            c = await conn.execute("""
                SELECT cc.*, v.username AS vip_owner_username
                FROM custom_commands cc
                LEFT JOIN viewers v ON v.twitch_id = cc.vip_owner_twitch_id
                ORDER BY cc.name ASC
            """)
            rows = await c.fetchall()
        return [dict(r) for r in rows]
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


@router.post("/api/admin/commands")
async def api_save_command(request: Request):
    try:
        data = await request.json()
        name = _safe_name(data["name"])
        
        # On regroupe les alias dans une simple chaîne de texte (ex: "rs,sociaux")
        aliases_str = ",".join([_safe_name(a) for a in data.get("aliases", [])])
        
        category = data.get("category", "Général").strip() or "Général"

        # Un nom / alias déjà pris par une commande système ou une langue de traduction ne serait
        # JAMAIS déclenché (le système passe avant) : on refuse plutôt que de créer une commande fantôme.
        from app.services.bot_system_commands_service import get_all_configs
        from app.services.features_service import LANGUAGES
        taken = {}
        for key, cfg in (await get_all_configs()).items():
            taken[cfg["command_name"].lower()] = key
            for a in cfg.get("aliases", []):
                taken[a] = key
        for candidate in [name] + [a for a in aliases_str.split(",") if a]:
            if candidate.lower() in taken:
                return JSONResponse(status_code=409, content={"error": f"« !{candidate} » est déjà pris par la commande système « {taken[candidate.lower()]} »"})
            if candidate.lower() in LANGUAGES:
                return JSONResponse(status_code=409, content={"error": f"« !{candidate} » est un code de langue de la traduction"})

        response_payload = {
            "text": data.get("text_response", ""),
            "image": data.get("image_file", ""),
            "sound": data.get("sound_file", ""),
            "obs": data.get("obs_data", {})
        }
        
        async with get_db_connection() as conn:
            await conn.execute("""
                INSERT INTO custom_commands
                    (name, aliases, type, response, chat_response, cooldown_global, cooldown_user,
                     min_role, is_active, active_from, active_until, created_by, category)
                VALUES ($1,$2,$3,$4,NULL,$5,$6,$7,$8,$9,$10,'admin',$11)
                ON CONFLICT (name) DO UPDATE SET
                    aliases        = EXCLUDED.aliases,
                    type           = EXCLUDED.type,
                    response       = EXCLUDED.response,
                    cooldown_global= EXCLUDED.cooldown_global,
                    cooldown_user  = EXCLUDED.cooldown_user,
                    min_role       = EXCLUDED.min_role,
                    is_active      = EXCLUDED.is_active,
                    active_from    = EXCLUDED.active_from,
                    active_until   = EXCLUDED.active_until,
                    category       = EXCLUDED.category,
                    updated_at     = NOW()
            """, (name, aliases_str, 'multi', json.dumps(response_payload),
                  int(data.get("cooldown_global", 10)),
                  int(data.get("cooldown_user", 30)),
                  data.get("min_role", "viewer"),
                  bool(data.get("is_active", True)),
                  data.get("active_from") or None,
                  data.get("active_until") or None,
                  category))
        return {"status": "ok", "name": name}
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})

@router.post("/api/admin/commands/toggle/{name}")
async def api_toggle_command(name: str):
    try:
        async with get_db_connection() as conn:
            await conn.execute(
                "UPDATE custom_commands SET is_active = NOT is_active WHERE name=$1", (_safe_name(name),))
        return {"status": "ok"}
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


@router.delete("/api/admin/commands/{name}")
async def api_delete_command(name: str):
    try:
        async with get_db_connection() as conn:
            await conn.execute("DELETE FROM custom_commands WHERE name=$1", (_safe_name(name),))
        return {"status": "ok"}
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


# ─── Test d'une commande ──────────────────────────────────────────────────────

@router.post("/api/admin/commands/test/{name}")
async def api_test_command(name: str):
    try:
        async with get_db_connection() as conn:
            c = await conn.execute(
                "SELECT * FROM custom_commands WHERE name=$1", (_safe_name(name),))
            row = await c.fetchone()
        if not row:
            return JSONResponse(status_code=404, content={"error": "Commande introuvable"})
        cmd = dict(row)
        return {
            "status":  "ok",
            "type":    cmd["type"],
            "response": _resolve_variables(cmd["response"] or ""),
            "chat":    _resolve_variables(cmd.get("chat_response") or ""),
        }
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


# ─── Upload & gestion des médias ─────────────────────────────────────────────

@router.post("/api/admin/commands/upload/{media_type}")
async def api_upload_media(media_type: str, file: UploadFile = File(...)):
    safe_filename = os.path.basename(file.filename or "")
    if not safe_filename:
        return JSONResponse(status_code=400, content={"error": "Nom de fichier invalide"})
    ext = os.path.splitext(safe_filename)[1].lower()
    if media_type == "image" and ext not in ALLOWED_IMAGES:
        return JSONResponse(status_code=400, content={"error": f"Format non supporté : {ext}"})
    if media_type == "sound" and ext not in ALLOWED_SOUNDS:
        return JSONResponse(status_code=400, content={"error": f"Format non supporté : {ext}"})
    folder = IMAGES_DIR if media_type == "image" else SOUNDS_DIR
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, safe_filename)
    with open(dest, "wb") as f:
        shutil.copyfileobj(file.file, f)
    return {"status": "ok", "filename": safe_filename}


@router.get("/api/admin/commands/media/{media_type}")
async def api_list_media(media_type: str):
    folder  = IMAGES_DIR if media_type == "image" else SOUNDS_DIR
    allowed = ALLOWED_IMAGES if media_type == "image" else ALLOWED_SOUNDS
    return {"files": _list_files(folder, allowed)}


@router.delete("/api/admin/commands/media/{media_type}/{filename}")
async def api_delete_media(media_type: str, filename: str):
    folder = IMAGES_DIR if media_type == "image" else SOUNDS_DIR
    folder_real = os.path.realpath(folder)
    path = os.path.realpath(os.path.join(folder_real, os.path.basename(filename)))
    if not path.startswith(folder_real + os.sep):
        return JSONResponse(status_code=400, content={"error": "Chemin invalide"})
    if os.path.exists(path):
        os.remove(path)
        return {"status": "ok"}
    return JSONResponse(status_code=404, content={"error": "Fichier introuvable"})


# ─── Import Streamer.bot ──────────────────────────────────────────────────────

@router.get("/admin/commands/import", response_class=HTMLResponse)
async def import_page(request: Request):
    return templates.TemplateResponse(request=request, name="admin/import_streamerbot.html", context={"request": request})


@router.post("/api/admin/commands/import/parse")
async def parse_streamerbot(file: UploadFile = File(...)):
    """Parse le fichier export Streamer.bot et prépare l'import Multi-Actions."""
    import gzip, re

    raw = await file.read()

    # Décoder base64 si nécessaire
    try:
        decoded = base64.b64decode(raw)
    except Exception:
        decoded = raw

    # Strip header SBAE et décompresser gzip
    if decoded[:4] == b'SBAE':
        decoded = gzip.decompress(decoded[4:])
    elif decoded[:2] == b'\x1f\x8b':
        decoded = gzip.decompress(decoded)

    data = json.loads(decoded)
    commands    = data['data']['commands']
    actions_raw = data['data']['actions']
    actions_by_name = {}
    for a in actions_raw:
        key = a['name'].lower().strip()
        actions_by_name[key] = a
        clean = re.sub(r'\(.*?\)', '', a['name']).lower().strip()
        actions_by_name[clean] = a

    ROLE_MAP = {0:'viewer', 1:'mod', 2:'admin', 3:'vip', 4:'sub'}

    def get_texts(action):
        texts = []
        for sub in action.get('subActions', []):
            # C'est ICI qu'était l'erreur : Streamer.bot utilise "message" et non "text" !
            msg = sub.get('message') or sub.get('text')
            if msg and sub.get('type') in (1, 10, 23):
                texts.append(msg)
        return texts

    def get_sounds(action):
        sounds = []
        for sub in action.get('subActions', []):
            sf = sub.get('soundFile', '')
            if sf:
                # On ne garde que le nom exact du fichier (ex: 'Attends attends.mp3')
                sounds.append(sf.replace('\\', '/').split('/')[-1])
        return sounds

    def get_obs(action):
        for sub in action.get('subActions', []):
            if sub.get('type') == 30:
                state = sub.get('state', 0)
                return {'action': 'source_show' if state==0 else 'source_hide' if state==1 else 'source_toggle',
                        'scene': sub.get('sceneName',''), 'source': sub.get('sourceName','')}
        return {}

    def convert_vars(text):
        if not text: return text
        return (text.replace('%userName%','{username}').replace('%username%','{username}')
                    .replace('%user%','{username}').replace('%rawInput%','{input}')
                    .replace('%rawinput%','{input}').replace('%input0%','{input}')
                    .replace('%followDate%','{follow_date}').replace('%gameName%','{game}'))

    def get_primary(cmd):
        return cmd.get('command','').split('\n')[0].strip().lstrip('!').lower()

    def get_aliases(cmd):
        parts = [p.strip().lstrip('!') for p in cmd.get('command','').split('\n') if p.strip()]
        return [p.lower() for p in parts[1:]] if len(parts) > 1 else []

    ready = []
    review = []
    moderation = []
    translate = []
    games = []

    for cmd in commands:
        primary = get_primary(cmd)
        aliases  = get_aliases(cmd)
        group    = cmd.get('group', 'Général')
        role     = ROLE_MAP.get(cmd.get('grantType', 0), 'viewer')
        cg       = cmd.get('globalCooldown', 10)
        cu       = cmd.get('userCooldown', 30)

        if any(x in group for x in ['Modo', 'Chat Mode']):
            moderation.append({'name': primary, 'aliases': aliases})
            continue
        if 'GAME' in group.upper():
            games.append({'name': primary, 'aliases': aliases})
            continue
        if 'Translate' in group or 'translate' in cmd.get('name','').lower():
            translate.append({'name': primary, 'aliases': aliases})
            continue

        action = actions_by_name.get(cmd.get('name','').lower().strip())
        if not action:
            review.append({'name': primary, 'aliases': aliases, 'reason': 'Action non trouvée'})
            continue

        texts  = get_texts(action)
        sounds = get_sounds(action)
        obs_data = get_obs(action)

        chat_msg = convert_vars(texts[0]) if texts else ""
        sound_file = sounds[0] if sounds else ""

        # On regroupe TOUT dans un seul JSON "Multi-actions"
        if chat_msg or sound_file or obs_data:
            payload = {
                "text": chat_msg,
                "image": "",
                "sound": sound_file,
                "obs": obs_data
            }
            ready.append({
                'name': primary, 
                'aliases': aliases, 
                'category': group,
                'response': json.dumps(payload),
                'cooldown_global': cg, 
                'cooldown_user': cu, 
                'min_role': role
            })
        else:
            review.append({'name': primary, 'aliases': aliases, 'reason': 'Action vide ou C# uniquement'})

    return {"ready": ready, "review": review, "moderation": moderation,
            "translate": translate, "games": games}


@router.post("/api/admin/commands/import/execute")
async def execute_import(request: Request):
    """Importe les commandes sélectionnées en DB au format Multi-Actions sans faire de doublons."""
    body = await request.json()
    commands = body.get('commands', [])
    imported = 0
    skipped  = 0
    errors   = []

    for cmd in commands:
        name = (cmd.get('name') or '').lower().strip()
        if not name:
            continue
        category = cmd.get('category', 'Général')
        
        # 👉 On regroupe tous les alias dans un seul texte (ex: "cmde,command")
        aliases_list = [a.lower().strip() for a in cmd.get('aliases', []) if a.lower().strip() and a.lower().strip() != name]
        aliases_str = ",".join(aliases_list)

        try:
            async with get_db_connection() as conn:
                c = await conn.execute("SELECT id FROM custom_commands WHERE name=$1", (name,))
                exists = await c.fetchone()
                if exists:
                    skipped += 1
                    continue
                
                # 👉 On insère UNE SEULE ligne qui contient le nom principal ET la colonne aliases
                await conn.execute("""
                    INSERT INTO custom_commands
                        (name, aliases, type, response, chat_response, cooldown_global,
                         cooldown_user, min_role, is_active, created_by, category)
                    VALUES ($1, $2, 'multi', $3, NULL, $4, $5, $6, FALSE, 'streamerbot_import', $7)
                """, (name, aliases_str, cmd.get('response','{}'),
                      int(cmd.get('cooldown_global', 10)),
                      int(cmd.get('cooldown_user', 30)),
                      cmd.get('min_role','viewer'), category))
                imported += 1
                
        except Exception as e:
            errors.append(f"{name}: {str(e)[:50]}")

    return {"imported": imported, "skipped": skipped, "errors": errors}

@router.get("/api/admin/sounds")
async def list_available_sounds():
    """Renvoie la liste des fichiers audio déjà uploadés dans le dossier du bot."""
    # Ajuste ce chemin selon l'emplacement réel de tes sons dans ton dossier CORE ou STATIC
    sound_dir = "/home/thomas/masthom/BOT_V2/static/commands/sounds"
    
    if not os.path.exists(sound_dir):
        return {"sounds": []}
        
    # Ne garder que les fichiers audio
    valid_extensions = ('.mp3', '.wav', '.ogg')
    files = [f for f in os.listdir(sound_dir) if f.lower().endswith(valid_extensions)]
    
    return {"sounds": sorted(files)}


# ─── Commandes système ────────────────────────────────────────────────────────

@router.get("/api/admin/system-commands")
async def api_get_system_commands():
    from app.services.bot_system_commands_service import SYSTEM_COMMANDS_DEFINITION, get_all_configs
    from app.services.features_service import LANGUAGES
    configs = await get_all_configs()
    result = []
    for defn in SYSTEM_COMMANDS_DEFINITION:
        key = defn["command_key"]
        cfg = configs.get(key, {})
        result.append({
            "command_key":  key,
            "label":        defn["label"],
            "description":  defn["description"],
            "command_name": cfg.get("command_name", defn["default_name"]),
            "aliases":      cfg.get("aliases", defn.get("default_aliases", [])),
            "enabled":      cfg.get("enabled", True),
            "min_role":     cfg.get("min_role", defn["default_role"]),
            # Les champs ajoutés plus tard à une définition apparaissent aussi pour les commandes déjà en base
            "messages":     {**defn["messages"], **(cfg.get("messages") or {})},
            "tags":         defn["tags"],
            "default_messages": defn["messages"],
            "name_locked":  defn.get("name_locked", False),
            "role_note":    defn.get("role_note", ""),
            "triggers":     sorted(LANGUAGES) if key == "translate" else [],
        })
    return result


async def _name_conflict(db, candidate: str, *, own_key: str, own_aliases_ok: bool = False) -> str | None:
    """Renvoie un message d'erreur si `candidate` (nom ou alias) est déjà pris par autre chose."""
    from app.services.bot_system_commands_service import get_all_configs
    from app.services.features_service import LANGUAGES
    cand = candidate.lower()
    for key, cfg in (await get_all_configs()).items():
        if key == own_key:
            continue
        if cfg["command_name"].lower() == cand or cand in cfg.get("aliases", []):
            return f"« !{cand} » est déjà utilisé par la commande système « {key} »"
    if own_key != "translate" and cand in LANGUAGES:
        return f"« !{cand} » est un code de langue de la traduction"
    await db.execute("SELECT name, aliases FROM custom_commands")
    for row in await db.fetchall():
        names = [row["name"].lower()] + [a.strip().lower() for a in (row["aliases"] or "").split(",") if a.strip()]
        if cand in names:
            return f"« !{cand} » est déjà utilisé par la commande personnalisée « {row['name']} »"
    return None


@router.patch("/api/admin/system-commands/{command_key}")
async def api_update_system_command(command_key: str, request: Request):
    from app.services.bot_system_commands_service import SYSTEM_COMMANDS_DEFINITION, invalidate_cache
    import json as _json
    import re as _re

    defn = next((d for d in SYSTEM_COMMANDS_DEFINITION if d["command_key"] == command_key), None)
    if not defn:
        return JSONResponse({"error": "Commande inconnue"}, status_code=404)

    body = await request.json()
    new_name     = body.get("command_name", "").strip().lower()
    enabled      = bool(body.get("enabled", True))
    min_role     = body.get("min_role", defn["default_role"])
    messages     = body.get("messages", {})
    raw_aliases  = body.get("aliases", [])
    if isinstance(raw_aliases, str):
        raw_aliases = _re.split(r"[,;\s]+", raw_aliases)
    aliases = list(dict.fromkeys(a.strip().lstrip("!").lower() for a in raw_aliases if a.strip()))

    if defn.get("name_locked"):
        new_name, aliases = defn["default_name"], []      # déclencheurs = codes de langue, non modifiables ici
    if not new_name or not _re.fullmatch(r"[a-zA-Z0-9éèêàùîôûç]+", new_name):
        return JSONResponse({"error": "Nom invalide (lettres/chiffres uniquement, sans !)"}, status_code=400)
    for alias in aliases:
        if not _re.fullmatch(r"[a-zA-Z0-9éèêàùîôûç]+", alias):
            return JSONResponse({"error": f"Alias invalide : « {alias} » (lettres/chiffres uniquement, sans !)"}, status_code=400)
    if new_name in aliases:
        aliases.remove(new_name)
    if min_role not in ("everyone", "sub", "vip", "mod", "broadcaster"):
        return JSONResponse({"error": "Rôle invalide"}, status_code=400)

    async with get_db_connection() as db:
        for candidate in [new_name] + aliases:
            problem = await _name_conflict(db, candidate, own_key=command_key)
            if problem:
                return JSONResponse({"error": problem}, status_code=409)

        await db.execute("""
            UPDATE bot_system_commands
            SET command_name = $1, enabled = $2, min_role = $3, messages = $4, aliases = $5
            WHERE command_key = $6
        """, (new_name, enabled, min_role, _json.dumps(messages), ",".join(aliases), command_key))

    invalidate_cache()
    return {"ok": True, "command_name": new_name, "aliases": aliases}


@router.get("/api/admin/commands/overview")
async def api_commands_overview():
    """Tout ce qui existe dans le bot et qui n'est PAS une carte éditable de cette page : on les liste
    pour qu'aucune commande ne reste invisible (roues, commandes Discord, lignes de base sans code)."""
    from app.services.bot_system_commands_service import SYSTEM_COMMANDS_DEFINITION
    defined = {d["command_key"] for d in SYSTEM_COMMANDS_DEFINITION}

    async with get_db_connection() as db:
        await db.execute("SELECT id, name, twitch_command FROM wheels WHERE COALESCE(twitch_command, '') <> '' ORDER BY id")
        wheels = [{"name": r["name"], "command": r["twitch_command"], "link": "/admin/wheels"} for r in await db.fetchall()]
        await db.execute("SELECT command_key, command_name, description FROM bot_system_commands ORDER BY command_key")
        orphans = [{"key": r["command_key"], "name": r["command_name"], "description": r["description"] or ""}
                   for r in await db.fetchall() if r["command_key"] not in defined]

    discord_cmds = []
    try:
        from app.services.discord_mod_service import discord_mod_bot
        discord_cmds = [{"name": c.name, "description": c.description} for c in discord_mod_bot.tree.get_commands()]
    except Exception:
        pass
    return {"wheels": wheels, "discord": discord_cmds, "orphans": orphans}


@router.post("/api/admin/system-commands/{command_key}/reset")
async def api_reset_system_command_messages(command_key: str):
    from app.services.bot_system_commands_service import SYSTEM_COMMANDS_DEFINITION, invalidate_cache
    import json as _json

    defn = next((d for d in SYSTEM_COMMANDS_DEFINITION if d["command_key"] == command_key), None)
    if not defn:
        return JSONResponse({"error": "Commande inconnue"}, status_code=404)

    async with get_db_connection() as db:
        await db.execute(
            "UPDATE bot_system_commands SET messages = $1 WHERE command_key = $2",
            (_json.dumps(defn["messages"]), command_key)
        )

    invalidate_cache()
    return {"ok": True}


# ─── Sons perso VIP (soumis par les viewers, à valider ici) ───────────────────

@router.get("/api/admin/vip-sounds")
async def api_list_vip_sounds():
    from app.services.vip_sound_service import list_pending_requests
    return await list_pending_requests()


@router.get("/api/admin/vip-sounds/{request_id}/audio")
async def api_vip_sound_audio(request_id: int, download: int = 0):
    async with get_db_connection() as conn:
        c = await conn.execute("SELECT filename, username FROM vip_sound_requests WHERE id = $1", (request_id,))
        row = await c.fetchone()
    if not row:
        return JSONResponse(status_code=404, content={"error": "Introuvable"})
    path = os.path.join(SOUNDS_DIR, row["filename"])
    if not os.path.exists(path):
        return JSONResponse(status_code=404, content={"error": "Fichier manquant"})
    if download:          # bouton « Télécharger » : fichier enregistré sous le pseudo du VIP
        return FileResponse(path, filename=f"son_vip_{row['username'] or request_id}{os.path.splitext(row['filename'])[1]}")
    return FileResponse(path)


@router.post("/api/admin/vip-sounds/{request_id}/approve")
async def api_approve_vip_sound(request_id: int, request: Request):
    from app.services.vip_sound_service import approve_request
    data = await request.json()
    result = await approve_request(request_id, data.get("message", ""))
    if "error" in result:
        return JSONResponse(status_code=400, content=result)
    return result


@router.post("/api/admin/vip-sounds/{request_id}/reject")
async def api_reject_vip_sound(request_id: int):
    from app.services.vip_sound_service import reject_request
    result = await reject_request(request_id)
    if "error" in result:
        return JSONResponse(status_code=400, content=result)
    return result
