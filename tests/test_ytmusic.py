import io
import json
import random
import sys
import urllib.error
from argparse import Namespace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import keybpm  # noqa: E402
import spotify  # noqa: E402
import ytmusic  # noqa: E402

A, B, C = "AAAAAAAAAAA", "BBBBBBBBBBB", "CCCCCCCCCCC"


class FakeAPI:
    """Records calls; answers from {(method, path): value or fn(params, body)}."""

    def __init__(self, routes=None):
        self.calls, self.routes = [], routes or {}

    def __call__(self, method, path, params=None, body=None):
        self.calls.append((method, path, params, body))
        r = self.routes.get((method, path))
        return r(params, body) if callable(r) else (r or {})


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(spotify, "WORK", tmp_path / "work")
    monkeypatch.setattr(spotify, "HOME", tmp_path)
    monkeypatch.setattr(ytmusic, "CACHE", tmp_path / "yt_cache.json")
    return tmp_path


def video(vid, title, channel):
    return {"id": vid, "snippet": {"title": title, "channelTitle": channel}}


def test_track_parsing_topic_mv_and_deleted():
    assert ytmusic.artist_of("Bronze - Topic") == "Bronze"
    assert ytmusic.artist_of("TaylorSwiftVEVO") == "TaylorSwift"
    t = ytmusic.make_track(A, "Time Slip", "Bronze - Topic", "PL")
    assert t["uri"] == "ytmusic:track:" + A and t["name"] == "Time Slip" and t["artists"] == ["Bronze"]
    mv = ytmusic.make_track(B, "NewJeans - Ditto (Official MV)", "HYBE LABELS", "PL")
    assert mv["artists"] == ["NewJeans"] and mv["name"] == "Ditto"
    duo = ytmusic.make_track(B, "[MV] PATEKO (파테코), Kid Wine - 친구 (Official Music Video)", "Kid Wine", "PL")
    assert duo["artists"] == ["PATEKO", "Kid Wine"] and duo["name"] == "친구"
    assert ytmusic.confidence("PATEKO - 친구", duo["name"], duo["artists"]) == 1.0
    nfd = ytmusic.make_track(B, "친구", "PATEKO - Topic", "PL")  # API sends NFD Hangul
    assert nfd["name"] == "친구" and ytmusic.confidence("PATEKO - 친구", "친구", ["PATEKO"]) == 1.0
    item = {"id": "i1", "snippet": {"title": "X", "videoOwnerChannelTitle": "Y - Topic", "resourceId": {"videoId": C}}}
    assert ytmusic.track_from_item(item, "PL")["artists"] == ["Y"]
    deleted = {"id": "i2", "snippet": {"title": "Deleted video", "resourceId": {"videoId": A}}}
    assert ytmusic.track_from_item(deleted, "PL") is None


def test_video_id_and_load_ids_reject_other_uris(tmp_path):
    assert ytmusic.video_id("ytmusic:track:" + A) == A
    assert ytmusic.video_id("ytmusic:track:../../etc/x") is None
    assert ytmusic.video_id("ytmusic:track:" + A + "\n") is None
    assert keybpm.track_id("ytmusic:track:" + A + "\n") is None
    f = tmp_path / "u.json"
    f.write_text(json.dumps(["spotify:track:" + "A" * 22]))
    with pytest.raises(SystemExit):
        ytmusic.load_ids(str(f))


def lis_len(seq):
    return len(ytmusic.lis(seq))


def apply(have, moves):
    cur = list(have)
    for item_id, _, pos in moves:
        i = next(k for k, (iid, _) in enumerate(cur) if iid == item_id)
        cur.insert(pos, cur.pop(i))
    return [v for _, v in cur]


