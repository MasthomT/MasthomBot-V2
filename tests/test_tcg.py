"""TCG : rareté relative à la chaîne (rang dans le type) et puissance des cartes."""
import copy
from app.services import tcg_service as T


def test_rarity_by_rank():
    scores = {str(i): i for i in range(100)}          # 100 clips, 99 = le plus vu
    r = T.rank_rarities(scores)
    assert r["99"] == "legendaire" and r["98"] == "epique"
    counts = {k: list(r.values()).count(k) for k in T.RARITY_KEYS}
    assert counts == {"base": 55, "commune": 30, "rare": 10, "epique": 4, "legendaire": 1, "mythique": 0, "unique": 0}


def test_small_pool_has_no_forced_legendary():
    r = T.rank_rarities({"a": 5, "b": 3, "c": 1})
    assert "legendaire" not in r.values() and "unique" not in r.values()


def test_one_legendary_from_ten():
    assert list(T.rank_rarities({str(i): i for i in range(10)}).values()).count("legendaire") == 1


def test_power_bounds_and_rarity_bonus():
    assert T.power(1.0, "unique", "x") <= 999 and T.power(0, "base", "x") >= 50
    assert T.power(.5, "legendaire", "s") - T.power(.5, "base", "s") == T.BONUS["legendaire"]


def test_copies_match_spec():
    assert T.COPIES == {"base": 1000, "commune": 500, "rare": 100, "epique": 50, "legendaire": 10, "mythique": 5, "unique": 1}
    assert round(sum(r[3] for r in T.RARITIES), 1) == 100.0


# ── boosters ──
import random

from app.services import tcg_boosters as B


def test_booster_guarantees():
    assert B.booster_slots("booster") == ["base"] * 5
    assert B.booster_slots("xl")[-1] == "rare"
    assert B.booster_slots("deluxe")[-2:] == ["rare", "epique"]           # la meilleure arrive en dernier
    assert B.booster_slots("ultimate")[-1] == "legendaire"
    rng = random.Random(1)
    for m in ("rare", "epique", "legendaire"):
        assert all(B.ORDER.index(B.pick_rarity(m, rng)) >= B.ORDER.index(m) for _ in range(500))


def test_rarity_chances_follow_spec():
    rng = random.Random(7)
    n = 200_000
    draws = [B.pick_rarity("base", rng) for _ in range(n)]
    assert abs(draws.count("base") / n - .564) < .01 and abs(draws.count("rare") / n - .10) < .01


def test_exhausted_cards_leave_the_draw():
    pool = {r: [] for r in B.ORDER}
    pool["legendaire"] = [[1, 1]]
    pool["epique"] = [[2, 5]]
    assert B._take(pool, "legendaire") == 1
    assert B._take(pool, "legendaire") == 2          # plus de légendaire libre : on descend d'un cran
    assert B._take({r: [] for r in B.ORDER}, "base") is None


def test_tier_kind():
    tiers = [[100, "booster"], [500, "xl"], [1000, "premium"]]
    assert B.tier_kind(tiers, 50) == "" and B.tier_kind(tiers, 100) == "booster" and B.tier_kind(tiers, 999) == "xl"


def test_clean_config():
    cfg = B.clean_config({"podium": {"1": "ultimate", "2": "nimp", "3": ""}, "drop": {"command": "!DropTCG", "interval_min": 1},
                          "bits": [[500, "xl"], [100, "booster"], [200, "faux"]]}, B.DEFAULT_CONFIG)
    assert cfg["podium"] == {"1": "ultimate", "2": "", "3": ""}
    assert cfg["drop"]["command"] == "droptcg" and cfg["drop"]["interval_min"] == 2
    assert cfg["bits"] == [[100, "booster"], [500, "xl"]]


def test_raid_split():
    assert divmod(40, B.CARDS_PER_BOOSTER) == (8, 0) and divmod(12, B.CARDS_PER_BOOSTER) == (2, 2)


