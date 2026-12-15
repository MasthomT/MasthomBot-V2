import asyncio
import aiohttp
import json
import logging
import os
import time
import collections
from datetime import datetime
import dotenv

# État global consultable par le dashboard de santé
eventsub_connected: bool = False
eventsub_last_event_at: float = 0.0

from app.core.database import get_db_connection
from app.core import settings_cache
from app.repositories import viewer_repo
from app.services.credits_service import credits_service
from app.routes.overlays import trigger_overlay_event
from app.services import twitch_poll_state

SPIN_ANIMATION_SECONDS = 5.8

async def _spin_wheel_by_name(wheel_name: str) -> None:
    """Cherche une roue par nom et la fait tourner (meilleur-effort, silencieux si absente)."""
    try:
        from app.services.wheel_service import get_all_wheels, pick_winner
        from app.core.config import settings
        wheels = await get_all_wheels()
        wheel = next((w for w in wheels if w["name"].lower() == wheel_name.lower()), None)
        if not wheel or len(wheel.get("items", [])) < 2:
            return
        winner_index = pick_winner(wheel["items"])
        winner = wheel["items"][winner_index]
        await trigger_overlay_event({"type": "spin_wheel", "wheel_id": wheel["id"], "winner_index": winner_index})
        await asyncio.sleep(SPIN_ANIMATION_SECONDS)
        from app.services.twitch_service import twitch_bot
        channel = twitch_bot.get_channel(settings.TWITCH_CHANNEL.replace("#", "").lower())
        if channel:
            await channel.send(f"🎡 Roue {wheel_name} : {winner['label']} !")
    except Exception as e:
        logging.getLogger("masthbot.eventsub").error(f"❌ [WHEEL] Spin '{wheel_name}' : {e}")

logger = logging.getLogger("masthbot.eventsub")

processed_message_ids = collections.deque(maxlen=200)

# Twitch envoie "channel.subscribe" ET "channel.subscription.message" pour le MÊME abonnement
# dès que le viewer partage un message public (deux notifications EventSub distinctes, donc
# processed_message_ids ne les voit pas comme doublons). Sans ce garde-fou : XP en double,
# mois cumulés faussés dans le générique, ET abonnés comptés deux fois dans les stats.
# Fenêtre à 300s (pas 10s) : le viewer peut mettre du temps à taper/partager son message de
# resub après l'abonnement lui-même — un écart de 10s ratait ce cas et comptait un 2e sub.
_recent_sub_events: dict[str, float] = {}
_RECENT_SUB_WINDOW = 300.0


def _is_duplicate_sub(user_id: str) -> bool:
    now = time.time()
    for uid, ts in list(_recent_sub_events.items()):
        if now - ts > _RECENT_SUB_WINDOW:
            del _recent_sub_events[uid]
    if user_id in _recent_sub_events:
        return True
    _recent_sub_events[user_id] = now
    return False

async def log_stream_event(event_type, username, details):
    try:
        clean_username = str(username or "Inconnu").strip()
        formatted_details = details
        if isinstance(details, dict):
            if event_type == "sub":
                if details.get("is_gift"):
                    formatted_details = f"A reçu un abonnement cadeau (Tier {details.get('tier', '1')})"
                else:
                    formatted_details = f"Abonnement Tier {details.get('tier', '1')} (+{details.get('xp', 0)} EXP)"
            elif event_type == "subgift":
                formatted_details = f"A offert {details.get('count', 1)} abonnement(s) Tier {details.get('tier', '1')} (+{details.get('xp', 0)} EXP)"
            elif event_type == "raid":
                formatted_details = f"Raid de {details.get('viewers', 0)} personnes (+{details.get('xp', 0)} EXP)"
            elif event_type == "cheer":
                formatted_details = f"Don de {details.get('bits', 0)} Bits (+{details.get('xp_gained', 0)} EXP)"
            elif event_type == "follow":
                formatted_details = details.get("msg", "Bienvenue !")
            elif event_type == "reward":
                formatted_details = f"Récompense récupérée : {details.get('reward_name', 'Inconnue')}"
            elif event_type == "sanction":
                formatted_details = details.get("reason", "Sanction appliquée")
            else:
                formatted_details = json.dumps(details, ensure_ascii=False)

        async with get_db_connection() as conn:
            await conn.execute(
                "INSERT INTO stream_events (event_type, username, details, timestamp) VALUES ($1, $2, $3, NOW())",
                (event_type, username, str(details))
            )
        logger.info(f"🎉 [EVENT enregistré] {clean_username} -> {event_type.upper()}")
        if event_type in ("raid", "cheer", "subgift", "hype_train"):     # record battu ? la carte Record se met à jour
            try:
                from app.services import tcg_service
                tcg_service.schedule_records_refresh()
            except Exception as e:
                logger.error(f"❌ [TCG] records : {e}")
    except Exception as e:
        logger.error(f"❌ [DB EVENT ERROR] : {e}")