def test_plan_moves_reaches_order_with_fewest_moves():
    have = [(f"i{n}", v) for n, v in enumerate("abcde")]
    assert ytmusic.plan_moves(have, list("abcde")) == []
    assert len(ytmusic.plan_moves(have, list("bcdea"))) == 1  # first song to the end: one move, not four
    rng = random.Random(7)
    for _ in range(300):
        vids = [rng.choice("abcdefg") for _ in range(rng.randint(1, 12))]  # duplicates included
        have = [(f"i{n}", v) for n, v in enumerate(vids)]
        want = rng.sample(vids, len(vids))
        moves = ytmusic.plan_moves(have, want)
        assert apply(have, moves) == want
        assert all(0 <= pos < len(vids) for _, _, pos in moves)


def test_pending_skips_cached_and_duplicates(home):
    ytmusic.save_cache({ytmusic.qkey("Bronze - Time Slip"): {"missing": True}})
    out = ytmusic.pending(["Bronze - Time Slip", "Night Tempo - Plastic Love", "night tempo -  plastic love"])
    assert [p["query"] for p in out] == ["Night Tempo - Plastic Love"]
    assert out[0]["lookup_url"] == "https://www.youtube.com/results?search_query=Night+Tempo+Plastic+Love"


def test_put_verifies_and_is_all_or_nothing(home, monkeypatch):
    fake = FakeAPI({("GET", "/videos"): lambda p, b: {"items": [video(A, "Time Slip", "Bronze - Topic")]}})
    monkeypatch.setattr(ytmusic, "api", fake)
    with pytest.raises(SystemExit):  # malformed id: rejected before any API call
        ytmusic.put([{"query": "Bronze - Time Slip", "videoId": A}, {"query": "X - Y", "videoId": "bad"}])
    assert not fake.calls and not ytmusic.CACHE.exists()
    with pytest.raises(SystemExit):  # well-formed but unknown video
        ytmusic.put([{"query": "Bronze - Time Slip", "videoId": A}, {"query": "X - Y", "videoId": B}])
    assert not ytmusic.CACHE.exists()

    rows = ytmusic.put([{"query": "Bronze - Time Slip", "videoId": A}, {"query": "X - Y", "missing": True}])
    assert rows[0]["uri"] == "ytmusic:track:" + A and rows[0]["confidence"] == 1.0
    assert rows[1]["uri"] is None and rows[1]["missing"]
    assert ytmusic.cached(["bronze - time slip", "Q - R"])[1]["pending"]


def test_via_spotify_only_searches_confirmed_songs(home, monkeypatch):
    monkeypatch.setattr(ytmusic, "spotify_ready", lambda: True)
    conf = {"Bronze - Time Slip": 0.95, "Made Up - Song": 0.3}
    monkeypatch.setattr(spotify, "search_one", lambda q: {
        "query": q, "uri": "spotify:track:" + "A" * 22, "name": q.split(" - ")[1],
        "artists": [q.split(" - ")[0]], "confidence": conf[q]})
    hits = {"items": [
        {"id": {"videoId": B}, "snippet": {"title": "Bronze - Time Slip (Live)", "channelTitle": "Some Fan"}},
        {"id": {"videoId": A}, "snippet": {"title": "Time Slip", "channelTitle": "Bronze - Topic"}}]}
    fake = FakeAPI({("GET", "/search"): hits})
    monkeypatch.setattr(ytmusic, "api", fake)
    rows = ytmusic.via_spotify(["Bronze - Time Slip", "Made Up - Song"])
    assert [c[1] for c in fake.calls] == ["/search"]  # the 0.3 one never costs YouTube quota
    assert rows[0]["uri"] == "ytmusic:track:" + A  # Topic upload wins
    assert rows[1]["uri"] is None and rows[1]["spotify_confidence"] == 0.3
    ytmusic.via_spotify(["Bronze - Time Slip"])  # cached now
    assert len(fake.calls) == 1