def test_viewer_rarities_roles_and_range():
    from app.services.tcg_service import viewer_rarities, viewer_score, is_bot_name
    scores = {str(i): float(i) for i in range(20)}
    roles = {"0": "mod", "1": "vip"}
    r = viewer_rarities(scores, roles)
    assert r["0"] == "legendaire" and r["1"] == "epique"
    others = {k: v for k, v in r.items() if k not in roles}
    assert set(others.values()) <= {"commune", "rare"}          # Épique réservé aux VIP
    assert others["19"] == "rare" and others["2"] == "commune"
    # sub > follow > fraîcheur
    assert viewer_score(12, 100, 1) > viewer_score(0, 300, 1)
    assert viewer_score(0, 100, 1) > viewer_score(0, 100, 300)
    assert is_bot_name("StreamElements") and is_bot_name("streamforlovebot") and not is_bot_name("caif0")


def test_take_diversifies_types():
    import random as _r
    from app.services import tcg_boosters as B
    rng = _r.Random(3)
    pool = {r: [] for r in B.ORDER}
    pool["base"] = [[i, 10**6, "clip"] for i in range(500)] + [[1000 + i, 10**6, "clipper"] for i in range(10)]
    pool["commune"] = [[2000 + i, 500, "viewer"] for i in range(20)]
    picks = [B._take(pool, "base", rng) for _ in range(3000)]
    share = sum(p >= 1000 for p in picks) / len(picks)
    assert 0.08 < share < 0.2          # ~12 % de clippers (racine 10 contre racine 500), pas 2 % comme un tirage carte par carte
    # la rareté n'est jamais changée par la diversité
    assert B._take(pool, "commune", rng) >= 2000


def test_take_single_streamer_card_stays_rare():
    import random as _r
    from app.services import tcg_boosters as B
    rng = _r.Random(5)
    pool = {r: [] for r in B.ORDER}
    pool["epique"] = [[i, 10**6, "viewer", 1.0] for i in range(24)] + [[100 + i, 10**6, "categorie", 1.0] for i in range(20)] + [[999, 10**6, "streamer", B.card_weight("streamer", "streamer-epique")]]
    picks = [B._take(pool, "epique", rng) for _ in range(5000)]
    assert picks.count(999) / len(picks) < 0.05     # la carte du streamer ne sort plus dans 1 épique sur 3


def test_clip_rarities_from_mean():
    from app.services.tcg_service import clip_rarities
    views = {str(i): 10 for i in range(96)} | {"a": 25, "b": 45, "c": 70, "d": 3}
    r = clip_rarities(views)            # moyenne ≈ 11
    assert r["d"] == "base" and r["0"] == "base" and r["a"] == "rare" and r["b"] == "epique" and r["c"] == "legendaire"


def test_category_rarity_hours():
    from app.services.tcg_service import category_rarity
    assert [category_rarity(h) for h in (1, 20, 60, 150, 400)] == ["commune", "rare", "epique", "legendaire", "legendaire"]


def test_crown_top_legendary_becomes_mythic():
    r = T.crown({"a": "legendaire", "b": "legendaire", "c": "epique"}, {"a": 50, "b": 90, "c": 10})
    assert r == {"a": "legendaire", "b": "mythique", "c": "epique"}
    assert T.crown({"a": "epique"}, {"a": 5}) == {"a": "epique"}          # pas de légendaire : rien ne change


def test_foil_roll():
    rng = random.Random(11)
    n = 100_000
    share = sum(B.roll_foil("base", 5.0, rng) for _ in range(n)) / n
    assert abs(share - .05) < .005
    assert not any(B.roll_foil("unique", 100.0, rng) for _ in range(100))      # la 1 of 1 n'est jamais brillante
    assert not any(B.roll_foil("rare", 0, rng) for _ in range(100))