ALLOWED_STAT_COLUMNS = {"sub_months", "gifts_count", "bits_count", "rewards_claimed"}

def _fire_alert_bg(kind: str, user: str, **values) -> None:
    """Animation d'alerte à l'écran (voir alerts_service) — jamais bloquant pour le traitement de l'événement."""
    async def _go():
        try:
            from app.services import alerts_service
            await alerts_service.fire_alert(kind, user, **values)
        except Exception as e:
            logger.error(f"❌ [ALERTES] {kind} : {e}")
    asyncio.create_task(_go())


async def update_viewer_stat(user_id, username, stat_column, value, increment=True):
    if not user_id or not username: return
    if stat_column not in ALLOWED_STAT_COLUMNS:
        logger.error(f"❌ [DB STAT ERROR] Colonne non autorisée : {stat_column}")
        return
    try:
        async with get_db_connection() as conn:
            if increment:
                query = f"""
                    INSERT INTO viewers (twitch_id, username, {stat_column})
                    VALUES ($1, $2, $3)
                    ON CONFLICT(twitch_id) DO UPDATE SET
                        {stat_column} = COALESCE(viewers.{stat_column}, 0) + $4,
                        username = excluded.username
                """
                await conn.execute(query, (str(user_id), username, value, value))
            else:
                query = f"""
                    INSERT INTO viewers (twitch_id, username, {stat_column})
                    VALUES ($1, $2, $3)
                    ON CONFLICT(twitch_id) DO UPDATE SET
                        {stat_column} = $4,
                        username = excluded.username
                """
                await conn.execute(query, (str(user_id), username, value, value))
        logger.info(f"🏆 [STAT MAJ] {username} -> {stat_column} mis à jour (+{value} si inc).")
    except Exception as e:
        logger.error(f"❌ [DB STAT ERROR] Impossible de mettre à jour {stat_column} pour {username}: {e}")

async def get_current_xp_settings():
    try:
        d = await settings_cache.get_settings()
        if d:
            return {k: (v if v is not None else 0) for k, v in d.items()}
    except Exception as e:
        logger.error(f"❌ [SETTINGS ERROR] : {e}")

    return {
        "exp_sub_t1": 500, "exp_sub_t2": 1000, "exp_sub_t3": 2500,
        "exp_subgift_t1": 500, "exp_subgift_t2": 1000, "exp_subgift_t3": 2500,
        "exp_raid_per_viewer": 10
    }

async def subscribe_to_event(session, client_id, token, ws_session_id, sub_type, version, condition):
    url = "https://api.twitch.tv/helix/eventsub/subscriptions"
    headers = {
        "Client-ID": client_id,
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json"
    }
    payload = {
        "type": sub_type, "version": version, "condition": condition,
        "transport": { "method": "websocket", "session_id": ws_session_id }
    }
    async with session.post(url, headers=headers, json=payload) as resp:
        if resp.status == 202:
            logger.info(f"✅ Abonnement actif : {sub_type} (v{version})")
            return True
        err = await resp.text()
        logger.error(f"❌ Échec abonnement {sub_type} v{version} : {err}")
        return False

