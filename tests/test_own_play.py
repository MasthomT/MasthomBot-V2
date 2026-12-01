"""« !play » écrit par le bot lui-même (récompense / automatisation) : lancé, avec les droits du streamer, sans détournement."""
import asyncio
from types import SimpleNamespace

import pytest

from app.services import automation_service, bot_system_commands_service
from app.services import twitch_commands

MIXIN = next(c for c in vars(twitch_commands).values() if isinstance(c, type) and "run_own_play" in vars(c))


def _run(text, monkeypatch, enabled=True):
    calls = []

    async def by_name(name):
        return ("play", {"enabled": enabled}) if name == "play" else None
    monkeypatch.setattr(bot_system_commands_service, "get_config_by_name", by_name)

    async def tiktok(ctx, url):
        calls.append(("tiktok", url, ctx.author.is_broadcaster))

    async def clip(ctx, slug, query):
        calls.append(("clip", slug, query))
    bot = SimpleNamespace(channel_name="masthou", get_channel=lambda n: object(), _play_tiktok=tiktok, _play_clip=clip)

    async def go():
        ok = await MIXIN.run_own_play(bot, text)
        if ok:
            await bot._own_play_task
        return ok
    return asyncio.run(go()), calls


@pytest.mark.parametrize("text,expected", [
    ("!play https://vm.tiktok.com/ZN8u3em1n/", ("tiktok", "https://vm.tiktok.com/ZN8u3em1n/", True)),
    ("!play !play https://youtu.be/abc", ("tiktok", "https://youtu.be/abc", True)),
    ("!play regarde https://youtu.be/abc lol", ("tiktok", "https://youtu.be/abc", True)),
    ("!play", ("clip", None, None)),
    ("!play ", ("clip", None, None)),
])
def test_play(text, expected, monkeypatch):
    assert _run(text, monkeypatch) == (True, [expected])


@pytest.mark.parametrize("text", ["bonjour", "!autre truc", ""])
def test_not_play(text, monkeypatch):
    assert _run(text, monkeypatch) == (False, [])


def test_disabled(monkeypatch):
    assert _run("!play x", monkeypatch, enabled=False) == (False, [])


@pytest.mark.parametrize("template,sent,called", [
    ("!play {input}", True, True), ("{input}", True, False), ("!play {input}", False, False)])
def test_template_must_be_command(template, sent, called, monkeypatch):
    from app.services import twitch_service
    got = []

    async def own(text):
        got.append(text)
    monkeypatch.setattr(twitch_service, "twitch_bot", SimpleNamespace(run_own_play=own))
    asyncio.run(automation_service._run_own_command(template, "!play lien", sent))
    assert bool(got) is called