def test_recycle_all_keeps_foils():
    copies = [{"id": 1, "card_id": 7, "serial": 3, "foil": False}, {"id": 2, "card_id": 7, "serial": 9, "foil": True},
              {"id": 3, "card_id": 7, "serial": 12, "foil": False}, {"id": 4, "card_id": 8, "serial": 1, "foil": False},
              {"id": 5, "card_id": 9, "serial": 2, "foil": True}, {"id": 6, "card_id": 9, "serial": 5, "foil": True}]
    # carte 7 : on garde la brillante, les 2 normales partent ; carte 8 : seule ; carte 9 : que des brillantes, rien ne part
    assert B.duplicates_to_recycle(copies) == [1, 3]


def test_clean_config_foil():
    cfg = B.clean_config({"foil": {"chance": 250, "mult": 0}}, B.DEFAULT_CONFIG)
    assert cfg["foil"] == {"chance": 100.0, "mult": 1}


def test_emote_rarity_and_counts():
    assert T.emote_rarity({"emote_type": "follower", "tier": "", "format": ["static"]}) == "commune"
    assert T.emote_rarity({"emote_type": "subscriptions", "tier": "1000", "format": ["static", "animated"]}) == "rare"
    assert T.emote_rarity({"emote_type": "subscriptions", "tier": "2000", "format": ["static"]}) == "epique"
    assert T.emote_rarity({"emote_type": "subscriptions", "tier": "3000", "format": ["static", "animated"]}) == "legendaire"
    assert T.emote_counts("25:0-4,12-16/1902:6-10") == {"25": 2, "1902": 1} and T.emote_counts("") == {}


def test_event_details_formats():
    assert T.event_details('{"viewers": "12"}') == {"viewers": "12"}
    assert T.event_details("{'viewers': 38, 'xp': 380}")["viewers"] == 38
    assert T.event_details("Raid de 22 personnes (+220 EXP)") == {"viewers": 22}
    assert T.event_details("A offert 5 abonnement(s) Tier 1 (+750 EXP)") == {"count": 5}
    assert T.event_details("Don de 100 Bits (+5 EXP)") == {"bits": 100}
    assert T.event_details("") == {} and T.event_details("n'importe quoi") == {}


def test_champion_leader():
    from app.services.tcg_champions import pick_leader
    rows = [("a", "Alice", 10), ("b", "Bob", 10), ("c", "Caro", 4)]
    assert pick_leader(rows, None)[0][0] == "a"
    assert pick_leader(rows, "b")[0][0] == "b"                 # égalité : le détenteur garde la carte
    assert pick_leader(rows, "c") == (("a", "Alice", 10), ("b", "Bob", 10))    # dépassé : elle part au premier
    assert pick_leader([("a", "Alice", 0)], None) == (None, None)


def test_fullart_rarity_and_cards():
    assert [T.fullart_rarity(r) for r in ("base", "rare", "epique", "legendaire", "mythique")] == ["epique", "epique", "legendaire", "mythique", "mythique"]
    cards = [{"type": "emote", "ref": "e", "rarity": "commune", "attack": 300, "defense": 300},
             {"type": "categorie", "ref": "c1", "rarity": "commune", "attack": 300, "defense": 300},
             {"type": "categorie", "ref": "c2", "rarity": "rare", "attack": 400, "defense": 400},
             {"type": "clip", "ref": "x", "rarity": "legendaire", "attack": 800, "defense": 800}]
    fa = T.fullart_cards(cards)
    assert [(c["ref"], c["variant"], c["rarity"]) for c in fa] == [("fa-e", "fullart", "epique"), ("fa-c2", "fullart", "epique")]


def test_completed_series():
    assert B.completed_series({"clip": 3, "emote": 2}, {"clip": [1, 2, 3], "emote": [9]}) == {"clip"}
    assert B.completed_series({"clip": 0}, {}) == set()


