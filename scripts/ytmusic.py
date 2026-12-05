"""YouTube Music through the official YouTube Data API v3 (stdlib only). Same commands as spotify.py.

Commands (outputs land in ~/.music-curator/work unless --out is given):
  setup [--client-id] [--client-secret] [--open]   save the Google OAuth desktop client, then doctor
  doctor | login | playlists | platform [spotify|ytmusic]
  items <playlist>... [--out f]                    tracks (name, unique substring, id, or "liked")
  search <"Artist - Title">... [--file f]          matches from the personal cache (uri null = not looked up)
  search ... --pending                             uncached queries, each with a youtube.com lookup_url for a browser
  search --put results.json                        [{query, videoId}] or [{query, missing: true}]; checked with videos.list
  search ... --via-spotify                         verify on Spotify first, then YouTube search.list (100 quota each)
  create <name> <uris.json> [--key k] [--description d]
  add <playlist> <uris.json> [--key k]
  replace <playlist> <uris.json> [--key k]         reorder only (auto backup first); moves only what has to move
  backup <playlist>
Track uri: ytmusic:track:<videoId>. Daily quota 10,000: create 50, each added or moved track 50, search.list 100.
Never touches music.youtube.com internals, cookies or unofficial APIs; song lookups go through the user's browser.
"""
import argparse
import bisect
import datetime
import json
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spotify  # noqa: E402  (shared helpers: config, OAuth callback, playlist matching, confidence)

die = spotify.die
CLI = f'python "{Path(__file__).resolve()}"'  # cli.py sets "music-curator yt"
API = "https://www.googleapis.com/youtube/v3"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/youtube"
TOKEN_FILE = spotify.HOME / "yt_token.json"
CACHE = spotify.HOME / "yt_cache.json"
PREFIX = "ytmusic:track:"
VID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
RESULTS = "https://www.youtube.com/results?search_query="
COST = {"insert": 50, "update": 50, "search": 100}
QUOTA_MSG = ("YouTube API 하루 할당량(10,000)을 다 썼습니다. 태평양 시간 자정"
             "(한국 시간 오후 4시, 겨울 오후 5시)에 초기화됩니다.")


# ---------- pure helpers (unit-tested) ----------

def video_id(uri):
    rest = uri[len(PREFIX):] if isinstance(uri, str) and uri.startswith(PREFIX) else ""
    return rest if VID_RE.fullmatch(rest) else None


def artist_of(channel):
    """'Bronze - Topic' -> 'Bronze', 'TaylorSwiftVEVO' -> 'TaylorSwift'."""
    c = re.sub(r"\s+-\s+Topic$", "", (channel or "").strip())
    return re.sub(r"VEVO$", "", c).strip() or c


VIDEO_TAG = re.compile(r"\s*[\[(【](?:official|mv|m/v|lyrics?|audio|video|visuali[sz]er|music video)[^\])】]*[\])】]", re.I)


def make_track(vid, title, channel, playlist, **extra):
    """Topic uploads are 'title' by '<artist> - Topic'; other uploads are often
    '[MV] Artist (Alias), Other - Title (Official Music Video)' -> ["Artist", "Other"], "Title"."""
    title, channel = (unicodedata.normalize("NFC", x or "") for x in (title, channel))  # API sends NFD Hangul
    if not channel.endswith(" - Topic") and " - " in title:
        artist, title = (x.strip() for x in VIDEO_TAG.sub("", title).split(" - ", 1))
        artists = [re.sub(r"\s*\([^)]*\)", "", a).strip() for a in re.split(r",\s*|\s+&\s+|\s+[xX]\s+", artist)]
    else:
        artists = [artist_of(channel)]
    return {"uri": PREFIX + vid, "name": title, "artists": [a for a in artists if a], "playlist": playlist, **extra}


def track_from_item(item, playlist_name):
    sn = item.get("snippet") or {}
    vid = (sn.get("resourceId") or {}).get("videoId")
    if not vid or not sn.get("videoOwnerChannelTitle"):  # deleted / private videos have no owner
        return None
    return make_track(vid, sn.get("title"), sn["videoOwnerChannelTitle"], playlist_name,
                      added_at=sn.get("publishedAt"))