async def eventsub_routine():
    env = dotenv.dotenv_values("/home/thomas/masthom/BOT_V2/.env")
    client_id = env.get("TWITCH_CLIENT_ID", "").strip()
    token = env.get("TWITCH_OAUTH_TOKEN", "").replace("oauth:", "").strip()
    channel_name = env.get("TWITCH_CHANNEL", "").replace("#", "").strip()
    bot_name = env.get("TWITCH_BOT_USERNAME", "Felix").lower()

    if not client_id or not token:
        logger.error("❌ Identifiants Twitch manquants dans le .env.")
        return

    async with aiohttp.ClientSession() as session:
        headers = {"Client-ID": client_id, "Authorization": f"Bearer {token}"}
        async with session.get(f"https://api.twitch.tv/helix/users?login={channel_name}", headers=headers) as resp:
            data = await resp.json()
            if not data.get("data"):
                return
            broadcaster_id = data["data"][0]["id"]

        ws_url = "wss://eventsub.wss.twitch.tv/ws"
        already_subscribed = False  # un session_reconnect garde les abonnements existants, pas besoin de les recréer

        while True:
            reconnect_to = None
            async with session.ws_connect(ws_url, heartbeat=20) as ws:
                logger.info("📡 [WebSocket] Connexion établie. Écoute du direct lancée...")
                global eventsub_connected, eventsub_last_event_at
                eventsub_connected = True
                async for msg in ws:
                    eventsub_last_event_at = time.time()
                    if msg.type == aiohttp.WSMsgType.TEXT:
                        data = json.loads(msg.data)
                        msg_type = data.get("metadata", {}).get("message_type")
                        msg_id = data.get("metadata", {}).get("message_id")

                        if msg_id:
                            if msg_id in processed_message_ids: continue
                            processed_message_ids.append(msg_id)

                        if msg_type == "session_welcome":
                            ws_id = data["payload"]["session"]["id"]
                            logger.info(f"🆔 Session EventSub validée : {ws_id}")

                            if not already_subscribed:
                                c_broad = {"broadcaster_user_id": broadcaster_id}
                                c_raid = {"to_broadcaster_user_id": broadcaster_id}
                                c_mod = {"broadcaster_user_id": broadcaster_id, "moderator_user_id": broadcaster_id}

                                await subscribe_to_event(session, client_id, token, ws_id, "channel.subscribe", "1", c_broad)
                                await subscribe_to_event(session, client_id, token, ws_id, "channel.subscription.message", "1", c_broad)
                                await subscribe_to_event(session, client_id, token, ws_id, "channel.subscription.gift", "1", c_broad)
                                await subscribe_to_event(session, client_id, token, ws_id, "channel.raid", "1", c_raid)
                                # Raid SORTANT (c'est toi qui lances un raid) : message automatique dans le t'chat
                                await subscribe_to_event(session, client_id, token, ws_id, "channel.raid", "1", {"from_broadcaster_user_id": broadcaster_id})
                                await subscribe_to_event(session, client_id, token, ws_id, "channel.cheer", "1", c_broad)
                                await subscribe_to_event(session, client_id, token, ws_id, "channel.follow", "2", c_mod)
                                await subscribe_to_event(session, client_id, token, ws_id, "channel.ban", "1", c_broad)
                                # Début / fin de live (automatisations)
                                await subscribe_to_event(session, client_id, token, ws_id, "stream.online", "1", c_broad)
                                await subscribe_to_event(session, client_id, token, ws_id, "stream.offline", "1", c_broad)
                                # changement de catégorie / titre (même hors live) : thème automatique selon la catégorie
                                await subscribe_to_event(session, client_id, token, ws_id, "channel.update", "2", c_broad)
                                # Modérateurs : un modo protégé qui perd son statut est remis par le bot
                                await subscribe_to_event(session, client_id, token, ws_id, "channel.moderator.remove", "1", c_broad)
                                await subscribe_to_event(session, client_id, token, ws_id, "channel.moderator.add", "1", c_broad)
                                await subscribe_to_event(session, client_id, token, ws_id, "channel.channel_points_custom_reward_redemption.add", "1", c_broad)
                                await subscribe_to_event(session, client_id, token, ws_id, "channel.poll.begin", "1", c_broad)
                                await subscribe_to_event(session, client_id, token, ws_id, "channel.poll.progress", "1", c_broad)
                                await subscribe_to_event(session, client_id, token, ws_id, "channel.poll.end", "1", c_broad)
                                await subscribe_to_event(session, client_id, token, ws_id, "channel.prediction.begin", "1", c_broad)
                                await subscribe_to_event(session, client_id, token, ws_id, "channel.prediction.progress", "1", c_broad)
                                await subscribe_to_event(session, client_id, token, ws_id, "channel.prediction.end", "1", c_broad)
                                # Train de la Hype (v2, repli sur v1) et objectifs de la chaîne : animations d'alertes
                                for _t in ("begin", "progress", "end"):
                                    if not await subscribe_to_event(session, client_id, token, ws_id, f"channel.hype_train.{_t}", "2", c_broad):
                                        await subscribe_to_event(session, client_id, token, ws_id, f"channel.hype_train.{_t}", "1", c_broad)
                                for _t in ("begin", "end"):
                                    await subscribe_to_event(session, client_id, token, ws_id, f"channel.goal.{_t}", "1", c_broad)
                                already_subscribed = True
                            else:
                                logger.info("🔄 Reconnexion EventSub terminée — abonnements déjà actifs, pas de resouscription.")

                        elif msg_type == "notification":
                            sub_type = data["metadata"]["subscription_type"]
                            event = data["payload"]["event"]
                            conf = await get_current_xp_settings()
                            # Automatisations (page /admin/automatisations) : tâche de fond, ne ralentit pas le traitement normal
                            try:
                                from app.services import automation_service
                                asyncio.create_task(automation_service.on_eventsub(sub_type, event, broadcaster_id))
                            except Exception as e:
                                logger.error(f"❌ [AUTOMATISATION] {e}")
                            # Thème automatique : nouvelle catégorie, ou début du live (la catégorie a pu changer pendant une déconnexion)
                            if sub_type in ("channel.update", "stream.online"):
                                try:
                                    from app.services import theme_auto_service
                                    if sub_type == "channel.update":
                                        asyncio.create_task(theme_auto_service.on_category(event.get("category_name", "")))
                                    else:
                                        async def _auto_online():
                                            await theme_auto_service.on_category(await theme_auto_service.current_category())
                                        asyncio.create_task(_auto_online())
                                except Exception as e:
                                    logger.error(f"❌ [THÈME AUTO] {e}")

                            if sub_type in ["channel.subscribe", "channel.subscription.message"]:
                                user_name = event.get("user_name", "Inconnu")
                                user_id = event.get("user_id")
                                tier = event.get("tier", "1000")[0]

                                cumulative_months = event.get("cumulative_months", 1)
                                await update_viewer_stat(user_id, user_name, "sub_months", cumulative_months, increment=False)

                                # Twitch envoie "channel.subscribe" PUIS "channel.subscription.message"
                                # pour le MÊME abonnement dès que le viewer partage un message public
                                # (deux notifications distinctes). Sans ce garde-fou : XP en double et
                                # mois cumulés faussés (additionnés au lieu d'être corrigés).
                                if _is_duplicate_sub(user_id):
                                    if not event.get("is_gift"):
                                        from app.services.label_service import write_label
                                        write_label("dernier_sub.txt", f"{user_name} | {cumulative_months} mois")
                                        credits_service.correct_subscriber_months(user_name, cumulative_months)
                                elif not event.get("is_gift"):
                                    # Vrai sub (nouveau ou resub) → label "dernier sub" + XP + générique
                                    from app.services.label_service import write_label
                                    write_label("dernier_sub.txt", f"{user_name} | {cumulative_months} mois")
                                    _fire_alert_bg("sub", user_name, months=cumulative_months)
                                    xp = int(conf.get(f"exp_sub_t{tier}") or 500)
                                    await viewer_repo.add_experience(user_id, user_name, xp, "SUB", f"Abonnement Tier {tier}")
                                    await log_stream_event("sub", user_name, {"tier": tier, "xp": xp, "is_gift": False})
                                    credits_service.log_event("subscribers", user_name, str(cumulative_months))
                                    try:
                                        from app.services import tcg_boosters
                                        await tcg_boosters.on_sub(user_id, user_name, tier)
                                    except Exception as e:
                                        logger.error(f"❌ [TCG] Booster du sub : {e}")
                                else:
                                    # Sub OFFERT : le destinataire n'apparaît PAS dans "dernier sub"
                                    # (le donateur est géré par channel.subscription.gift). On l'ajoute
                                    # quand même au générique comme abonné présent sur le live.
                                    await log_stream_event("sub", user_name, {"tier": tier, "is_gift": True})
                                    credits_service.log_event("subscribers", user_name, str(cumulative_months))

                            elif sub_type == "channel.subscription.gift":
                                if not event.get("is_anonymous"):
                                    user_name = event.get("user_name", "Anonyme")
                                    user_id = event.get("user_id")
                                    count = int(event.get("total", 1))
                                    tier = event.get("tier", "1000")[0]
                                    val_per_sub = int(conf.get(f"exp_subgift_t{tier}") or 500)
                                    total_xp = val_per_sub * count

                                    from app.services.label_service import write_label
                                    write_label("dernier_subgift.txt", f"{user_name} | {count} subgifts")
                                    _fire_alert_bg("subgift", user_name, count=count)

                                    await update_viewer_stat(user_id, user_name, "gifts_count", count, increment=True)
                                    try:   # trophée « en une fois » : subs offerts pendant ce live
                                        if user_id and conf.get("personal_last_live_id"):
                                            async with get_db_connection() as _c:
                                                await viewer_repo.bump_session(_c, user_id, gifts=count)
                                    except Exception as _e:
                                        logger.error(f"❌ [TROPHÉES] Subs offerts de la session : {_e}")

                                    credits_service.log_event("gifters", user_name, f"{count} Subs offerts")
                                    await viewer_repo.add_experience(user_id, user_name, total_xp, "SUBGIFT", f"Offre {count} Subs Tier {tier}")
                                    await log_stream_event("subgift", user_name, {"count": count, "tier": tier, "xp": total_xp})
                                    try:
                                        from app.services import tcg_boosters
                                        await tcg_boosters.on_gift(user_id, user_name, count, tier)
                                    except Exception as e:
                                        logger.error(f"❌ [TCG] Booster des subs offerts : {e}")

                            elif sub_type == "channel.raid" and str(event.get("from_broadcaster_user_id")) == str(broadcaster_id):
                                pass  # raid SORTANT : géré par les automatisations (rien à compter comme raid reçu)

                            elif sub_type == "channel.raid":
                                raider_name = event.get("from_broadcaster_user_name", "Inconnu")
                                raider_id = event.get("from_broadcaster_user_id")
                                v_count = int(event.get("viewers", 0))
                                xp_per_head = int(conf.get("exp_raid_per_viewer") or 10)
                                total_xp = v_count * xp_per_head

                                from app.services.label_service import write_label
                                write_label("dernier_raid.txt", f"{raider_name} | {v_count} viewers")
                                _fire_alert_bg("raid", raider_name, viewers=v_count)

                                if raider_id:
                                    await viewer_repo.add_experience(raider_id, raider_name, total_xp, "RAID", f"Raid de {v_count} personnes")
                                await log_stream_event("raid", raider_name, {"viewers": v_count, "xp": total_xp})
                                credits_service.log_event("raiders", raider_name, f"{v_count} Viewers")
                                try:
                                    from app.services import tcg_boosters
                                    await tcg_boosters.on_raid(raider_id, raider_name, v_count)
                                except Exception as e:
                                    logger.error(f"❌ [TCG] Cartes du raid : {e}")

                            elif sub_type == "channel.cheer":
                                is_anon = event.get("is_anonymous", False)
                                user_name = "Anonyme" if is_anon else event.get("user_name", "Anonyme")
                                user_id = event.get("user_id")
                                bits = int(event.get("bits", 0))
                                total_xp = bits * 5

                                from app.services.label_service import write_label
                                write_label("dernier_bits.txt", f"{user_name} | {bits} bits")
                                _fire_alert_bg("bits", user_name, bits=bits)

                                if not is_anon and user_id:
                                    await update_viewer_stat(user_id, user_name, "bits_count", bits, increment=True)
                                    await viewer_repo.add_experience(user_id, user_name, total_xp, "CHEER", f"Don de {bits} bits")
                                    try:
                                        from app.services import tcg_boosters
                                        await tcg_boosters.on_bits(user_id, user_name, bits)
                                    except Exception as e:
                                        logger.error(f"❌ [TCG] Booster des bits : {e}")

                                await log_stream_event("cheer", user_name, {"bits": bits, "xp_gained": total_xp})
                                credits_service.log_event("bits", user_name, f"{bits} Bits")

                            elif sub_type == "channel.channel_points_custom_reward_redemption.add":
                                user_name = event.get("user_name", "Inconnu")
                                user_id = event.get("user_id")
                                reward_title = event.get("reward", {}).get("title", "Inconnue")

                                await update_viewer_stat(user_id, user_name, "rewards_claimed", 1, increment=True)
                                await log_stream_event("reward", user_name, {"reward_name": reward_title})

                                # Récompense « Screamer » (titre réglé dans /admin/alerts)
                                try:
                                    from app.services import alerts_service
                                    _sc = (await alerts_service.get_config())["screamer"]
                                    if _sc["enabled"] and _sc["reward_title"] and reward_title.strip().lower() == _sc["reward_title"].lower():
                                        await alerts_service.fire_screamer(source="récompense", user=user_name, force=True)
                                except Exception as e:
                                    logger.error(f"❌ [SCREAMER] Récompense : {e}")

                                # Récompense « Aura » : le viewer écrit une couleur, le cadre des écrans la prend
                                try:
                                    from app.services import aura_service
                                    await aura_service.handle_redemption(event)
                                except Exception as e:
                                    logger.error(f"❌ [AURA] Récompense : {e}")

                                # Récompense « booster du jour » du TCG
                                try:
                                    from app.services import tcg_boosters
                                    await tcg_boosters.handle_redemption(event)
                                except Exception as e:
                                    logger.error(f"❌ [TCG] Récompense booster : {e}")

                                # Récompenses du podium First / Deuz / Troiz : gérées par le bot
                                try:
                                    from app.services import podium_service
                                    await podium_service.handle_redemption(event)
                                except Exception as e:
                                    logger.error(f"❌ [PODIUM] Erreur traitement récompense : {e}")

                                if reward_title == "Polaroïd":
                                    from app.services.polaroid_service import send_polaroid
                                    asyncio.create_task(send_polaroid(user_name, event.get("user_input", "")))

                            elif sub_type.startswith("channel.hype_train."):
                                try:
                                    from app.services import alerts_service
                                    await alerts_service.handle_hype_train(sub_type.rsplit(".", 1)[-1], event, log_stream_event)
                                except Exception as e:
                                    logger.error(f"❌ [HYPE TRAIN] {e}")

                            elif sub_type in ("channel.goal.begin", "channel.goal.end"):
                                try:
                                    from app.services import alerts_service
                                    await alerts_service.handle_goal(sub_type.rsplit(".", 1)[-1], event)
                                except Exception as e:
                                    logger.error(f"❌ [OBJECTIF] {e}")

                            elif sub_type == "channel.follow":
                                user_name = event.get("user_name", "Inconnu")
                                from app.services.label_service import write_label
                                write_label("dernier_follow.txt", f"{user_name}")
                                _fire_alert_bg("follow", user_name)
                                await log_stream_event("follow", user_name, {"msg": "Bienvenue !"})
                                credits_service.log_event("followers", user_name)
                                try:   # TCG : carte Viewer s'il a déjà parlé dans le t'chat
                                    from app.services import tcg_service
                                    tcg_service._follow_checked.discard(str(event.get("user_id", "")))
                                    tcg_service.request_viewer_sync()
                                except Exception as e:
                                    logger.error(f"❌ [TCG] Follow : {e}")

                            elif sub_type in ("channel.moderator.remove", "channel.moderator.add"):
                                try:
                                    from app.services import mod_guard_service
                                    if sub_type.endswith("remove"):
                                        asyncio.create_task(mod_guard_service.on_moderator_removed(event))
                                    else:
                                        asyncio.create_task(mod_guard_service.on_moderator_added(event))
                                except Exception as e:
                                    logger.error(f"❌ [MODGUARD] Événement modérateur : {e}")
                                try:   # TCG : tous les modos ont leur carte
                                    from app.services import tcg_service
                                    tcg_service.request_viewer_sync()
                                except Exception as e:
                                    logger.error(f"❌ [TCG] Modo : {e}")

                            elif sub_type == "channel.ban":
                                user_name = event.get("user_name", "Inconnu")
                                mod = event.get("moderator_user_name", "Modo")
                                if mod.lower() != bot_name:
                                    action = "Ban" if event.get("is_permanent") else "Timeout"
                                    reason = event.get("reason") or "Aucune raison"
                                    await log_stream_event("sanction", user_name, {"reason": f"{action} par {mod} : {reason}"})

                            elif sub_type in [
                                "channel.poll.begin", "channel.poll.progress", "channel.poll.end",
                                "channel.prediction.begin", "channel.prediction.progress", "channel.prediction.end"
                            ]:
                                import app.services.twitch_poll_state as poll_state
                                from app.routes.overlays import trigger_overlay_event

                                is_prediction = "prediction" in sub_type
                                is_end_event = "end" in sub_type
                                is_begin_event = "begin" in sub_type 
                                status = "end" if is_end_event else "update"
                            
                                if is_begin_event:
                                    poll_state.chat_votes = {1: 0, 2: 0, 3: 0, 4: 0}
                            
                                title = event.get("title", "")
                                ends_at = event.get("locks_at") if is_prediction else event.get("ends_at")
                                total_votes = 0
                                choices = []
                            
                                raw_choices = event.get("outcomes", []) if is_prediction else event.get("choices", [])
                                for c in raw_choices:
                                    title_choice = c.get("title", "")
                                    native_votes = c.get("channel_points", 0) if is_prediction else c.get("votes", 0) + c.get("channel_points_votes", 0)
                                    total_votes += native_votes
                                    choices.append({"title": title_choice, "votes": native_votes})

                                try:
                                    from app.services.twitch_service import twitch_bot 
                                    channel = twitch_bot.get_channel(twitch_bot.channel_name)
                                
                                    if channel:
                                        prefixe = "🔮 PRÉDICTION" if is_prediction else "📊 SONDAGE"
                                        if is_begin_event:
                                            await channel.send(f"{prefixe} EN COURS : {title} ! Participez en haut du t'chat ! ⏳")
                                        elif is_end_event:
                                            if poll_state.current_twitch_poll is not None:
                                                if total_votes > 0:
                                                    winner = max(choices, key=lambda x: x["votes"])
                                                    pct = round((winner["votes"] / total_votes) * 100)
                                                    await channel.send(f"✅ {prefixe} TERMINÉ : {title} | 🏆 Gagnant : {winner['title']} avec {pct}% des votes ! GG !")
                                                else:
                                                    await channel.send(f"✅ {prefixe} TERMINÉ : {title} | 🤷‍♂️ Aucun participant pour cette fois !")
                                except Exception as e:
                                    print(f"⚠️ Erreur chat (Sondage) : {e}")

                                if is_end_event:
                                    final_poll_data = {
                                        "title": f"✅ {title} (Terminé)", "total_votes": total_votes,
                                        "is_prediction": is_prediction, "choices": choices, "ends_at": ends_at
                                    }
                                    await trigger_overlay_event({"type": "twitch_event_end", "payload": final_poll_data})
                                    poll_state.current_twitch_poll = None
                                else:
                                    poll_state.current_twitch_poll = {
                                        "title": title, "total_votes": total_votes, "is_prediction": is_prediction,
                                        "choices": choices, "ends_at": ends_at
                                    }
                                    await trigger_overlay_event({"type": f"twitch_event_{status}", "payload": poll_state.current_twitch_poll})

                        elif msg_type == "session_reconnect":
                            reconnect_to = data["payload"]["session"]["reconnect_url"]
                            logger.info(f"🔄 Reconnexion requise : {reconnect_to}")
                            break
                    elif msg.type in [aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR]:
                        break

            if reconnect_to:
                # Twitch demande de basculer vers cette URL précise pour garder les abonnements
                # existants — pas besoin de se resouscrire (cf. already_subscribed plus haut).
                ws_url = reconnect_to
                continue
            break

async def start_eventsub():
    global eventsub_connected
    while True:
        try:
            await eventsub_routine()
        except Exception as e:
            logger.error(f"🔥 [CRASH] : {e}. Redémarrage dans 15s...")
            eventsub_connected = False
            await asyncio.sleep(15)
