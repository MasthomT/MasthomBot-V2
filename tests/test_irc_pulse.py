"""Pouls du t'chat : sans rien reçu (pas même le PING de Twitch) depuis 11 min, le bot se relance."""
import asyncio
import time
from types import SimpleNamespace as N

import pytest

from app.services import twitch_timers as T


def _run(monkeypatch, **state):
    killed = []
    monkeypatch.setattr(T.os, "kill", lambda pid, sig: killed.append(sig))
    bot = N(**state)
    asyncio.run(T.TimersMixin.irc_pulse_timer._coro(bot))
    return bool(killed), bot


@pytest.mark.parametrize("state,kill", [
    ({"is_ready_flag": True, "_last_raw_at": time.time() - 12 * 60}, True),
    ({"is_ready_flag": True, "_last_raw_at": time.time() - 6 * 60}, False),
    ({"is_ready_flag": False, "_last_raw_at": time.time() - 99 * 60}, False),
])
def test_pulse(state, kill, monkeypatch):
    assert _run(monkeypatch, **state)[0] is kill


def test_first_check_starts_clock(monkeypatch):
    killed, bot = _run(monkeypatch, is_ready_flag=True)
    assert not killed and time.time() - bot._last_raw_at < 2