def qkey(query):
    return " ".join(query.casefold().split())


def lookup_url(query):
    artist, title = spotify.parse_query(query)
    return RESULTS + urllib.parse.quote_plus(f"{artist} {title}".strip())


def confidence(query, name, artists):
    artist, title = spotify.parse_query(query)
    return spotify.match_confidence(artist, title, {"name": name, "artists": [{"name": a} for a in artists]})


def lis(seq):
    """Longest strictly increasing subsequence (values)."""
    tails_v, tails_i, prev = [], [], [None] * len(seq)
    for i, x in enumerate(seq):
        k = bisect.bisect_left(tails_v, x)
        prev[i] = tails_i[k - 1] if k else None
        if k == len(tails_v):
            tails_v.append(x)
            tails_i.append(i)
        else:
            tails_v[k], tails_i[k] = x, i
    out, i = [], tails_i[-1] if tails_i else None
    while i is not None:
        out.append(seq[i])
        i = prev[i]
    return out[::-1]


def plan_moves(have, want):
    """have: [(playlistItem id, videoId)] in playlist order; want: [videoId], same multiset.
    Returns [(item id, videoId, position)] for playlistItems.update, moving only songs outside the longest
    run that is already in order (each move costs 50 quota)."""
    free = {}
    for idx, (_, vid) in enumerate(have):
        free.setdefault(vid, []).append(idx)
    seq = [free[v].pop(0) for v in want]  # original index for each wanted slot
    keep = set(lis(seq))
    cur, moves = list(range(len(have))), []
    for i, orig in enumerate(seq):
        if orig in keep:
            continue
        cur.remove(orig)
        pos = cur.index(seq[i - 1]) + 1 if i else 0
        cur.insert(pos, orig)
        moves.append((have[orig][0], have[orig][1], pos))
    if cur != seq:
        raise AssertionError("reorder plan does not reach the wanted order")
    return moves


# ---------- auth ----------

def valid_client_id(cid):
    return bool(re.fullmatch(r"[\w-]+\.apps\.googleusercontent\.com", cid or ""))


def client():
    cid, secret = spotify.setting("YT_CLIENT_ID"), spotify.setting("YT_CLIENT_SECRET")
    if not (valid_client_id(cid) and secret):
        die(f"YouTube OAuth 클라이언트(YT_CLIENT_ID/SECRET)가 없습니다. 설정: {CLI} setup")
    return cid, secret


def _post_token(form):
    req = urllib.request.Request(TOKEN_URL, data=urllib.parse.urlencode(form).encode(),
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with spotify.urlopen(req) as r:
            tok = json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        if "invalid_grant" in body:
            die("Google 로그인이 만료/취소됐습니다 (OAuth 앱이 '테스트' 상태면 7일마다 만료). "
                f"`{CLI} login`을 다시 실행하세요.")
        try:
            err = json.loads(body)
            body = f"{err.get('error')}: {err.get('error_description', '')}"
        except json.JSONDecodeError:
            body = body[:200]
        die(f"Google 토큰 요청 실패 {e.code}: {body}")
    tok["expires_at"] = int(time.time()) + int(tok.get("expires_in", 3600)) - 60
    return tok


def login():
    cid, secret = client()
    verifier, challenge = spotify.pkce()

    def redirect(port):
        return f"http://127.0.0.1:{port}/callback"

    result, port = spotify.oauth_callback(lambda port, state: AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": cid, "response_type": "code", "redirect_uri": redirect(port), "scope": SCOPE,
        "code_challenge_method": "S256", "code_challenge": challenge, "state": state,
        "access_type": "offline", "prompt": "consent",
    }), 0, "Google(YouTube)")
    tok = _post_token({"grant_type": "authorization_code", "code": result["code"], "redirect_uri": redirect(port),
                       "client_id": cid, "client_secret": secret, "code_verifier": verifier})
    tok["logged_in_at"] = int(time.time())
    spotify._save_token(tok, TOKEN_FILE)
    print(f"로그인 완료: {channel_title()}")


