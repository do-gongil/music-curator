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