def test_series_min_cards():
    cur = copy.deepcopy(B.DEFAULT_CONFIG)
    assert B.DEFAULT_CONFIG["series"]["min_cards"] == 5
    assert B.clean_config({"series": {"kind": "xl", "min_cards": 8}}, cur)["series"] == {"kind": "xl", "min_cards": 8}
    assert B.clean_config({"series": {"kind": "xl", "min_cards": 0}}, cur)["series"]["min_cards"] == 5     # vide → défaut
    assert B.clean_config({"series": {"kind": "xl", "min_cards": 9999}}, cur)["series"]["min_cards"] == 500


def test_fusion_victims_keep_best_and_foils():
    copies = [{"id": i, "serial": s, "foil": f} for i, s, f in [(1, 4, False), (2, 9, True), (3, 12, False), (4, 30, False), (5, 31, False), (6, 40, False), (7, 41, False)]]
    # gardé : la brillante (id 2) ; fondus : les 5 normales aux plus grands numéros
    assert sorted(B.fusion_victims(copies, 5)) == [3, 4, 5, 6, 7]
    assert B.fusion_victims(copies[:5], 5) == []          # pas assez de doubles


def test_collection_score_and_citation():
    assert B.collection_score(["base", "mythique", "unique"], foils=2, series=1) == 1 + 100 + 250 + 20 + 200
    assert T.parse_citation("Je ne rage jamais - masthom") == ("Je ne rage jamais", "masthom")
    assert T.parse_citation("@moineuh WAZZAAA") == ("WAZZAAA", "moineuh")
    assert T.parse_citation("juste une phrase") == ("juste une phrase", "")


def test_trade_side():
    import pytest
    from app.services.tcg_trades import check_side
    assert check_side([3, 3, "4"]) == [3, 4]
    for bad in ([], [1, 2, 3, 4, 5, 6]):
        with pytest.raises(ValueError):
            check_side(bad)


def test_citation_par_reponse():
    from app.services.tcg_service import reply_quote, unescape_tag
    assert unescape_tag(r"Je\sne\srage\sjamais\:\svraiment\\") == "Je ne rage jamais; vraiment\\"
    tags = {"reply-parent-msg-body": r"@bob\sc'est\sle\sjeu\sma\spauvre\sLucette",
            "reply-parent-display-name": "MiniMoineuh", "reply-parent-user-login": "minimoineuh"}
    assert reply_quote(tags) == ("c'est le jeu ma pauvre Lucette", "MiniMoineuh", "minimoineuh")
    assert reply_quote({}) == ("", "", "")


def test_recompenses_en_plus_et_delai_ouvrir():
    from app.services import tcg_boosters as B
    cur = __import__("json").loads(__import__("json").dumps(B.DEFAULT_CONFIG))
    cur["rewards"][0]["reward_id"] = "id-twitch-xl"
    cfg = B.clean_config({"rewards": [{"enabled": True, "reward_id": "pirate", "title": "XL", "cost": "4000", "kind": "xl", "per_stream": 2},
                                      {"enabled": False, "title": "", "cost": 0, "kind": "inconnu", "per_stream": ""},
                                      {"enabled": True, "title": "Deluxe", "cost": 20000, "kind": "deluxe", "per_stream": 0},
                                      {"enabled": True, "title": "en trop"}],
                          "open_window_sec": 9999}, cur)
    r = cfg["rewards"]
    assert len(r) == 3
    assert r[0]["reward_id"] == "id-twitch-xl" and r[0]["cost"] == 4000 and r[0]["per_stream"] == 2   # l'id ne vient jamais du formulaire
    assert r[1]["title"] == "Booster Premium Fel-X" and r[1]["kind"] == "premium" and r[1]["per_stream"] == 1
    assert r[2]["per_stream"] == 0
    assert cfg["open_window_sec"] == 600
    assert "dans les 30 s" in B.open_hint({"open_command": "ouvrir", "open_window_sec": 30})
    assert "pendant le live" in B.open_hint({"open_command": "ouvrir", "open_window_sec": 0})