def access_token(force_refresh=False):
    if not TOKEN_FILE.exists():
        die(f"YouTube 로그인이 필요합니다: {CLI} login")
    tok = json.loads(TOKEN_FILE.read_text(encoding="utf-8-sig"))
    if "refresh_token" not in tok:
        die(f"YouTube 토큰에 refresh token이 없습니다. `{CLI} login`을 다시 실행하세요.")
    if force_refresh or time.time() >= tok.get("expires_at", 0):
        cid, secret = client()
        new = _post_token({"grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
                           "client_id": cid, "client_secret": secret})
        tok = {**tok, **new}
        spotify._save_token(tok, TOKEN_FILE)
    return tok["access_token"]


def _reason(body):
    try:
        err = json.loads(body).get("error", {})
        return (err.get("errors") or [{}])[0].get("reason", ""), err.get("message", "")
    except (json.JSONDecodeError, AttributeError):
        return "", body[:200]


def api(method, path, params=None, body=None, _retry=True):
    if not path.startswith("/"):
        die("YouTube API 경로만 호출합니다.")  # the token never goes anywhere else
    url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {access_token()}", "Content-Type": "application/json"})
    try:
        with spotify.urlopen(req) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        reason, msg = _reason(e.read().decode(errors="replace"))
        if e.code == 401 and _retry:
            access_token(force_refresh=True)
            return api(method, path, params, body, _retry=False)
        if reason in ("quotaExceeded", "dailyLimitExceeded"):
            die(QUOTA_MSG)
        if (e.code in (409, 503) or reason == "rateLimitExceeded") and _retry:  # known transient insert errors
            time.sleep(2)
            return api(method, path, params, body, _retry=False)
        if reason == "manualSortRequired":
            die("이 플레이리스트는 자동 정렬 상태라 순서를 바꿀 수 없습니다. YouTube에서 정렬을 '수동'으로 바꾼 뒤 다시 실행하세요.")
        raise urllib.error.HTTPError(e.url, e.code, f"{reason} {msg}".strip(), e.headers, None) from None


def paged(path, params):
    params = {**params, "maxResults": 50}
    while True:
        page = api("GET", path, params)
        yield from page.get("items", [])
        if not page.get("nextPageToken"):
            return
        params = {**params, "pageToken": page["nextPageToken"]}


def channel_title():
    items = api("GET", "/channels", {"part": "snippet", "mine": "true"}).get("items") or [{}]
    return (items[0].get("snippet") or {}).get("title", "(채널 없음)")


# ---------- reading ----------

