# music-curator

English · [한국어](README.md) · **[Tutorial](TUTORIAL.en.md)**

A plugin that builds playlists that fit you.

| Skill | What it does | Example prompt |
|---|---|---|
| `genre-curate` | Collect tracks of similar genres from chosen playlists (or Liked Songs) into a new playlist | "Collect only the jazz from playlists A and B" |
| `playlist-from-prompt` | Short description → Claude proposes candidates → verified via Spotify search → playlist created | "Make a 25-song rainy-night city pop playlist" |
| `playlist-mix` | Split a playlist into sub-playlists by similarity group, or reorder it so similar songs flow together (auto backup) | "Split my playlist by genre" |
| `playlist-report` | Genre distribution, artist concentration, duplicates (read-only) | "Analyze my Liked Songs" |
| `setup` | Step-by-step key setup, login and checks (`doctor`) | "set up music-curator" |
| `playlist-extend` | Recommend, verify and add N tracks matching a playlist's vibe | "Add 10 similar songs to this playlist" |
| `track-keybpm` | Look up per-track BPM, key and Camelot on [Which Key & BPM](https://whichkeybpm.com/) through a browser (Aside or Claude in Chrome), cached | "Show BPM and Camelot keys for this playlist" |

### Pick your app

| App | Install | Needed for BPM/key lookup |
|---|---|---|
| Claude Code | [plugin](#install) | Aside or Claude in Chrome |
| Claude Desktop | [`uvx … setup`](#use-outside-claude-code-claude-desktop-cursor-and-other-mcp-apps) | Claude in Chrome extension |
| Cursor and other MCP apps | [`uvx … setup`](#use-outside-claude-code-claude-desktop-cursor-and-other-mcp-apps) | a browser MCP (e.g. Playwright MCP) |

Features are the same. Only BPM/key lookup needs a browser tool in the app; without one, cached values are used.

Skill instructions and outputs are primarily Korean, but English requests work too.

## Requirements
- Python 3.7+ (`python` or `python3`)
- Spotify **Premium** account (required for Dev Mode apps since 2026-02), or for YouTube Music a Google account + a (free) Google Cloud project
- Claude Code

## Setup (once)

**Easiest:** after installing, tell Claude Code "set up music-curator", then get the API keys and enter them. Full walkthrough: [Tutorial](TUTORIAL.en.md).
Manual steps below. Instead of env vars you can run `python scripts/spotify.py setup` (interactive) to save keys to `~/.music-curator/config.json`; env vars take precedence. Check with `python scripts/spotify.py doctor`.

1. **Spotify app**
   - https://developer.spotify.com/dashboard → Create app → API: *Web API*
   - Redirect URI: `http://127.0.0.1:8888/callback` (`localhost` is not allowed).
     If port 8888 is taken (e.g. Jupyter), register another port and set `SPOTIFY_REDIRECT_PORT` to match
   - Add your Spotify account email under the app's **User Management** (otherwise you get 403)
   - Set the Client ID as env var `SPOTIFY_CLIENT_ID` (PKCE flow, no client secret needed)
2. (Optional) **Last.fm API key**: since December 2026 the Last.fm API requires the key owner to have Pro. Without it, genres come from the Deezer public API (no key). Pro subscribers only: https://www.last.fm/api/account/create → `LASTFM_API_KEY`
3. **Restart your terminal / Claude Code** after setting env vars.

   Windows (PowerShell):
   ```powershell
   [Environment]::SetEnvironmentVariable("SPOTIFY_CLIENT_ID", "<client id>", "User")
   [Environment]::SetEnvironmentVariable("LASTFM_API_KEY", "<key>", "User")
   ```
   macOS / Linux (`~/.zshrc` or `~/.bashrc`):
   ```sh
   export SPOTIFY_CLIENT_ID="<client id>"
   export LASTFM_API_KEY="<key>"
   ```
4. Log in: `python scripts/spotify.py login` (approve in browser). The refresh token expires 6 months after first approval; log in again then.

## YouTube Music

Everything above (create, add, analyze, mix, reorder, BPM/Key) also works on YouTube Music. Reads and writes use only the
official **YouTube Data API v3**: no unofficial APIs, cookies or music.youtube.com internals. Track uris are `ytmusic:track:<videoId>`.

**Setup**: pick YouTube Music in `music-curator setup` (or ask the plugin to "connect YouTube Music"). It walks you through:
1. https://console.cloud.google.com: create a project, enable **YouTube Data API v3** in the API library
2. Google Auth Platform (OAuth consent screen): audience **External**, add your Google account as a **test user**
3. Create a client of type **Desktop app**; enter the Client ID and secret in setup (the secret is hidden while typing)
4. Sign in in the browser. While the app is in testing, Google **expires the login every 7 days**; just run `login` again

**Finding songs** (results go to a personal cache, `yt_cache.json`, so a song is looked up once)

| Path | When | How | Quota |
|---|---|---|---|
| Browser (default) | always | the server hands out youtube.com search URLs → the AI app's browser tool picks the "Artist - Topic" video → the server checks title/channel with `videos.list` and scores the match | 1 per 50 songs |
| Via Spotify | Spotify is also set up | confirm the song on Spotify (free) → YouTube `search.list` only for matches ≥ 0.8 | 100 per song |
| Cache | seen before | used directly | 0 |

**Quota** (10,000 per project per day, resets at midnight Pacific time)

| Action | Cost | Example |
|---|---|---|
| Create playlist | 50 | |
| Add a song | 50 each | a 25-song playlist ≈ 1,300 → about 7 per day |
| Reorder | 50 per moved song | songs already in place are not touched |
| Reads | 1 per 50 songs | |

Writes print the estimate first; if the quota runs out midway you get how far it got and the command to continue.
Reordering on YouTube keeps each song's date added (Spotify resets it); changing the set of songs (`--allow-change`) is not supported,
and the playlist must use manual sorting. "liked" reads liked videos in the Music category.

Default platform: `python scripts/ytmusic.py platform [spotify|ytmusic]`. MCP tools also take a `platform` argument.

## Use outside Claude Code (Claude Desktop, Cursor and other MCP apps)

The same features also run as an MCP server. You only need [uv](https://docs.astral.sh/uv/getting-started/installation/).

```
uvx --from git+https://github.com/do-gongil/music-curator music-curator setup
```
The wizard asks which service (Spotify / YouTube Music / both), walks you through creating the app, saves keys to `~/.music-curator/config.json`, logs you in in the browser,
and registers the server in the app you pick (Claude Desktop, Cursor; the existing config is backed up). Restart the app to see the tools.
For Claude Code: `claude mcp add music-curator -- uvx --from git+https://github.com/do-gongil/music-curator music-curator serve`.

- Tools: `doctor`, `login`, `list_playlists`, `get_tracks`, `search_tracks`, `create_playlist`, `add_tracks`, `reorder_playlist`, `analyze_playlist`, `set_artist_genres`, `keybpm_pending`, `keybpm_save`, `get_keybpm`, `yt_search_pending`, `yt_search_save`
  (most take `platform`: `spotify` | `ytmusic`; default is the service chosen in setup)
- Prompts (same steps as the skills): `from_prompt`, `extend`, `mix`, `curate`, `report`, `keybpm`, `setup`. Pick them from the app's prompt menu (Claude Desktop: `+` → music-curator).
- BPM/key lookup: the server hands out lookup URLs, the app's browser tool opens and reads them, and the server validates and caches the results.
- MCP apps don't pass your shell env vars, so store keys with `setup` (config.json).

## Install

In Claude Code:
```
/plugin marketplace add do-gongil/music-curator
/plugin install music-curator@music-curator
```
If login is needed while a skill runs, Claude prints the exact command to run.
For development: clone the repo and run `claude --plugin-dir <clone path>`.

## Data & security
- Data lives in `~/.music-curator/` (`config.json`, `token.json`, `yt_token.json`, `tags_cache.json`, `keybpm_cache.json`, `yt_cache.json`, `work/`, `backups/`); override with `SPOTIFY_CURATOR_HOME`
- `config.json` (keys, including the YouTube client secret), `token.json` and `yt_token.json` are stored in **plain text** (0600 on POSIX). Keep it out of shared folders
- Log out: delete `token.json` and revoke the app under Spotify account settings → Apps; for YouTube delete `yt_token.json` and remove access under Google Account → Security → Third-party apps
- The YouTube song cache stays on your machine and is never shared
- New playlists are private. No delete command. Reorders are backed up first

## Layout
- `scripts/cli.py`, `scripts/mcp_server.py`, `scripts/mcp_prompts.py` — `music-curator` command (setup wizard, `serve` = MCP server wrapping the scripts below; prompts mirror the skills)
- `scripts/spotify.py` — dependency-free Web API CLI (`python scripts/spotify.py -h`)
- `scripts/ytmusic.py` — the same commands for YouTube Music (official Data API, browser / via-Spotify search, quota estimates)
- `scripts/tags.py` — artist → genre tags (Last.fm Pro key → Deezer → YouTube topics), cached in `~/.music-curator/tags_cache.json`
- `scripts/keybpm.py` — BPM/key/Camelot cache (`keybpm_cache.json`), pending lookup list, Camelot conversion. It never fetches the site; it validates and stores browser lookups
- `scripts/group.py` — tag → main genre mapping, grouping, similarity ordering. Fix wrong mappings in the `EXACT`/`SUBSTR` tables

## Limitations (Spotify Web API, new Dev Mode apps)
- Refer to playlists by name
- Only playlists you **own or collaborate on** can be read (not followed or Spotify-generated ones)
- audio-features / recommendations / related-artists are unavailable → similarity is genre-tag based; recommendations come from Claude + search verification. BPM/key come from `track-keybpm` via the public Which Key & BPM (Songstats) search page (60 lookups/hour per IP)
- The Spotify API no longer returns artist genres → genres come from Deezer: the artist is found by name and its album genres are counted (first run ~3–4 min for 200 artists, cached after). Genres are coarse (R&B, Rap/Hip Hop, ...); same-name artists (e.g. Dori) are left empty unless one has far more fans. The AI fills empty or wrong ones with `set_artist_genres`.
- Dev Mode: personal, non-commercial use, max 5 users per app
- Playlist deletion isn't supported (endpoint changed 2026-02) → delete in the Spotify app
- `replace` (reorder) resets each track's "date added". Playlists containing local files/episodes are refused
- This tool is for personal curation and does not use data for training

## Tests
```
python -m pytest tests -q
```

## License
MIT
