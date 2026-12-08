"""Artist -> genre tags for the primary artist of each track.

Sources, first hit wins: Deezer public API (free, no key; most common album genres of the artist) ->
Last.fm (only if LASTFM_API_KEY works; Pro required since Dec 2026) -> YouTube topicDetails (YouTube tracks)
-> nothing (the AI fills `unclassified` artists with --set).

Usage:
    python tags.py <tracks.json> [--out tags.json]
    python tags.py --set "Artist=tag1,tag2" [--set ...]   # manual override (e.g. for unclassified)
Cache: ~/.music-curator/tags_cache.json (manual overrides win and are never refetched).
"""
import argparse
import difflib
import json
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spotify  # noqa: E402

CACHE = spotify.HOME / "tags_cache.json"
LASTFM = "https://ws.audioscrobbler.com/2.0/"
DEEZER = "https://api.deezer.com"
YT_PREFIX = "ytmusic:track:"
DEEZER_GAP = 0.12  # seconds between Deezer requests (about 8/s)
DEEZER_WORKERS = 4
REGION_ONLY = {"Asian Music", "African Music", "Brazilian Music", "Indian Music"}  # region, not a style
JUNK = {"seen live", "favorites", "favourites", "favorite", "favourite", "love", "awesome",
        "beautiful", "albums i own", "under 2000 listeners", "spotify", "my favorite", "cool"}
MIN_COUNT = 10
MAX_TAGS = 8


def clean_tags(raw, artist=""):
    a = artist.strip().lower()
    out = []
    for t in raw:
        name = t.get("name", "").strip().lower()
        if not name or name in JUNK or name == a or int(t.get("count", 0)) < MIN_COUNT or name in out:
            continue
        out.append(name)
    return out[:MAX_TAGS]


def lastfm_tags(artist, key):
    """Last.fm top tags, [] when none, None when the key can't be used (invalid, suspended, or
    error 33: since Dec 2026 Last.fm requires the key owner to have Pro)."""
    url = LASTFM + "?" + urllib.parse.urlencode({
        "method": "artist.gettoptags", "artist": artist, "api_key": key,
        "format": "json", "autocorrect": 1})
    try:
        with spotify.urlopen(url, timeout=20) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:  # Last.fm puts the error JSON in 4xx bodies too
        try:
            data = json.load(e)
        except (json.JSONDecodeError, ValueError):
            data = {"error": e.code, "message": ""}
    except (urllib.error.URLError, json.JSONDecodeError, TimeoutError) as e:
        # never print the URL: it contains the api key
        print(f"WARN: Last.fm 조회 실패 ({artist}): {type(e).__name__}", file=sys.stderr)
        return []
    if "error" in data:  # 6 = artist not found
        if data["error"] in (10, 26, 33, 403):
            print(f"WARN: Last.fm 키를 쓸 수 없습니다 ({data['error']} {data.get('message', '')[:60]}) "
                  "— 이번 실행은 Deezer로 조회합니다.", file=sys.stderr)
            return None
        return []
    return clean_tags(data.get("toptags", {}).get("tag", []), artist)


_PACE = threading.Lock()
_last_call = [0.0]


def _get_json(url):
    with _PACE:  # ponytail: one global pace for all workers; Deezer allows 50 req / 5 s
        wait = _last_call[0] + DEEZER_GAP - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.monotonic()
    with spotify.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=20) as r:
        return json.load(r)


_GENRES = {}


def deezer_genres():
    """Deezer top-level genre id -> name (one call per run)."""
    if not _GENRES:
        _GENRES.update({g["id"]: g["name"] for g in _get_json(DEEZER + "/genre").get("data", []) if g.get("id")})
    return _GENRES


def deezer_tags(artist):
    """Most common album genres of the Deezer artist with this name (public API, no key).
    Track search is region-filtered (from Korea it returns covers), artist search is not. Same-name
    artists: take one only when it has 5x the fans of the next, else [] and the AI fills it in."""
    try:
        found = _get_json(DEEZER + "/search/artist?" + urllib.parse.urlencode({"q": artist, "limit": 5}))
        same = sorted((c for c in found.get("data") or []
                       if difflib.SequenceMatcher(None, artist.casefold(), str(c.get("name", "")).casefold()).ratio() >= 0.9),
                      key=lambda c: -int(c.get("nb_fan") or 0))
        if not same or (len(same) > 1 and int(same[0].get("nb_fan") or 0) < 5 * int(same[1].get("nb_fan") or 0)):
            return []
        albums = _get_json(f"{DEEZER}/artist/{int(same[0]['id'])}/albums?limit=25").get("data") or []
        names = deezer_genres()
        counts = Counter(names[g] for g in (al.get("genre_id") for al in albums) if g in names)
        return [n.lower() for n, _ in counts.most_common() if n not in REGION_ONLY][:MAX_TAGS]
    except (urllib.error.URLError, json.JSONDecodeError, TimeoutError, KeyError, TypeError, ValueError) as e:
        print(f"WARN: Deezer 조회 실패 ({artist}): {type(e).__name__}", file=sys.stderr)
        return []


