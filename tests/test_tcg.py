"""TCG : rareté relative à la chaîne (rang dans le type) et puissance des cartes."""
from app.services import tcg_service as T


def test_rarity_by_rank():
    scores = {str(i): i for i in range(100)}          # 100 clips, 99 = le plus vu
    r = T.rank_rarities(scores)
    assert r["99"] == "legendaire" and r["98"] == "epique"
    counts = {k: list(r.values()).count(k) for k in T.RARITY_KEYS}
    assert counts == {"base": 55, "commune": 30, "rare": 10, "epique": 4, "legendaire": 1, "unique": 0}


def test_small_pool_has_no_forced_legendary():
    r = T.rank_rarities({"a": 5, "b": 3, "c": 1})
    assert "legendaire" not in r.values() and "unique" not in r.values()


def test_one_legendary_from_ten():
    assert list(T.rank_rarities({str(i): i for i in range(10)}).values()).count("legendaire") == 1


def test_power_bounds_and_rarity_bonus():
    assert T.power(1.0, "unique", "x") <= 999 and T.power(0, "base", "x") >= 50
    assert T.power(.5, "legendaire", "s") - T.power(.5, "base", "s") == T.BONUS["legendaire"]


def test_copies_match_spec():
    assert T.COPIES == {"base": 1000, "commune": 500, "rare": 100, "epique": 50, "legendaire": 10, "unique": 1}
    assert round(sum(r[3] for r in T.RARITIES), 1) == 100.0