def fetch_playlists():
    out = [{"id": p["id"], "name": p["snippet"]["title"], "owner": "me",
            "total": (p.get("contentDetails") or {}).get("itemCount"), "readable": True}
           for p in paged("/playlists", {"part": "snippet,contentDetails", "mine": "true"})]
    spotify.WORK.mkdir(parents=True, exist_ok=True)
    (spotify.WORK / "yt_playlists.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def find_playlist(query, exact=False):
    if exact:  # destructive commands: fresh list, exact name or id only
        return spotify.resolve_playlist(query, fetch_playlists(), exact=True)
    f = spotify.WORK / "yt_playlists.json"
    try:
        return spotify.resolve_playlist(query, json.loads(f.read_text(encoding="utf-8")) if f.exists() else [])
    except SystemExit:
        return spotify.resolve_playlist(query, fetch_playlists())  # cache may be stale


def playlist_items(playlist_id):
    return list(paged("/playlistItems", {"part": "snippet", "playlistId": playlist_id}))


def read_tracks(query):
    if query.casefold() == "liked":  # liked videos in the Music category = liked songs
        return [make_track(v["id"], v["snippet"]["title"], v["snippet"].get("channelTitle"), "Liked")
                for v in paged("/videos", {"part": "snippet", "myRating": "like"})
                if v.get("snippet", {}).get("categoryId") == "10"]
    p = find_playlist(query)
    return [x for it in playlist_items(p["id"]) if (x := track_from_item(it, p["name"]))]


def cmd_playlists(a):
    for p in fetch_playlists():
        print(f"{p['total'] if p['total'] is not None else '?':>5}  {p['name']}  [{p['id']}]")


def cmd_items(a):
    tracks = []
    for q in a.playlists:
        got = read_tracks(q)
        print(f"{q}: {len(got)}곡")
        tracks += got
    out = spotify.out_path(a.out, spotify.WORK / "tracks.json")
    out.write_text(json.dumps(tracks, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"총 {len(tracks)}곡 → {out.resolve()}")


# ---------- search (personal cache, filled by the browser or the Spotify path) ----------

def load_cache():
    return json.loads(CACHE.read_text(encoding="utf-8-sig")) if CACHE.exists() else {}


def save_cache(cache):
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")


def row(query, entry):
    if entry and entry.get("videoId"):
        return {"query": query, "uri": PREFIX + entry["videoId"], "name": entry["name"],
                "artists": entry["artists"], "confidence": entry["confidence"], "source": entry.get("source")}
    return {"query": query, "uri": None, "confidence": 0, **({"missing": True} if entry else {"pending": True})}


def search_one(query):
    return row(query, load_cache().get(qkey(query)))


def cached(queries):
    cache = load_cache()
    return [row(q, cache.get(qkey(q))) for q in queries]


def weak(entry):
    """A via-Spotify result worth a second look in the browser (no hit or a poor one)."""
    return entry.get("source") == "spotify+search" and (entry.get("missing") or entry.get("confidence", 0) < 0.6)


def pending(queries, retry_weak=True):
    cache, seen, out = load_cache(), set(), []
    for q in queries:
        k = qkey(q)
        if (k in cache and not (retry_weak and weak(cache[k]))) or k in seen or not k:
            continue
        seen.add(k)
        out.append({"query": q, "lookup_url": lookup_url(q)})
    return out


def videos(ids):
    """videoId -> snippet for the ones that exist (1 quota per 50)."""
    found = {}
    for part in spotify.chunks(list(dict.fromkeys(ids)), 50):
        for v in api("GET", "/videos", {"part": "snippet", "id": ",".join(part)}).get("items", []):
            found[v["id"]] = v["snippet"]
    return found


def put(rows):
    """Validate browser results and cache them. All-or-nothing: one bad row and nothing is saved."""
    try:
        for r in rows:
            if not (isinstance(r, dict) and isinstance(r.get("query"), str) and qkey(r["query"])):
                raise ValueError(f"query가 없습니다: {r!r}")
            if not r.get("missing") and not VID_RE.fullmatch(str(r.get("videoId", ""))):
                raise ValueError(f"videoId 형식이 아닙니다: {r.get('videoId')!r}")
    except ValueError as e:
        die(f"--put 거부 (캐시 변경 없음): {e}")
    found = videos([r["videoId"] for r in rows if not r.get("missing")])
    gone = [r["videoId"] for r in rows if not r.get("missing") and r["videoId"] not in found]
    if gone:
        die(f"--put 거부 (캐시 변경 없음): 없거나 비공개인 영상 {gone[:5]}")
    today, entries = datetime.date.today().isoformat(), {}
    for r in rows:
        if r.get("missing"):
            entries[qkey(r["query"])] = {"missing": True, "checked": today}
            continue
        t = make_track(r["videoId"], found[r["videoId"]].get("title"), found[r["videoId"]].get("channelTitle"), "")
        entries[qkey(r["query"])] = {"videoId": r["videoId"], "name": t["name"], "artists": t["artists"],
                                     "confidence": confidence(r["query"], t["name"], t["artists"]),
                                     "source": "browser", "checked": today}
    save_cache({**load_cache(), **entries})
    return [row(r["query"], entries[qkey(r["query"])]) for r in rows]


def spotify_ready():
    return spotify.valid_client_id(spotify.setting("SPOTIFY_CLIENT_ID")) and spotify.TOKEN_FILE.exists()


def via_spotify(queries, threshold=0.8):
    """Uncached queries: confirm the song on Spotify (free), then one YouTube search.list (100 quota) per confirmed song."""
    if not spotify_ready():
        die("Spotify가 설정/로그인되어 있지 않습니다. 브라우저 검색(--pending → --put)을 쓰세요.")
    todo = [p["query"] for p in pending(queries, retry_weak=False)]
    if todo:
        print(f"YouTube 검색 최대 {len(todo)}회 × {COST['search']} = {len(todo) * COST['search']} 할당량 (하루 10,000)")
    cache, today, skipped = load_cache(), datetime.date.today().isoformat(), {}
    for q in todo:
        s = spotify.search_one(q)
        if not s["uri"] or s["confidence"] < threshold:
            skipped[qkey(q)] = s["confidence"]
            continue
        artist, title = s["artists"][0], s["name"]
        items = api("GET", "/search", {"part": "snippet", "q": f"{artist} {title}", "type": "video",
                                       "videoCategoryId": "10", "maxResults": 5}).get("items", [])
        best, best_score = None, 0
        for it in items:
            sn = it.get("snippet", {})
            t = make_track(it["id"]["videoId"], sn.get("title"), sn.get("channelTitle"), "")
            score = confidence(f"{artist} - {title}", t["name"], t["artists"])
            score += 0.05 if sn.get("channelTitle", "").endswith(" - Topic") else 0  # prefer the audio track
            if score > best_score:
                best, best_score = t, score
        cache[qkey(q)] = ({"videoId": video_id(best["uri"]), "name": best["name"], "artists": best["artists"],
                           "confidence": confidence(q, best["name"], best["artists"]),
                           "source": "spotify+search", "checked": today}
                          if best else {"missing": True, "source": "spotify+search", "checked": today})
        save_cache(cache)  # every hit costs quota: keep it even if a later one fails
    out = [row(q, cache.get(qkey(q))) for q in queries]
    for r in out:
        if qkey(r["query"]) in skipped:
            r.pop("pending", None)
            r["spotify_confidence"] = skipped[qkey(r["query"])]
    return out


def cmd_search(a):
    queries = list(a.queries)
    if a.file:
        queries += [x.strip() for x in Path(a.file).expanduser().read_text(encoding="utf-8-sig").splitlines() if x.strip()]
    if a.put:
        result = put(json.loads(Path(a.put).expanduser().read_text(encoding="utf-8-sig")))
    elif a.pending:
        result = pending(queries)
        out = spotify.out_path(a.out, spotify.WORK / "yt_pending.json")
        out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"브라우저 검색 필요 {len(result)}곡 (캐시 {len(queries) - len(result)}곡) → {out.resolve()}")
        return
    else:
        result = via_spotify(queries) if a.via_spotify else cached(queries)
    out = spotify.out_path(a.out, spotify.WORK / "search.json")
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    for r in result:
        found = f"{', '.join(r.get('artists', []))} - {r.get('name')}" if r["uri"] else \
            ("(미조회)" if r.get("pending") else "(없음)")
        print(f"{r['confidence']:.2f}  {r['query']}  →  {found}")
    if any(r.get("pending") for r in result):
        print("미조회 곡: --pending으로 브라우저 검색 목록을 만들거나, Spotify가 있으면 --via-spotify")
    print(f"→ {out.resolve()}")


# ---------- writing ----------

def load_ids(path, key=None):
    uris = spotify.load_uris(path, key, prefix=PREFIX)
    bad = [u for u in uris if not video_id(u)]
    if bad:
        die(f"ytmusic track uri가 아닌 값이 있습니다: {bad[:3]}")
    return [video_id(u) for u in uris]


def add_videos(playlist_id, ids):
    for i, vid in enumerate(ids):
        try:
            api("POST", "/playlistItems", {"part": "snippet"},
                {"snippet": {"playlistId": playlist_id, "resourceId": {"kind": "youtube#video", "videoId": vid}}})
        except (SystemExit, urllib.error.HTTPError):
            rest = spotify.out_path(None, spotify.WORK / "yt_remaining.json")
            rest.write_text(json.dumps([PREFIX + v for v in ids[i:]]), encoding="utf-8")
            print(f"ERROR: {i}/{len(ids)}곡 추가 후 중단. 이어서: {CLI} add \"{playlist_id}\" \"{rest}\"", file=sys.stderr)
            raise


def cmd_create(a):
    ids = load_ids(a.uris, a.key)
    access_token()  # fail on login before printing estimates
    print(f"예상 할당량: {COST['insert'] * (len(ids) + 1)} (하루 10,000)")
    p = api("POST", "/playlists", {"part": "snippet,status"},
            {"snippet": {"title": a.name, "description": a.description or ""}, "status": {"privacyStatus": "private"}})
    link = f"https://www.youtube.com/playlist?list={p['id']}"
    print(f"플레이리스트 생성(비공개): {a.name} {link}")
    add_videos(p["id"], ids)
    fetch_playlists()
    print(f"생성: {a.name} ({len(ids)}곡) {link}")


def cmd_add(a):
    p = find_playlist(a.playlist)
    ids = load_ids(a.uris, a.key)
    print(f"예상 할당량: {COST['insert'] * len(ids)} (하루 10,000)")
    add_videos(p["id"], ids)
    print(f"추가: {p['name']} +{len(ids)}곡")


def backup(p):
    items = playlist_items(p["id"])
    have = [(it["id"], (it.get("snippet", {}).get("resourceId") or {}).get("videoId")) for it in items]
    d = spotify.HOME / "backups"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"yt-{p['id']}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    f.write_text(json.dumps({"playlist_id": p["id"], "name": p["name"], "uris": [PREFIX + v for _, v in have]},
                            ensure_ascii=False), encoding="utf-8")
    return f, have


