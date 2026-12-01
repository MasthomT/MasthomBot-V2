"""Félix : une réponse vide ou un échec de l'IA est retenté une fois, sans image."""
import asyncio
from types import SimpleNamespace as N

import pytest

from app.services import ai_service as A


def _ask(results, monkeypatch):
    seen = []

    async def create(**k):
        seen.append(k["messages"][-1]["content"])
        r = results[len(seen) - 1]
        if isinstance(r, Exception):
            raise r
        return N(choices=[N(finish_reason="stop", message=N(content=r, refusal=None))])
    monkeypatch.setattr(A.ai_service, "client", N(chat=N(completions=N(create=create))))
    A._conv_history.clear()
    out = asyncio.run(A.ai_service.get_felix_response(
        "x", {}, 1, "félix ?", False, 5, "", "", "", "p", "c", 120, image_base64="abc"))
    return out, seen


@pytest.mark.parametrize("first", [None, "", RuntimeError("panne")])
def test_retry_without_image(first, monkeypatch):
    out, seen = _ask([first, "miaou"], monkeypatch)
    assert out == "miaou" and isinstance(seen[0], list) and isinstance(seen[1], str)


def test_first_try(monkeypatch):
    out, seen = _ask(["coucou"], monkeypatch)
    assert out == "coucou" and len(seen) == 1


def test_gives_up(monkeypatch):
    out, seen = _ask([None, None], monkeypatch)
    assert "grillé" in out and len(seen) == 2 and not A._conv_history