def test_delai_recuperation_recompenses():
    from app.services import tcg_boosters as B
    import json
    cur = json.loads(json.dumps(B.DEFAULT_CONFIG))
    cfg = B.clean_config({"reward": {**cur["reward"], "cooldown_sec": "120", "max_per_stream": -3},
                          "rewards": [{**r, "cooldown_sec": v} for r, v in zip(cur["rewards"], (0, "abc", 10**9))]}, cur)
    assert cfg["reward"]["cooldown_sec"] == 120 and cfg["reward"]["max_per_stream"] == 0
    assert [r["cooldown_sec"] for r in cfg["rewards"]] == [0, 600, 604800]      # « abc » garde la valeur par défaut, plafond 7 jours


def test_heure_brillante_multiplie_les_chances(monkeypatch):
    import asyncio
    import time
    from app.services import tcg_boosters as B
    cfg = copy.deepcopy(B.DEFAULT_CONFIG)

    async def fake_cfg():
        return cfg
    monkeypatch.setattr(B, "get_config", fake_cfg)
    monkeypatch.setattr(B, "foil_hour", {"id": 0, "until": 0.0, "mult": 1, "minutes": 0})
    assert asyncio.run(B.foil_chance()) == cfg["foil"]["chance"]
    B.foil_hour.update(id=1, until=time.time() + 60, mult=2, minutes=15)
    assert asyncio.run(B.foil_chance()) == cfg["foil"]["chance"] * 2
    assert B.foil_hour_state()["active"] and 55 <= B.foil_hour_state()["left"] <= 60
    B.foil_hour.update(until=time.time() - 1)                      # terminée : retour à la normale
    assert asyncio.run(B.foil_chance()) == cfg["foil"]["chance"] and not B.foil_hour_state()["active"]
    cfg["foil"]["chance"] = 80.0
    B.foil_hour.update(until=time.time() + 60, mult=3)
    assert asyncio.run(B.foil_chance()) == 100.0                   # jamais plus de 100 %
    clean = B.clean_config({"foil_hour": {"minutes": 999, "mult": 1}}, copy.deepcopy(B.DEFAULT_CONFIG))
    assert clean["foil_hour"] == {"minutes": 120, "mult": 2}


def test_vitrine_trois_cartes_maximum():
    import asyncio
    import pytest
    from app.services import tcg_boosters as B
    with pytest.raises(ValueError):
        asyncio.run(B.set_showcase("0", [1, 2, 3, 4]))


def _pool():
    """100 cartes clip : 60 rares, 30 épiques, 8 légendaires, 2 mythiques (score = id)."""
    rar = ["rare"] * 60 + ["epique"] * 30 + ["legendaire"] * 8 + ["mythique"] * 2
    return [{"id": i, "type": "clip", "ref": str(i), "variant": "", "rarity": r, "locked": False, "score": i, "pw": 0, "max_serial": 0}
            for i, r in enumerate(rar)]


def test_quotas_montent_d_un_cran_sans_rien_descendre():
    cards = _pool()
    moves = T.plan_rebalance(cards, {"mythique": 5, "legendaire": 10, "epique": 30})
    order = T.RARITY_KEYS
    before = {c["id"]: c["rarity"] for c in cards}
    assert all(order.index(new) == order.index(before[i]) + 1 for i, new in moves.items())     # toujours un seul cran
    fin = [moves.get(c["id"], c["rarity"]) for c in cards]
    assert fin.count("mythique") >= 5 and fin.count("legendaire") >= 10 and fin.count("epique") >= 30
    # ce sont les meilleures légendaires qui deviennent mythiques
    assert {i for i, r in moves.items() if r == "mythique"} == {95, 96, 97}
    assert T.plan_rebalance([{**c, "rarity": moves.get(c["id"], c["rarity"])} for c in cards],
                            {"mythique": 5, "legendaire": 10, "epique": 30}) == {}    # déjà respecté : rien ne bouge