def test_create_is_private_in_order_and_prints_quota(home, monkeypatch, capsys, tmp_path):
    fake = FakeAPI({("POST", "/playlists"): {"id": "PL1"}, ("GET", "/playlists"): {"items": []}})
    monkeypatch.setattr(ytmusic, "api", fake)
    monkeypatch.setattr(ytmusic, "access_token", lambda force_refresh=False: "tok")
    f = tmp_path / "u.json"
    f.write_text(json.dumps(["ytmusic:track:" + v for v in (A, B, C)]))
    ytmusic.cmd_create(Namespace(name="T", uris=str(f), key=None, description=""))
    assert fake.calls[0][3]["status"] == {"privacyStatus": "private"}
    inserts = [c[3]["snippet"]["resourceId"]["videoId"] for c in fake.calls if c[:2] == ("POST", "/playlistItems")]
    assert inserts == [A, B, C]
    assert "예상 할당량: 200" in capsys.readouterr().out


def test_add_stops_on_quota_and_saves_the_rest(home, monkeypatch, capsys, tmp_path):
    n = {"inserted": 0}

    def insert(p, b):
        if n["inserted"] == 1:
            spotify.die(ytmusic.QUOTA_MSG)
        n["inserted"] += 1

    monkeypatch.setattr(ytmusic, "api", FakeAPI({("POST", "/playlistItems"): insert}))
    with pytest.raises(SystemExit):
        ytmusic.add_videos("PL1", [A, B, C])
    err = capsys.readouterr().err
    assert "할당량" in err and "1/3곡" in err
    assert json.loads((spotify.WORK / "yt_remaining.json").read_text()) == ["ytmusic:track:" + v for v in (B, C)]


def items(*vids):
    return {"items": [{"id": f"i{n}", "snippet": {"resourceId": {"videoId": v}}} for n, v in enumerate(vids)]}


