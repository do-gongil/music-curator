"""Track key / BPM / Camelot cache, filled by browser lookups on whichkeybpm.com.

Spotify's audio-features API is closed to new apps, so values come from Which Key & BPM
(free, Songstats catalog). This script never fetches the site itself: Claude opens each
`lookup_url` in a browser (Aside or Claude in Chrome), then hands the values back with --put.

Usage:
    python keybpm.py <tracks.json> --pending [--out pending.json]   # tracks not cached yet, with lookup_url
    python keybpm.py --put <results.json>                            # validate + merge lookups into the cache
    python keybpm.py <tracks.json> [--out keybpm.json]               # tracks joined with cached values
results.json: [{"uri", "key": "F# minor", "bpm": 133.9, "camelot"?, "time_signature"?, "matched"?}]
              or [{"uri", "missing": true}] when the site has no data for that track.
Cache: ~/.music-curator/keybpm_cache.json, keyed by Spotify track id or "yt:<videoId>".
Spotify tracks are looked up by their Spotify link (exact recording); YouTube Music tracks by "artist title" text.
"""
import argparse
import datetime
import json
import re
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spotify  # noqa: E402

CACHE = spotify.HOME / "keybpm_cache.json"
SEARCH = "https://whichkeybpm.com/search?q="
PITCH = {"C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4, "F": 5,
         "F#": 6, "Gb": 6, "G": 7, "G#": 8, "Ab": 8, "A": 9, "A#": 10, "Bb": 10, "B": 11}
KEY_RE = re.compile(r"^([A-G])([#b]?)\s*(major|minor|maj|min|m)?$", re.IGNORECASE)
ID_RE = re.compile(r"^spotify:track:([A-Za-z0-9]{22})$")
YT_RE = re.compile(r"^ytmusic:track:([A-Za-z0-9_-]{11})$")
BPM_RANGE = (40, 250)


def track_id(uri):
    """Cache key: Spotify track id, or "yt:<videoId>" for YouTube Music."""
    m = ID_RE.fullmatch(uri or "")
    if m:
        return m.group(1)
    m = YT_RE.fullmatch(uri or "")
    return "yt:" + m.group(1) if m else None


def lookup(track, tid):
    if tid.startswith("yt:"):  # no Spotify link: search by text, so the title must match too
        text = f"{(track.get('artists') or [''])[0]} {track.get('name', '')}".strip()
        return {"lookup_url": SEARCH + urllib.parse.quote(text, safe=""), "by": "text"}
    return {"lookup_url": SEARCH + urllib.parse.quote(f"https://open.spotify.com/track/{tid}", safe="")}


def normalize_key(text):
    """'f#m' / 'F♯ minor' / 'Bb Major' / 'E' -> 'F# minor' / 'Bb major' / 'E major'; None if unparseable."""
    s = (text or "").strip().replace("♯", "#").replace("♭", "b")
    m = KEY_RE.match(s)
    note = m and m.group(1).upper() + m.group(2).lower()
    if not m or note not in PITCH:
        return None
    mode = (m.group(3) or "major").lower()
    return f"{note} {'minor' if mode in ('minor', 'min', 'm') else 'major'}"


def camelot(key):
    """Camelot wheel code: major = (7*pc + 8) mod 12 'B', minor = (7*pc + 5) mod 12 'A' (0 -> 12)."""
    k = normalize_key(key)
    if not k:
        return None
    note, mode = k.split()
    n = (7 * PITCH[note] + (5 if mode == "minor" else 8)) % 12 or 12
    return f"{n}{'A' if mode == 'minor' else 'B'}"


def validate(row):
    """One lookup result -> cache entry. Raises ValueError on anything implausible."""
    if not track_id(row.get("uri")):
        raise ValueError(f"track uri가 아닙니다: {row.get('uri')!r}")
    if row.get("missing"):
        return {"missing": True, "checked": datetime.date.today().isoformat()}
    key = normalize_key(str(row.get("key", "")))
    if not key:
        raise ValueError(f"key를 해석할 수 없습니다: {row.get('key')!r}")
    try:
        bpm = round(float(row.get("bpm")), 1)
    except (TypeError, ValueError):
        raise ValueError(f"bpm이 숫자가 아닙니다: {row.get('bpm')!r}") from None
    if not BPM_RANGE[0] <= bpm <= BPM_RANGE[1]:
        raise ValueError(f"bpm 범위 밖: {bpm}")
    cam = camelot(key)
    if row.get("camelot") and str(row["camelot"]).strip().upper() != cam:
        raise ValueError(f"camelot {row['camelot']}이 key {key}({cam})와 맞지 않습니다")
    return {"key": key, "bpm": bpm, "camelot": cam, "time_signature": row.get("time_signature"),
            "matched": row.get("matched"), "source": "whichkeybpm"}


def load_cache():
    return json.loads(CACHE.read_text(encoding="utf-8-sig")) if CACHE.exists() else {}


def save_cache(cache):
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")


def read_json(path):
    return json.loads(Path(path).expanduser().read_text(encoding="utf-8-sig"))


def write_json(data, path, default):
    out = spotify.out_path(path, default)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("tracks", nargs="?")
    p.add_argument("--pending", action="store_true")
    p.add_argument("--put")
    p.add_argument("--out")
    a = p.parse_args(argv)
    cache = load_cache()

    if a.put:
        rows = read_json(a.put)
        try:  # all-or-nothing: one bad row means the lookup batch needs a second look
            entries = {track_id(r["uri"]): validate(r) for r in rows}
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            spotify.die(f"--put 거부 (캐시 변경 없음): {e}")
        save_cache({**cache, **entries})
        found = sum(1 for e in entries.values() if not e.get("missing"))
        print(f"캐시 저장: {found}곡 값 있음, {len(entries) - found}곡 데이터 없음 → {CACHE}")
        return

    if not a.tracks:
        p.error("tracks.json 또는 --put 이 필요합니다")
    tracks = [t for t in read_json(a.tracks) if track_id(t.get("uri"))]

    if a.pending:
        seen, pending = set(), []
        for t in tracks:
            tid = track_id(t["uri"])
            if tid in cache or tid in seen:
                continue
            seen.add(tid)
            pending.append({"uri": t["uri"], "name": t.get("name", ""), "artists": t.get("artists", []), **lookup(t, tid)})
        out = write_json(pending, a.out, spotify.WORK / "keybpm_pending.json")
        print(f"조회 필요 {len(pending)}곡 (캐시 {len(tracks) - len(pending)}곡) → {out.resolve()}")
        return

    rows = []
    for t in tracks:
        e = cache.get(track_id(t["uri"]), {})
        rows.append({"uri": t["uri"], "name": t.get("name", ""), "artists": t.get("artists", []),
                     "key": e.get("key"), "bpm": e.get("bpm"), "camelot": e.get("camelot")})
    out = write_json(rows, a.out, spotify.WORK / "keybpm.json")
    known = sum(1 for r in rows if r["camelot"])
    print(f"{len(rows)}곡 중 {known}곡 key/BPM 있음, 미조회·데이터 없음 {len(rows) - known}곡 → {out.resolve()}")


if __name__ == "__main__":
    main()