def cmd_backup(a):
    f, have = backup(find_playlist(a.playlist))
    print(f"백업: {len(have)}곡 → {f}")


def cmd_replace(a):
    p = find_playlist(a.playlist, exact=True)
    want = load_ids(a.uris, a.key)
    f, have = backup(p)
    if sorted(v for _, v in have) != sorted(want):
        die(f"새 목록이 기존 곡 구성과 다릅니다 (기존 {len(have)}, 새 {len(want)}; 삭제·비공개 영상 포함). "
            f"YouTube에서는 순서 변경만 지원합니다. 백업: {f}")
    moves = plan_moves(have, want)
    print(f"이동 {len(moves)}곡, 예상 할당량: {COST['update'] * len(moves)} (하루 10,000)")
    restore = f'{CLI} replace "{p["id"]}" "{f}" --key uris'
    for n, (item_id, vid, pos) in enumerate(moves):
        try:
            api("PUT", "/playlistItems", {"part": "snippet"}, {"id": item_id, "snippet": {
                "playlistId": p["id"], "resourceId": {"kind": "youtube#video", "videoId": vid}, "position": pos}})
        except (SystemExit, urllib.error.HTTPError):
            print(f"ERROR: {n}/{len(moves)}곡 이동 후 중단. 되돌리기: {restore}", file=sys.stderr)
            raise
    print(f"재정렬: {p['name']} {len(want)}곡 중 {len(moves)}곡 이동, 추가한 날짜 유지 (백업 {f}; 되돌리기: {restore})")