def test_quotas_respectent_verrou_numeros_et_full_art():
    cards = _pool()
    cards[97]["locked"] = True                    # rareté fixée à la main
    cards[96]["max_serial"] = 8                   # le n°8 est distribué : ne tient pas dans 5 exemplaires Mythique
    cards.append({"id": 200, "type": "clip", "ref": "fa-95", "variant": "fullart", "rarity": "mythique", "locked": False,
                  "score": 0, "pw": 0, "max_serial": 0})
    cards.append({"id": 201, "type": "clip", "ref": "fa-89", "variant": "fullart", "rarity": "legendaire", "locked": False,
                  "score": 0, "pw": 0, "max_serial": 0})
    moves = T.plan_rebalance(cards, {"mythique": 6, "legendaire": 0, "epique": 0})
    assert 97 not in moves and 96 not in moves and moves.get(95) == "mythique"
    moves = T.plan_rebalance(cards, {"mythique": 0, "legendaire": 12, "epique": 0})
    assert moves.get(89) == "legendaire" and moves.get(201) == "mythique"         # la Full Art suit sa carte


def test_carte_supprimee_ne_revient_pas():
    import asyncio

    class FakeDB:
        def __init__(self, banned): self.banned, self.inserted = banned, []
        async def execute(self, sql, args=()):
            db = self
            class Cur:
                async def fetchone(self_):
                    if sql.startswith("SELECT id, status"):
                        return None
                    if "tcg_banned" in sql:
                        types, refs = args
                        return {"x": 1} if any((t, r) in db.banned for t in types for r in refs) else None
            if sql.startswith("INSERT INTO tcg_cards"):
                db.inserted.append(args[1])
            return Cur()

    card = {"type": "clipper", "ref": "42", "title": "X", "attack": 1, "defense": 1, "rarity": "base"}
    db = FakeDB({("clipper", "42")})
    assert asyncio.run(T._upsert(db, card)) == "banned" and not db.inserted
    assert asyncio.run(T._upsert(db, {**card, "ref": "fa-42"})) == "banned"          # ni sa Full Art
    db = FakeDB({("viewer", "7")})
    assert asyncio.run(T._upsert(db, {**card, "type": "moderateur", "ref": "7"})) == "banned"   # viewer devenu modo
    db = FakeDB(set())
    assert asyncio.run(T._upsert(db, card)) == "new" and db.inserted == ["42"]


def test_quotas_ne_montent_jamais_un_viewer_en_legendaire():
    cards = [{"id": i, "type": "viewer", "ref": str(i), "variant": "", "rarity": "epique", "locked": False, "score": i, "pw": 0, "max_serial": 0}
             for i in range(20)]
    assert T.plan_rebalance(cards, {"mythique": 0, "legendaire": 50, "epique": 0}) == {}
    assert T.capped("viewer", "mythique") == "epique" and T.capped("moderateur", "legendaire") == "legendaire"


def test_serie_felix_entre_epique_et_mythique():
    assert T.in_range("felix", "rare") == "epique" and T.in_range("felix", "unique") == "mythique"
    assert T.in_range("felix", "legendaire") == "legendaire" and T.in_range("clip", "base") == "base"
    assert T.capped("felix", "unique") == "mythique"


def test_commande_tcg_explique_le_principe(monkeypatch):
    import asyncio
    from app.services import tcg_boosters as B
    said = []

    async def fake_say(t): said.append(t)

    async def fake_cfg():
        import copy as _c
        return _c.deepcopy(B.DEFAULT_CONFIG)

    monkeypatch.setattr(B, "_say", fake_say)
    monkeypatch.setattr(B, "get_config", fake_cfg)
    B._info_last.pop("help", None)
    assert "tcg" in B.HELP_COMMANDS and "tcg" not in B.INFO_COMMANDS
    assert len(B.DEFAULT_CONFIG["help_text"]) <= 480
    assert B.clean_config({"help_text": ""}, B.DEFAULT_CONFIG)["help_text"] == B.DEFAULT_CONFIG["help_text"]