def test_replace_backs_up_refuses_changes_and_moves_only_needed(home, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(ytmusic, "find_playlist", lambda q, exact=False: {"id": "PL1", "name": "Mix"})
    fake = FakeAPI({("GET", "/playlistItems"): items(A, B, C)})
    monkeypatch.setattr(ytmusic, "api", fake)
    f = tmp_path / "u.json"
    f.write_text(json.dumps(["ytmusic:track:" + v for v in (A, B)]))
    with pytest.raises(SystemExit):
        ytmusic.cmd_replace(Namespace(playlist="Mix", uris=str(f), key=None))
    assert not [c for c in fake.calls if c[0] == "PUT"]
    assert list((home / "backups").glob("yt-PL1-*.json"))

    f.write_text(json.dumps(["ytmusic:track:" + v for v in (B, C, A)]))
    ytmusic.cmd_replace(Namespace(playlist="Mix", uris=str(f), key=None))
    puts = [c[3] for c in fake.calls if c[0] == "PUT"]
    assert [(p["id"], p["snippet"]["position"]) for p in puts] == [("i0", 2)]
    assert "추가한 날짜 유지" in capsys.readouterr().out


def test_api_quota_error_explains_reset(monkeypatch, capsys):
    monkeypatch.setattr(ytmusic, "access_token", lambda force_refresh=False: "tok")
    body = json.dumps({"error": {"errors": [{"reason": "quotaExceeded"}], "message": "quota"}}).encode()

    def boom(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, io.BytesIO(body))

    monkeypatch.setattr(ytmusic.urllib.request, "urlopen", boom)
    with pytest.raises(SystemExit):
        ytmusic.api("POST", "/playlistItems", {"part": "snippet"}, {})
    assert "태평양 시간 자정" in capsys.readouterr().err
    with pytest.raises(SystemExit):  # never sends the token outside the API
        ytmusic.api("GET", "https://evil.example/x")


def test_keybpm_accepts_youtube_tracks_with_text_lookup(tmp_path, monkeypatch):
    monkeypatch.setattr(keybpm, "CACHE", tmp_path / "cache.json")
    uri = "ytmusic:track:" + A
    assert keybpm.track_id(uri) == "yt:" + A
    tracks = tmp_path / "t.json"
    tracks.write_text(json.dumps([{"uri": uri, "name": "Time Slip", "artists": ["Bronze"]}]))
    out = tmp_path / "p.json"
    keybpm.main([str(tracks), "--pending", "--out", str(out)])
    [p] = json.loads(out.read_text(encoding="utf-8"))
    assert p["lookup_url"] == "https://whichkeybpm.com/search?q=Bronze%20Time%20Slip" and p["by"] == "text"
    res = tmp_path / "r.json"
    res.write_text(json.dumps([{"uri": uri, "key": "B minor", "bpm": 100}]))
    keybpm.main(["--put", str(res)])
    assert json.loads(keybpm.CACHE.read_text(encoding="utf-8"))["yt:" + A]["camelot"] == "10A"


def test_weak_spotify_results_go_back_to_the_browser(home):
    ytmusic.save_cache({
        ytmusic.qkey("A - Weak"): {"videoId": A, "name": "x", "artists": ["y"], "confidence": 0.3, "source": "spotify+search"},
        ytmusic.qkey("B - None"): {"missing": True, "source": "spotify+search"},
        ytmusic.qkey("C - Fine"): {"videoId": C, "name": "Fine", "artists": ["C"], "confidence": 1.0, "source": "spotify+search"},
        ytmusic.qkey("D - Gone"): {"missing": True}})  # the browser said no result: keep
    queries = ["A - Weak", "B - None", "C - Fine", "D - Gone"]
    assert [p["query"] for p in ytmusic.pending(queries)] == ["A - Weak", "B - None"]
    assert ytmusic.pending(queries, retry_weak=False) == []


def test_youtube_setup_also_saves_lastfm_key(home, monkeypatch):
    monkeypatch.setattr(spotify, "CONFIG_FILE", home / "config.json")
    monkeypatch.setattr(ytmusic, "cmd_doctor", lambda a: None)
    ytmusic.cmd_setup(Namespace(client_id="123-abc.apps.googleusercontent.com", client_secret="s",
                                lastfm_key="k", open=False))
    cfg = json.loads((home / "config.json").read_text(encoding="utf-8"))
    assert cfg["YT_CLIENT_ID"].endswith(".apps.googleusercontent.com") and cfg["LASTFM_API_KEY"] == "k"
    with pytest.raises(SystemExit):
        ytmusic.cmd_setup(Namespace(client_id="not-an-id", client_secret=None, lastfm_key=None, open=False))


def test_oauth_callback_ignores_wrong_state_and_returns_code(monkeypatch):
    import threading
    import urllib.request as ur
    seen = {}

    def browser(url):
        port, state = seen["port"], seen["state"]

        def hit():
            for st, expect in (("wrong", 404), (state, 200)):
                try:
                    code = ur.urlopen(f"http://127.0.0.1:{port}/callback?code=C0DE&state={st}", timeout=5).status
                except urllib.error.HTTPError as e:
                    code = e.code
                assert code == expect
        threading.Thread(target=hit, daemon=True).start()

    def make_url(port, state):
        seen.update(port=port, state=state)
        return "https://auth.example/?x"

    monkeypatch.setattr(spotify.webbrowser, "open", browser)
    result, port = spotify.oauth_callback(make_url, 0, "Test")
    assert result["code"] == "C0DE" and port == seen["port"] > 0


def test_urlopen_retries_connect_failures_only(monkeypatch):
    import urllib.error
    calls = []

    def flaky(req, timeout):
        calls.append(1)
        if len(calls) < 3:
            raise urllib.error.URLError(TimeoutError("timed out"))
        return "ok"
    monkeypatch.setattr(spotify.urllib.request, "urlopen", flaky)
    monkeypatch.setattr(spotify.time, "sleep", lambda s: None)
    assert spotify.urlopen("req") == "ok" and len(calls) == 3

    def http_error(req, timeout):
        calls.append(1)
        raise urllib.error.HTTPError("u", 400, "bad", {}, None)
    calls.clear()
    monkeypatch.setattr(spotify.urllib.request, "urlopen", http_error)
    with pytest.raises(urllib.error.HTTPError):
        spotify.urlopen("req")
    assert len(calls) == 1