# ---------- setup / doctor ----------

def cmd_setup(a):
    print("1) https://console.cloud.google.com → 새 프로젝트 만들기")
    print("2) API 및 서비스 → 라이브러리 → 'YouTube Data API v3' 사용 설정")
    print("3) Google 인증 플랫폼(OAuth 동의 화면) → 대상: 외부, 테스트 사용자에 본인 Google 계정 추가")
    print("   (테스트 상태에서는 로그인이 7일마다 만료됩니다. 만료되면 login만 다시 하면 됩니다.)")
    print("4) 클라이언트 → 클라이언트 만들기 → 유형 '데스크톱 앱' → Client ID와 Client secret 복사")
    if a.open:
        webbrowser.open("https://console.cloud.google.com/apis/library/youtube.googleapis.com")
    print("5) (선택) Last.fm API key: Last.fm Pro 구독자만. 없으면 장르는 Deezer와 YouTube 주제 정보로 조회합니다.")
    cid, secret, key = a.client_id, a.client_secret, a.lastfm_key
    if not (cid or secret or key) and sys.stdin.isatty():
        cid = spotify.ask(f"Client ID [{spotify.setting('YT_CLIENT_ID') or '없음'}]: ")
        secret = spotify.ask("Client secret (입력 숨김, 엔터=유지): ", secret=True)
        if not spotify.setting("LASTFM_API_KEY"):
            key = spotify.ask("Last.fm API key (선택·Pro 전용, 입력 숨김, 엔터=건너뛰기): ", secret=True)
    if cid and not valid_client_id(cid):
        die("Client ID 형식이 아닙니다 (….apps.googleusercontent.com). 클라이언트 화면에서 복사하세요.")
    spotify.save_config({"YT_CLIENT_ID": cid or spotify.setting("YT_CLIENT_ID"),
                         "YT_CLIENT_SECRET": secret or spotify.setting("YT_CLIENT_SECRET"),
                         "LASTFM_API_KEY": key or spotify.setting("LASTFM_API_KEY")})  # env-only -> config
    print(f"저장: {spotify.CONFIG_FILE}")
    cmd_doctor(a)


