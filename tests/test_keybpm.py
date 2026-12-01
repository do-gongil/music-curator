import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import keybpm  # noqa: E402


@pytest.mark.parametrize("key,camelot", [
    ("C major", "8B"), ("G major", "9B"), ("B major", "1B"), ("F# major", "2B"), ("Db major", "3B"), ("F major", "7B"),
    ("A minor", "8A"), ("E minor", "9A"), ("B minor", "10A"), ("F# minor", "11A"), ("C# minor", "12A"),
    ("Ab minor", "1A"), ("F minor", "4A"), ("D minor", "7A"),
])
def test_camelot_table(key, camelot):
    assert keybpm.camelot(key) == camelot


def test_key_parsing_variants():
    assert keybpm.normalize_key("F♯ minor") == "F# minor"
    assert keybpm.normalize_key("f#m") == "F# minor"
    assert keybpm.normalize_key("Bb Major") == "Bb major"
    assert keybpm.normalize_key("E") == "E major"
    assert keybpm.normalize_key("H minor") is None
    assert keybpm.normalize_key("") is None
    assert keybpm.normalize_key("BB minor") == "Bb minor"  # IGNORECASE must not turn flat 'b' into note 'B'
    assert keybpm.normalize_key("E# major") is None  # enharmonic spellings outside the table are rejected, not KeyError


def test_track_id_rejects_non_track_uris():
    assert keybpm.track_id("spotify:track:3r8RuvgbX9s7ammBn07D3W") == "3r8RuvgbX9s7ammBn07D3W"
    assert keybpm.track_id("spotify:episode:3r8RuvgbX9s7ammBn07D3W") is None
    assert keybpm.track_id("spotify:track:../../etc") is None


def test_validate_fills_camelot_and_rejects_bad_values():
    ok = keybpm.validate({"uri": "spotify:track:3r8RuvgbX9s7ammBn07D3W", "key": "F# minor", "bpm": "133.9"})
    assert ok == {"key": "F# minor", "bpm": 133.9, "camelot": "11A", "time_signature": None,
                  "matched": None, "source": "whichkeybpm"}
    with pytest.raises(ValueError):  # camelot disagrees with key
        keybpm.validate({"uri": "spotify:track:3r8RuvgbX9s7ammBn07D3W", "key": "F# minor", "bpm": 134, "camelot": "8B"})
    with pytest.raises(ValueError):
        keybpm.validate({"uri": "spotify:track:3r8RuvgbX9s7ammBn07D3W", "key": "F# minor", "bpm": 999})
    assert keybpm.validate({"uri": "spotify:track:3r8RuvgbX9s7ammBn07D3W", "missing": True})["missing"] is True


def test_pending_put_join_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(keybpm, "CACHE", tmp_path / "cache.json")
    a, b = "spotify:track:" + "A" * 22, "spotify:track:" + "B" * 22
    tracks = tmp_path / "tracks.json"
    tracks.write_text(json.dumps([{"uri": a, "name": "Ditto", "artists": ["NewJeans"]},
                                  {"uri": b, "name": "X", "artists": ["Y"]}]), encoding="utf-8")
    pending = tmp_path / "pending.json"
    keybpm.main([str(tracks), "--pending", "--out", str(pending)])
    got = json.loads(pending.read_text(encoding="utf-8"))
    assert [p["uri"] for p in got] == [a, b]
    assert got[0]["lookup_url"] == "https://whichkeybpm.com/search?q=https%3A%2F%2Fopen.spotify.com%2Ftrack%2F" + "A" * 22

    results = tmp_path / "results.json"
    results.write_text(json.dumps([{"uri": a, "key": "F# minor", "bpm": 133.9},
                                   {"uri": b, "missing": True}]), encoding="utf-8")
    keybpm.main(["--put", str(results)])
    keybpm.main([str(tracks), "--pending", "--out", str(pending)])
    assert json.loads(pending.read_text(encoding="utf-8")) == []  # missing is cached too

    out = tmp_path / "keybpm.json"
    keybpm.main([str(tracks), "--out", str(out)])
    rows = json.loads(out.read_text(encoding="utf-8"))
    assert rows[0]["camelot"] == "11A" and rows[0]["bpm"] == 133.9
    assert rows[1]["camelot"] is None


def test_put_rejects_whole_batch_on_bad_row(tmp_path, monkeypatch):
    monkeypatch.setattr(keybpm, "CACHE", tmp_path / "cache.json")
    results = tmp_path / "results.json"
    results.write_text(json.dumps([{"uri": "spotify:track:" + "A" * 22, "key": "F# minor", "bpm": 120},
                                   {"uri": "spotify:track:" + "B" * 22, "key": "nonsense", "bpm": 120}]), encoding="utf-8")
    with pytest.raises(SystemExit):
        keybpm.main(["--put", str(results)])
    assert not (tmp_path / "cache.json").exists()