def topic_tags(urls):
    """YouTube topicCategories (Wikipedia URLs) -> tags: ".../Hip_hop_music" -> "hip hop"."""
    names = [urllib.parse.unquote(u.rsplit("/", 1)[-1]).replace("_", " ").strip().lower() for u in urls]
    names = [n.removesuffix(" music") for n in names if n and n != "music" and not n.startswith("music of")]
    return sorted(dict.fromkeys(names), key=lambda n: n == "pop")[:MAX_TAGS]  # pop is on nearly all: last


def youtube_tags(video_ids):
    """videoId -> tags from YouTube topicDetails (1 quota per 50 videos). {} when not logged in."""
    import ytmusic
    if not ytmusic.TOKEN_FILE.exists():
        return {}
    out = {}
    try:
        for part in spotify.chunks(list(dict.fromkeys(video_ids)), 50):
            for v in ytmusic.api("GET", "/videos", {"part": "topicDetails", "id": ",".join(part)}).get("items", []):
                out[v["id"]] = topic_tags((v.get("topicDetails") or {}).get("topicCategories", []))
    except (SystemExit, urllib.error.URLError) as e:  # ytmusic.api die()s on quota/login errors
        print(f"WARN: YouTube topicDetails 조회 실패: {e}", file=sys.stderr)
    return out


def load_cache():
    return json.loads(CACHE.read_text(encoding="utf-8-sig")) if CACHE.exists() else {}


def save_cache(cache):
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):  # absent when output is captured (MCP server)
            s.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("tracks", nargs="?")
    p.add_argument("--out")
    p.add_argument("--set", action="append", default=[], help='"Artist=tag1,tag2"')
    a = p.parse_args(argv)
    cache = load_cache()

    for item in a.set:
        artist, _, tags = item.partition("=")
        cache[artist.strip().lower()] = {"tags": [x.strip().lower() for x in tags.split(",") if x.strip()], "manual": True}
    if a.set:
        save_cache(cache)
        print(f"수동 태그 {len(a.set)}개 저장")
        if not a.tracks:
            return

    if not a.tracks:
        p.error("tracks.json 또는 --set 이 필요합니다")
    tracks = json.loads(Path(a.tracks).expanduser().read_text(encoding="utf-8-sig"))
    artists = {}  # key -> (display name, YouTube videoId or None)
    for t in tracks:
        if t.get("artists"):
            uri = t.get("uri") or ""
            vid = uri.removeprefix(YT_PREFIX) if uri.startswith(YT_PREFIX) else None
            artists.setdefault(t["artists"][0].strip().lower(), (t["artists"][0], vid))

    todo = [k for k in artists if not (k in cache and (cache[k]["tags"] or cache[k].get("manual")))]  # empty: retry
    found = {}  # key -> (tags, source)
    # Deezer answers slowly from some regions (~0.5 s each); workers overlap the waiting, _get_json keeps the pace
    with ThreadPoolExecutor(max_workers=DEEZER_WORKERS) as pool:
        for k, tags in zip(todo, pool.map(lambda k: deezer_tags(artists[k][0]), todo)):
            found[k] = (tags, "deezer" if tags else "empty")
    key = spotify.setting("LASTFM_API_KEY")  # optional: only fills artists Deezer couldn't place
    for k in [k for k in todo if not found[k][0]]:
        if not key:
            break
        tags = lastfm_tags(artists[k][0], key)
        if tags is None:
            key = None  # unusable key (e.g. not Pro): stop asking Last.fm for the rest of the run
        elif tags:
            found[k] = (tags, "lastfm")
        time.sleep(0.2)  # Last.fm asks for <= 5 req/s
    for k in todo:
        tags, src = found[k]
        cache[k] = {"tags": tags, "source": src}
    save_cache(cache)
    yt = {k: artists[k][1] for k in todo if not cache[k]["tags"] and artists[k][1]}
    topics = youtube_tags(list(yt.values())) if yt else {}
    for k, vid in yt.items():
        if topics.get(vid):
            cache[k] = {"tags": topics[vid], "source": "youtube"}
    save_cache(cache)
    stats = {"cache": len(artists) - len(todo)}
    for k in todo:
        stats[cache[k]["source"]] = stats.get(cache[k]["source"], 0) + 1

    result = {k: cache[k]["tags"] for k in artists}
    out = spotify.out_path(a.out, spotify.WORK / "tags.json")
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"아티스트 {len(artists)}명: {stats} → {out.resolve()}")


if __name__ == "__main__":
    main()