def cmd_doctor(a):
    ok = True

    def check(passed, msg, fix=""):
        nonlocal ok
        ok = ok and passed
        print(("[OK]   " if passed else "[FAIL] ") + msg + ("" if passed or not fix else f"\n       → {fix}"))

    check(valid_client_id(spotify.setting("YT_CLIENT_ID")) and bool(spotify.setting("YT_CLIENT_SECRET")),
          "YouTube OAuth 클라이언트", f"{CLI} setup")
    check(*spotify.lastfm_check())
    if not TOKEN_FILE.exists():
        check(False, "YouTube 로그인", f"{CLI} login")
    else:
        try:
            check(True, f"YouTube 로그인 ({channel_title()})")
            age = (time.time() - json.loads(TOKEN_FILE.read_text(encoding="utf-8-sig")).get("logged_in_at", time.time())) / 86400
            if age >= 6:
                print(f"[INFO] 로그인 {int(age)}일째: OAuth 앱이 '테스트' 상태면 7일째 만료됩니다.")
        except SystemExit:  # refresh failed; die() already printed why
            check(False, "YouTube 로그인 만료", f"{CLI} login")
        except urllib.error.HTTPError as e:
            check(False, f"YouTube API {e.code} {e.msg}",
                  "Google Cloud에서 YouTube Data API v3 사용 설정, 테스트 사용자에 본인 계정 등록 확인")
    print("준비 완료" if ok else "위 [FAIL] 항목을 해결하세요")
    if not ok:
        raise SystemExit(1)


def cmd_platform(a):
    if a.name:
        spotify.save_config({"PLATFORM": a.name})
    print(spotify.setting("PLATFORM", "spotify"))


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("login").set_defaults(fn=lambda a: login())
    s = sub.add_parser("setup"); s.add_argument("--client-id"); s.add_argument("--client-secret"); s.add_argument("--lastfm-key")
    s.add_argument("--open", action="store_true"); s.set_defaults(fn=cmd_setup)
    sub.add_parser("doctor").set_defaults(fn=cmd_doctor)
    s = sub.add_parser("platform", help="기본 플랫폼 보기/설정"); s.add_argument("name", nargs="?", choices=["spotify", "ytmusic"])
    s.set_defaults(fn=cmd_platform)
    sub.add_parser("playlists").set_defaults(fn=cmd_playlists)
    s = sub.add_parser("items"); s.add_argument("playlists", nargs="+"); s.add_argument("--out"); s.set_defaults(fn=cmd_items)
    s = sub.add_parser("search"); s.add_argument("queries", nargs="*"); s.add_argument("--file"); s.add_argument("--out")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--pending", action="store_true"); g.add_argument("--put"); g.add_argument("--via-spotify", action="store_true")
    s.set_defaults(fn=cmd_search)
    s = sub.add_parser("create"); s.add_argument("name"); s.add_argument("uris"); s.add_argument("--key"); s.add_argument("--description"); s.set_defaults(fn=cmd_create)
    s = sub.add_parser("add"); s.add_argument("playlist"); s.add_argument("uris"); s.add_argument("--key"); s.set_defaults(fn=cmd_add)
    s = sub.add_parser("replace"); s.add_argument("playlist"); s.add_argument("uris"); s.add_argument("--key"); s.set_defaults(fn=cmd_replace)
    s = sub.add_parser("backup"); s.add_argument("playlist"); s.set_defaults(fn=cmd_backup)
    a = p.parse_args(argv)
    try:
        a.fn(a)
    except urllib.error.HTTPError as e:
        die(f"YouTube API {e.code}: {e.msg}")


if __name__ == "__main__":
    main()
