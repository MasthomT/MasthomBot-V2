import asyncio
import logging
import json
import aiohttp
from datetime import datetime

from app.repositories import viewer_repo
from app.services.twitch_service import twitch_bot
from app.routes.overlays import trigger_overlay_event
from app.services.discord_service import send_message_to_discord
from app.core.config import settings
from app.core.database import get_db_connection

RARE_TIERS = {"Or", "Platine", "Diamant"}

# Conditions liées au TCG : twitch_id des viewers qui atteignent la valeur ($2). Les cartes de raid pas encore retournées ne comptent pas.
_SHOWN = "cp.revealed IS NOT FALSE"
TCG_CONDITIONS = {
    "tcg_cards_owned": f"SELECT cp.owner_id FROM tcg_copies cp WHERE {_SHOWN} GROUP BY cp.owner_id HAVING COUNT(DISTINCT cp.card_id) >= $2",
    "tcg_copies_owned": f"SELECT cp.owner_id FROM tcg_copies cp WHERE {_SHOWN} GROUP BY cp.owner_id HAVING COUNT(*) >= $2",
    "tcg_boosters_opened": "SELECT owner_id FROM tcg_boosters WHERE opened_at IS NOT NULL GROUP BY owner_id HAVING COUNT(*) >= $2",
    "tcg_drops": f"SELECT cp.owner_id FROM tcg_copies cp WHERE {_SHOWN} AND cp.source = 'drop' GROUP BY cp.owner_id HAVING COUNT(*) >= $2",
    "tcg_epiques": f"SELECT cp.owner_id FROM tcg_copies cp JOIN tcg_cards c ON c.id = cp.card_id WHERE {_SHOWN} AND c.rarity IN ('epique', 'legendaire', 'mythique', 'unique') AND c.status <> 'avent' GROUP BY cp.owner_id HAVING COUNT(*) >= $2",
    "tcg_legendaires": f"SELECT cp.owner_id FROM tcg_copies cp JOIN tcg_cards c ON c.id = cp.card_id WHERE {_SHOWN} AND c.rarity IN ('legendaire', 'mythique', 'unique') AND c.status <> 'avent' GROUP BY cp.owner_id HAVING COUNT(*) >= $2",
    "tcg_series": "SELECT owner_id FROM tcg_series_done GROUP BY owner_id HAVING COUNT(*) >= $2",
    "tcg_advent_days": "SELECT owner_id FROM tcg_advent_claims GROUP BY owner_id, year HAVING COUNT(*) >= $2",
    "tcg_uniques": f"SELECT cp.owner_id FROM tcg_copies cp JOIN tcg_cards c ON c.id = cp.card_id WHERE {_SHOWN} AND c.rarity = 'unique' AND c.status <> 'avent' GROUP BY cp.owner_id HAVING COUNT(*) >= $2",
}


# trophées TCG retirés à la main (ex. gagnés seulement grâce à un changement de rareté) : ne reviennent pas tout seuls
REVOKED_TABLE = ("CREATE TABLE IF NOT EXISTS trophy_revoked (twitch_id TEXT NOT NULL, trophy_id INTEGER NOT NULL, "
                 "revoked_at TIMESTAMPTZ NOT NULL DEFAULT now(), reason TEXT NOT NULL DEFAULT '', PRIMARY KEY (twitch_id, trophy_id))")


async def trophy_booster(twitch_id, username: str, tier: str, label: str) -> str:
    from app.services import tcg_boosters
    return await tcg_boosters.on_trophy(str(twitch_id), username, tier or "Standard", label)

logger = logging.getLogger("masthbot.trophies")

LIVE_MIN_VIEWERS = 10      # un jour compte comme « jour de live » si au moins 10 viewers ont été présents
PRESENT_MIN_S = 300        # présent = au moins 5 minutes de présence ce jour-là


async def ensure_columns(conn):
    await conn.execute("ALTER TABLE viewers ADD COLUMN IF NOT EXISTS session_at TIMESTAMPTZ")
    await conn.execute("ALTER TABLE viewers ADD COLUMN IF NOT EXISTS streak_best INTEGER NOT NULL DEFAULT 0")


