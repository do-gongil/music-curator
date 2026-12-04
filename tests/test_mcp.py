import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import cli  # noqa: E402
import spotify  # noqa: E402


def test_merge_keeps_other_servers_and_keys():
    cfg = {"theme": "dark", "mcpServers": {"other": {"command": "x"}, "music-curator": {"command": "old"}}}
    out = cli.merge_mcp_config(cfg, {"command": "uvx"})
    assert out["theme"] == "dark"
    assert out["mcpServers"] == {"other": {"command": "x"}, "music-curator": {"command": "uvx"}}
    assert cfg["mcpServers"]["music-curator"] == {"command": "old"}  # input not mutated


def test_register_backs_up_and_refuses_broken_json(tmp_path):
    f = tmp_path / "mcp.json"
    cli.register(f)  # new file
    assert json.loads(f.read_text(encoding="utf-8"))["mcpServers"]["music-curator"] == cli.LAUNCH
    cli.register(f)  # existing file -> backup
    assert list(tmp_path.glob("mcp.json.bak-*"))
    f.write_text("{broken", encoding="utf-8")
    with pytest.raises(SystemExit):
        cli.register(f)
    assert f.read_text(encoding="utf-8") == "{broken"


mcp_server = pytest.importorskip("mcp_server")  # needs the `mcp` package


def test_run_turns_die_into_tool_error():
    with pytest.raises(mcp_server.ToolError, match="boom"):
        mcp_server.run(lambda: spotify.die("boom"))
    assert mcp_server.run(lambda: print("hi") or 3) == (3, "hi")


def test_search_tracks_shape(monkeypatch):
    item = {"uri": "spotify:track:" + "A" * 22, "name": "Ditto", "artists": [{"name": "NewJeans"}]}
    monkeypatch.setattr(spotify, "api", lambda *a, **k: {"tracks": {"items": [item]}})
    [r] = mcp_server.search_tracks(["NewJeans - Ditto"])
    assert r["uri"] == item["uri"] and r["confidence"] == 1.0 and r["artists"] == ["NewJeans"]


def test_keybpm_tools_roundtrip_and_reject(tmp_path, monkeypatch):
    import keybpm
    monkeypatch.setattr(keybpm, "CACHE", tmp_path / "cache.json")
    monkeypatch.setattr(spotify, "WORK", tmp_path / "work")
    a, b = "spotify:track:" + "A" * 22, "spotify:track:" + "B" * 22
    tracks = [{"uri": a, "name": "Ditto", "artists": ["NewJeans"]}, {"uri": b, "name": "X", "artists": ["Y"]}]
    monkeypatch.setattr(spotify, "read_tracks", lambda p: tracks)
    assert [p["uri"] for p in mcp_server.keybpm_pending("pl")] == [a, b]

    with pytest.raises(mcp_server.ToolError, match="거부"):  # one bad row -> nothing saved
        mcp_server.keybpm_save([{"uri": a, "key": "F# minor", "bpm": 134}, {"uri": b, "key": "nonsense", "bpm": 120}])
    assert not keybpm.CACHE.exists()

    mcp_server.keybpm_save([{"uri": a, "key": "F# minor", "bpm": 133.9}, {"uri": b, "missing": True}])
    assert mcp_server.keybpm_pending("pl") == []
    rows = mcp_server.get_keybpm("pl")
    assert rows[0]["camelot"] == "11A" and rows[1]["camelot"] is None


def test_prompts_registered():
    import asyncio
    names = {p.name for p in asyncio.run(mcp_server.mcp.list_prompts())}
    assert names == {"from_prompt", "extend", "mix", "curate", "report", "keybpm", "setup"}


def test_platform_routing_and_youtube_search(tmp_path, monkeypatch):
    import ytmusic
    monkeypatch.setattr(spotify, "setting", lambda name, default=None: default)  # no config: Spotify default
    assert mcp_server._mod() is spotify
    assert mcp_server._mod(None, ["ytmusic:track:AAAAAAAAAAA"]) is ytmusic
    assert mcp_server._mod("ytmusic") is ytmusic
    with pytest.raises(mcp_server.ToolError):
        mcp_server._mod("tidal")

    monkeypatch.setattr(ytmusic, "CACHE", tmp_path / "yt_cache.json")
    monkeypatch.setattr(ytmusic, "spotify_ready", lambda: False)
    with pytest.raises(mcp_server.ToolError, match="yt_search_pending"):
        mcp_server.search_tracks(["Bronze - Time Slip"], platform="ytmusic")
    [p] = mcp_server.yt_search_pending(["Bronze - Time Slip"])
    assert p["lookup_url"].startswith("https://www.youtube.com/results?search_query=")
    monkeypatch.setattr(ytmusic, "api", lambda *a, **k: {"items": [
        {"id": "AAAAAAAAAAA", "snippet": {"title": "Time Slip", "channelTitle": "Bronze - Topic"}}]})
    mcp_server.yt_search_save([{"query": "Bronze - Time Slip", "videoId": "AAAAAAAAAAA"}])
    [r] = mcp_server.search_tracks(["Bronze - Time Slip"], platform="ytmusic")
    assert r["uri"] == "ytmusic:track:AAAAAAAAAAA" and r["confidence"] == 1.0


def test_youtube_tools_registered():
    import asyncio
    names = {t.name for t in asyncio.run(mcp_server.mcp.list_tools())}
    assert {"yt_search_pending", "yt_search_save", "search_tracks", "reorder_playlist"} <= names


def test_desktop_config_found_in_store_install(tmp_path, monkeypatch):
    import cli
    monkeypatch.setattr(cli.sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    assert cli.client_configs()["Claude Desktop"] == tmp_path / "Roaming" / "Claude" / "claude_desktop_config.json"
    store = tmp_path / "Local" / "Claude-Data" / "claude_abc123" / "claude_desktop_config.json"
    store.parent.mkdir(parents=True)
    store.write_text("{}", encoding="utf-8")
    assert cli.client_configs()["Claude Desktop"] == store
