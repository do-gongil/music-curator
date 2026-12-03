# music-curator

![Python](https://img.shields.io/badge/Python-3776AB?style=flat-square&logo=python&logoColor=white)
![Spotify](https://img.shields.io/badge/Spotify%20Web%20API-1DB954?style=flat-square&logo=spotify&logoColor=white)
![Claude Code](https://img.shields.io/badge/Claude%20Code-Plugin-D97757?style=flat-square&logo=claude&logoColor=white)
![Last.fm](https://img.shields.io/badge/Last.fm-tags-D51007?style=flat-square)

[English](README.en.md) · 한국어 · **[튜토리얼](TUTORIAL.md)**

나에게 맞는 플레이리스트를 만들어주는 Plugin.
Claude Code 스킬이 의존성 없는 Python CLI(`scripts/spotify.py`)로 Spotify Web API(PKCE 로그인)를 호출하고, 장르 태그는 Last.fm에서 가져와 곡을 묶거나 추천 곡을 검증한 뒤 플레이리스트를 만듭니다.

| 스킬 | 하는 일 | 예시 프롬프트 |
|---|---|---|
| `genre-curate` | 지정한 플레이리스트들(또는 좋아요 곡)에서 비슷한 장르만 모아 새 플레이리스트 | "내 플레이리스트 A, B에서 재즈만 모아줘" |
| `playlist-from-prompt` | 짧은 설명 → Claude가 후보 선정 → Spotify 검색으로 실존 검증 → 생성 | "비 오는 밤 운전용 시티팝 25곡 만들어줘" |
| `playlist-mix` | 한 플레이리스트를 유사 그룹별 하위 플레이리스트로 분할 + 원본을 비슷한 곡끼리 재정렬(자동 백업) | "이 플레이리스트 장르별로 나눠줘" |
| `playlist-report` | 장르 분포, 아티스트 편중, 중복곡 요약 (읽기 전용) | "내 좋아요 곡 분석해줘" |
| `setup` | 키 저장, 로그인, 권한 점검(`doctor`)을 단계별 안내 | "music-curator 설정해줘" |
| `playlist-extend` | 플레이리스트 분위기에 맞는 곡 N개 추천·검증 후 추가 | "이 플레이리스트에 비슷한 곡 10개 더 넣어줘" |
| `track-keybpm` | 곡별 BPM·Key·Camelot을 [Which Key & BPM](https://whichkeybpm.com/)에서 브라우저(Aside 또는 Claude in Chrome)로 조회해 캐시 | "이 플레이리스트 BPM이랑 카멜롯 알려줘" |

### 사용하는 앱 고르기

| 앱 | 설치 | BPM·Key 조회에 필요한 것 |
|---|---|---|
| Claude Code | [플러그인](#설치) | Aside 또는 Claude in Chrome |
| Claude Desktop | [`uvx … setup`](#claude-code-밖에서-쓰기-claude-desktop--cursor-등-mcp-앱) | Claude in Chrome 확장 |
| Cursor 등 MCP 앱 | [`uvx … setup`](#claude-code-밖에서-쓰기-claude-desktop--cursor-등-mcp-앱) | 브라우저 MCP (예: Playwright MCP) |

기능은 같다. BPM·Key 조회만 그 앱에 브라우저 도구가 있어야 하고, 없으면 이미 캐시된 값만 쓴다.

## How it works

스킬 요청이 `scripts/` 의 서브커맨드를 거쳐 Spotify 플레이리스트가 되기까지의 흐름입니다. 중간 산출물은 `~/.music-curator/work/` 에 JSON 으로 남습니다.

```mermaid
flowchart LR
    U["사용자 요청"] --> SK["Claude Code 스킬<br/>skills/*/SKILL.md"]
    SK --> CLI["scripts/spotify.py<br/>playlists · items · search"]
    CLI <-->|"PKCE 토큰<br/>token.json"| API["Spotify Web API"]
    CLI -->|"work/*_tracks.json"| TAGS["scripts/tags.py"]
    TAGS <-->|"아티스트 태그"| LFM["Last.fm API"]
    TAGS <--> CACHE[("tags_cache.json")]
    TAGS -->|"work/*_tags.json"| GRP["scripts/group.py<br/>장르 매핑 · 그룹 · 유사도 정렬"]
    GRP -->|"work/*_groups.json"| SK
    SK -->|"추천 곡 검색어"| CLI
    SK --> OUT["spotify.py create / add / replace"]
    OUT -->|"replace 전 자동 백업<br/>backups/"| API
```

## Folder structure

```
music-curator/
├── .claude-plugin/
│   ├── plugin.json                플러그인 매니페스트
│   └── marketplace.json           마켓플레이스 등록 정보
├── skills/
│   ├── genre-curate/SKILL.md      지정 플레이리스트에서 비슷한 장르만 모아 새 플레이리스트
│   ├── playlist-from-prompt/SKILL.md   설명 → 후보 선정 → 검색 검증 → 생성
│   ├── playlist-mix/SKILL.md      장르별 분할 + 재정렬 (자동 백업)
│   ├── playlist-report/SKILL.md   장르·아티스트·중복곡 요약 (읽기 전용)
│   ├── playlist-extend/SKILL.md   분위기에 맞는 곡 추천·검증 후 추가
│   ├── track-keybpm/SKILL.md      곡별 BPM·Key·Camelot 브라우저 조회 (Aside → Claude in Chrome)
│   └── setup/SKILL.md             키 저장 · 로그인 · doctor 점검
├── scripts/
│   ├── cli.py                     music-curator 명령 (setup 마법사, serve = MCP 서버)
│   ├── mcp_server.py              MCP 도구 (기존 스크립트를 감쌈)
│   ├── mcp_prompts.py             MCP 프롬프트 (스킬을 MCP 도구 기준으로 옮김)
│   ├── spotify.py                 의존성 없는 Web API CLI (PKCE 로그인, items/search/create/add/replace/backup/doctor)
│   ├── tags.py                    아티스트 → 장르 태그 (Last.fm, 없으면 Spotify genres), tags_cache.json 캐시
│   ├── keybpm.py                  BPM·Key·Camelot 조회 결과 검증 + keybpm_cache.json 캐시, Camelot 변환
│   └── group.py                   태그 → 메인 장르 매핑, 그룹핑, 유사도 순 정렬 (--keybpm 시 Camelot·BPM 반영, EXACT/SUBSTR 표 수정 가능)
├── tests/
│   ├── test_group.py              group.py 단위 테스트
│   ├── test_keybpm.py             keybpm.py 단위 테스트
│   ├── test_mcp.py                MCP 서버·설정 등록 테스트
│   └── test_spotify_offline.py    spotify.py 오프라인 테스트
├── README.en.md, TUTORIAL.md, TUTORIAL.en.md   영문 README · 튜토리얼
├── pyproject.toml                 uvx/pip 패키지 정의 (music-curator)
├── LICENSE
└── .gitignore
```

## 요구사항
- Python 3.7+ (`python` or `python3`)
- Spotify **Premium** 계정 (2026-02 이후 Dev Mode 정책)
- Claude Code

## 설정 (1회)

**가장 쉬운 방법:** 설치 후 Claude Code에 "music-curator 설정해줘"라고 말한 후 API 키를 발급하여 입력하면 된다. 자세한 과정은 [튜토리얼](TUTORIAL.md).
아래는 수동 설정 방법이다. 환경변수 대신 `python scripts/spotify.py setup`(대화형)으로 `~/.music-curator/config.json`에 저장해도 되며, 환경변수가 있으면 우선한다. 점검: `python scripts/spotify.py doctor`.

1. **Spotify 앱**
   - https://developer.spotify.com/dashboard → Create app → API: *Web API*
   - Redirect URI: `http://127.0.0.1:8888/callback` (`localhost`는 허용되지 않음).
     8888은 Jupyter 기본 포트라 겹치면 다른 포트로 등록하고 `SPOTIFY_REDIRECT_PORT`를 같은 값으로 설정
   - 앱 설정의 **User Management**에 본인 Spotify 계정 이메일 등록 (안 하면 403)
   - Client ID를 환경변수 `SPOTIFY_CLIENT_ID`로 설정 (PKCE라 client secret 불필요)
2. **Last.fm API 키** (장르 태그용, 무료): https://www.last.fm/api/account/create → `LASTFM_API_KEY`
3. 환경변수 설정 후 **터미널/Claude Code를 재시작**해야 반영된다.

   Windows (PowerShell):
   ```powershell
   [Environment]::SetEnvironmentVariable("SPOTIFY_CLIENT_ID", "<client id>", "User")
   [Environment]::SetEnvironmentVariable("LASTFM_API_KEY", "<key>", "User")
   ```
   macOS / Linux (`~/.zshrc` 또는 `~/.bashrc`):
   ```sh
   export SPOTIFY_CLIENT_ID="<client id>"
   export LASTFM_API_KEY="<key>"
   ```
4. 로그인: `python scripts/spotify.py login` (브라우저 승인). refresh token은 최초 승인 후 6개월에 만료되므로 그때 다시 로그인.

## Claude Code 밖에서 쓰기 (Claude Desktop · Cursor 등 MCP 앱)

플러그인 대신 MCP 서버로도 쓸 수 있다. [uv](https://docs.astral.sh/uv/getting-started/installation/)만 있으면 된다.

```
uvx --from git+https://github.com/do-gongil/music-curator music-curator setup
```
설정 마법사가 Spotify 앱 만들기 안내 → 키 저장(`~/.music-curator/config.json`) → 브라우저 로그인 →
쓸 앱(Claude Desktop, Cursor) 설정 파일에 서버 등록(기존 파일은 백업)까지 진행한다. 앱을 재시작하면 도구가 보인다.
Claude Code에는 `claude mcp add music-curator -- uvx --from git+https://github.com/do-gongil/music-curator music-curator serve`.

- 도구: `doctor`, `login`, `list_playlists`, `get_tracks`, `search_tracks`, `create_playlist`, `add_tracks`, `reorder_playlist`, `analyze_playlist`, `set_artist_genres`, `keybpm_pending`, `keybpm_save`, `get_keybpm`
- 프롬프트(스킬과 같은 작업 순서): `from_prompt`, `extend`, `mix`, `curate`, `report`, `keybpm`, `setup`. 앱의 프롬프트 메뉴(Claude Desktop은 `+` → music-curator)에서 고른다.
- BPM·Key 조회: 서버가 조회할 주소를 주면 앱의 브라우저 도구가 페이지를 열어 읽고, 결과를 서버가 검증해 캐시한다.
- MCP 앱은 셸 환경변수를 넘겨주지 않으므로 키는 `setup`으로 config.json에 저장한다.

## 설치

Claude Code에서:
```
/plugin marketplace add do-gongil/music-curator
/plugin install music-curator@music-curator
```
스킬 실행 중 로그인이 필요하면 Claude가 실행할 명령을 알려준다.
개발 중에는 저장소를 클론해서 `claude --plugin-dir <클론 경로>`.

## 데이터와 보안
- 데이터 위치: `~/.music-curator/` (`config.json`, `token.json`, `tags_cache.json`, `keybpm_cache.json`, `work/`, `backups/`). `SPOTIFY_CURATOR_HOME`으로 변경 가능
- `config.json`(키)과 `token.json`은 **평문**으로 저장된다 (POSIX에선 0600). 공유 폴더에 두지 말 것
- 로그아웃: `token.json` 삭제 후 Spotify 계정 설정 → Apps에서 앱 접근 해제
- 새로 만드는 플레이리스트는 비공개. 삭제 기능은 없음. 재정렬 전에는 자동 백업

## 제약 (Spotify Web API, 신규 Dev Mode 앱)
- 플레이리스트 이름으로 지정
- 곡 목록은 **본인 소유/공동** 플레이리스트만 읽힘 (팔로우만 한 플레이리스트, Spotify 알고리즘 플레이리스트 불가)
- audio-features / recommendations / related-artists 사용 불가 → 유사도는 장르 태그 기반, 추천은 Claude + 검색 검증. BPM·Key는 `track-keybpm`이 Which Key & BPM(Songstats) 공개 검색 페이지에서 조회 (IP당 시간당 60회)
- artist genres는 Spotify Dev Mode에서 응답하지 않음 → Last.fm 태그에 의존. 동명 아티스트가 있을 수 있음. (예: Dori | 남성 or 여성 싱어송라이터). 
- Dev Mode는 개인·비상업 용도, 앱당 사용자 5명
- 플레이리스트 삭제(언팔로우) 엔드포인트가 2026-02에 바뀌어 이 도구는 삭제를 지원하지 않음 → Spotify 앱에서 삭제
- `replace`(재정렬)는 곡별 '추가한 날짜'를 초기화함. 로컬 파일/에피소드가 섞인 플레이리스트는 거부
- 이 도구는 개인 큐레이션용이며 데이터 학습에 쓰지 않음

## 테스트
```
python -m pytest tests -q
```

## 라이선스
MIT