async def update_streaks(conn) -> int:
    """Séries de lives d'affilée (Très ponctuel) : streak_days = série en cours, streak_best = meilleure série.
    Les jours sans live ne cassent pas la série ; le live du jour ne la casse pas tant qu'il n'est pas fini."""
    days = [r["day"] for r in await (await conn.execute(
        "SELECT day FROM viewer_daily_stats WHERE watchtime > 0 GROUP BY day HAVING count(*) >= $1 ORDER BY day", (LIVE_MIN_VIEWERS,))).fetchall()]
    if not days:
        return 0
    pos = {d: i for i, d in enumerate(days)}
    seen = {}
    me = str(settings.TWITCH_BROADCASTER_ID or "")
    for r in await (await conn.execute("SELECT twitch_id, day FROM viewer_daily_stats WHERE watchtime >= $1", (PRESENT_MIN_S,))).fetchall():
        if r["day"] in pos and r["twitch_id"] != me:          # le streamer est à tous ses lives : il ne compte pas
            seen.setdefault(r["twitch_id"], set()).add(pos[r["day"]])
    today = datetime.now().date()
    last = len(days) - 1
    ids, cur_l, best_l = [], [], []
    for tid, idx in seen.items():
        best = run = 0
        prev = None
        for i in sorted(idx):
            run = run + 1 if prev is not None and i == prev + 1 else 1
            best = max(best, run)
            prev = i
        end = last if last in idx or days[last] != today else last - 1      # live du jour pas encore vu : on regarde la veille
        cur = run if prev == end else 0
        ids.append(tid); cur_l.append(cur); best_l.append(best)
    cur = await conn.execute("""
        UPDATE viewers v SET streak_days = s.cur, streak_best = GREATEST(COALESCE(v.streak_best, 0), s.best)
        FROM unnest($1::text[], $2::int[], $3::int[]) AS s(tid, cur, best)
        WHERE v.twitch_id = s.tid AND (COALESCE(v.streak_days, 0) <> s.cur OR COALESCE(v.streak_best, 0) < s.best)
        RETURNING v.twitch_id""", (ids, cur_l, best_l))
    return len(await cur.fetchall())

async def auto_trophy_routine():
    """Scanne les viewers pour décerner les trophées selon TOUTES les stats exhaustives du panel."""
    logger.info("🏆 [TROPHY ENGINE] Démarrage du moteur de succès universel.")
    
    await asyncio.sleep(15)

    while True:
        try:
            async with get_db_connection() as conn:
                await ensure_columns(conn)
                try:
                    await update_streaks(conn)
                except Exception as e:
                    logger.error(f"❌ [TROPHY ENGINE] Séries de lives : {e}")
                c1 = await conn.execute("""
                    SELECT * FROM trophy_list 
                    WHERE condition_type != 'none' 
                    AND condition_value > 0
                """)
                rules_raw = await c1.fetchall()
                rules = [dict(r) for r in rules_raw]
                
                winners = []
                
                # 🛡️ LISTE BLANCHE
                valid_cols_direct = [
                    'messages', 'messages_session', 'emotes_global', 'commands_global',
                    'points', 'points_session', 'watchtime', 'watchtime_session', 'streak_days',
                    'gifts_count', 'gifts_session', 'bits_count', 'sub_months', 'rewards_claimed', 'is_vip',
                    'first_count', 'deuz_count', 'troiz_count', 'bombs_won', 'bombs_lost', 'words_guessed',
                    'roast_level', 'ai_prompts', 'is_mod', 'is_artist',
                    'games_rank_s_count', 'games_rank_a_count', 'games_rank_b_count', 'games_rank_c_count',
                    'poll_votes_count', 'questions_asked_count', 'streak_best'
                ]
                
                for rule in rules:
                    t_id = rule['id']
                    c_type = rule['condition_type']
                    c_val = rule['condition_value']
                    
                    target_col = c_type
                    target_val = c_val
                    custom_where = None
                    
                    if c_type == 'watchtime_h':
                        target_col = 'watchtime'
                        target_val = c_val * 3600
                    elif c_type == 'watchtime_session_m':
                        target_col = 'watchtime_session'
                        target_val = c_val * 60
                    elif c_type == 'level':
                        target_col = 'points'
                        target_val = int(100 * (c_val ** 2.2))
                    elif c_type == 'streak_days':
                        target_col = 'streak_best'          # meilleure série de lives d'affilée (pas seulement celle en cours)
                    elif c_type == 'all_trophies':
                        # tous les trophées automatiques (les trophées donnés à la main ne sont pas exigés)
                        custom_where = ("(SELECT count(*) FROM viewer_trophies vt JOIN trophy_list tl ON tl.id = vt.trophy_id "
                                        "WHERE vt.twitch_id = viewers.twitch_id AND tl.id <> $1 AND tl.condition_type <> 'none') >= "
                                        "(SELECT count(*) FROM trophy_list WHERE id <> $1 AND condition_type <> 'none')")
                    elif c_type == 'has_context':
                        custom_where = "(nickname IS NOT NULL OR favorite_game IS NOT NULL OR vibe IS NOT NULL OR useless_talent IS NOT NULL)"
                    elif c_type == 'has_web_login':
                        custom_where = "last_web_login IS NOT NULL"
                    elif c_type == 'is_vip':
                        target_col = 'is_vip'
                        target_val = 1
                    elif c_type == 'is_mod':
                        target_col = 'is_mod'
                        target_val = 1
                    elif c_type == 'is_artist':
                        target_col = 'is_artist'
                        target_val = 1
                    
                    if c_type in TCG_CONDITIONS:
                        await conn.execute(REVOKED_TABLE)
                        c_elig = await conn.execute(f"""
                            SELECT twitch_id, username FROM viewers
                            WHERE twitch_id IN ({TCG_CONDITIONS[c_type]})
                            AND twitch_id NOT IN (SELECT twitch_id FROM viewer_trophies WHERE trophy_id = $1)
                            AND twitch_id NOT IN (SELECT twitch_id FROM trophy_revoked WHERE trophy_id = $1)
                        """, (t_id, c_val))
                        elig = list(await c_elig.fetchall())
                        # trophée retiré à la main : il ne revient qu'avec des cartes obtenues APRÈS le retrait
                        if "cp." in TCG_CONDITIONS[c_type]:
                            c_rev = await conn.execute("SELECT r.twitch_id, r.revoked_at, v.username FROM trophy_revoked r JOIN viewers v ON v.twitch_id = r.twitch_id "
                                                       "WHERE r.trophy_id = $1 AND r.twitch_id NOT IN (SELECT twitch_id FROM viewer_trophies WHERE trophy_id = $1)", (t_id,))
                            for rv in await c_rev.fetchall():
                                q = "SELECT 1 WHERE $1::int IS NOT NULL AND EXISTS (" + TCG_CONDITIONS[c_type].replace(
                                    _SHOWN, f"{_SHOWN} AND cp.obtained_at > $3::timestamptz AND cp.owner_id = $4::text", 1) + ")"
                                if await (await conn.execute(q, (t_id, c_val, rv["revoked_at"], rv["twitch_id"]))).fetchone():
                                    await conn.execute("DELETE FROM trophy_revoked WHERE twitch_id = $1 AND trophy_id = $2", (rv["twitch_id"], t_id))
                                    elig.append({"twitch_id": rv["twitch_id"], "username": rv["username"]})
                        for v in elig:
                            await conn.execute("INSERT INTO viewer_trophies (twitch_id, trophy_id) VALUES ($1, $2)", (v['twitch_id'], t_id))
                            winners.append({"twitch_id": v['twitch_id'], "username": v['username'], "rule": dict(rule)})
                        continue

                    if not custom_where and target_col not in valid_cols_direct: 
                        continue
                    
                    if custom_where:
                        query = f"""
                            SELECT twitch_id, username FROM viewers 
                            WHERE {custom_where}
                            AND twitch_id NOT IN (SELECT twitch_id FROM viewer_trophies WHERE trophy_id = $1)
                        """
                        c_elig = await conn.execute(query, (t_id,))
                    else:
                        query = f"""
                            SELECT twitch_id, username FROM viewers 
                            WHERE {target_col} >= $1 
                            AND twitch_id NOT IN (SELECT twitch_id FROM viewer_trophies WHERE trophy_id = $2)
                        """
                        c_elig = await conn.execute(query, (target_val, t_id))
                        
                    eligible = await c_elig.fetchall()
                    
                    for v in eligible:
                        await conn.execute("INSERT INTO viewer_trophies (twitch_id, trophy_id) VALUES ($1, $2)", (v['twitch_id'], t_id))
                        winners.append({"twitch_id": v['twitch_id'], "username": v['username'], "rule": dict(rule)})

                for w in winners:
                    r = w['rule']
                    bonus_xp = r.get('reward_exp', 0)
                    event_details = f"A débloqué le succès : {r['icon']} {r['label']} !"

                    if bonus_xp > 0:
                        event_details += f" 🎁 (+{bonus_xp} EXP)"
                        # add_experience est déjà une fonction async qui gère la DB, 
                        # pas besoin de la mettre dans le bloc conn.execute courant.
                        await viewer_repo.add_experience(str(w['twitch_id']), w['username'], bonus_xp, "TROPHY", f"Succès : {r['label']}")

                    booster_txt = await trophy_booster(w['twitch_id'], w['username'], r.get('tier'), r['label'])
                    if booster_txt:
                        event_details += f" {booster_txt}"

                    details_json = json.dumps({"reason": event_details, "source": "Félix (Haut Fait)"}, ensure_ascii=False)
                    
                    # CORRECTION : Syntaxe PostgreSQL ($1, $2, $3) et tuple ( )
                    await conn.execute(
                        "INSERT INTO stream_events (event_type, username, details, timestamp) VALUES ($1, $2, $3, NOW())",
                        ("reward", w['username'], details_json)
                    )
                    
                    # 1. ENVOI DE L'ANIMATION OBS
                    try:
                        payload = {
                            "type": "trophy_unlock",
                            "details": {
                                "username": w['username'],
                                "trophy_name": r['label'],
                                "icon": r['icon'],
                                "tier": r.get('tier', 'Standard')
                            }
                        }
                        await trigger_overlay_event(payload)
                    except Exception as e:
                        logger.error(f"❌ Erreur Overlay Trophée : {e}")
                    
                    # 2. ENVOI DU MESSAGE DANS LE CHAT TWITCH 💬
                    try:
                        tier = r.get('tier', 'Standard')
                        tier_emojis = {
                            'Standard': '🎖️',
                            'Bronze': '🥉',
                            'Argent': '🥈',
                            'Or': '🥇',
                            'Platine': '💠',
                            'Diamant': '💎'
                        }
                        emoji = tier_emojis.get(tier, '🎖️')
                        
                        channel_name = settings.TWITCH_CHANNEL.replace("#", "").lower()
                        channel = twitch_bot.get_channel(channel_name)
                        
                        if channel:
                            msg = f"✨ DING ! @{w['username']} vient de débloquer le Haut Fait {emoji} {r['label']} {r['icon']} ! GG ! 🎉"
                            if bonus_xp > 0:
                                msg += f" (+{bonus_xp} EXP)"
                            if booster_txt:
                                msg += f" {booster_txt} à ouvrir sur fel-x.icu/boosters"
                            await channel.send(msg)
                    except Exception as e:
                        logger.error(f"❌ Erreur annonce chat Trophée : {e}")

                    # 3. ANNONCE DISCORD POUR LES TROPHÉES RARES 💎
                    try:
                        tier = r.get('tier', 'Standard')
                        if tier in RARE_TIERS and settings.TROPHY_DISCORD_CHANNEL_ID:
                            tier_emojis = {'Or': '🥇', 'Platine': '💠', 'Diamant': '💎'}
                            emoji = tier_emojis.get(tier, '🏆')
                            discord_msg = f"{emoji} **{w['username']}** vient de débloquer le succès **{tier}** : {r['icon']} {r['label']} !"
                            if bonus_xp > 0:
                                discord_msg += f" (+{bonus_xp} EXP)"
                            await send_message_to_discord(settings.TROPHY_DISCORD_CHANNEL_ID, discord_msg)
                    except Exception as e:
                        logger.error(f"❌ Erreur annonce Discord Trophée : {e}")

                    logger.info(f"🎉 [HAUT FAIT] {w['username']} a gagné '{r['label']}' !")

        except Exception as e:
            logger.error(f"❌ [TROPHY ENGINE] Erreur dans la boucle principale : {e}")

        await asyncio.sleep(300)

async def start_trophy_engine():
    await auto_trophy_routine()
