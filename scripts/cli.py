"""music-curator command.

    music-curator setup      guided setup: pick Spotify / YouTube Music -> keys -> login -> register the MCP server
    music-curator serve      run the MCP server (stdio); AI apps start this themselves
    music-curator yt <cmd>   same as scripts/ytmusic.py (YouTube Music)
    music-curator <other>    same as scripts/spotify.py (login, doctor, playlists, search, ...)
"""
import json
import os
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spotify  # noqa: E402
import ytmusic  # noqa: E402

SERVER = "music-curator"
REPO = "git+https://github.com/do-gongil/music-curator"
LAUNCH = {"command": "uvx", "args": ["--from", REPO, "music-curator", "serve"]}
RUN = f"uvx --from {REPO} music-curator"  # works without installing anything
spotify.CLI = RUN
ytmusic.CLI = f"{RUN} yt"


def client_configs():
    """MCP config files of apps that read {"mcpServers": {...}}."""
    if sys.platform == "win32":
        desktop = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "Claude"
        # Store (MSIX) installs don't read %APPDATA%\Claude: their config sits in Claude-Data\claude_<id>
        # (or the package's virtualized Roaming folder). Use the one that already exists.
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        found = sorted(local.glob("Claude-Data/claude_*/claude_desktop_config.json")) + \
            sorted(local.glob("Packages/Claude_*/LocalCache/Roaming/Claude/claude_desktop_config.json"))
        if found:
            desktop = found[0].parent
    elif sys.platform == "darwin":
        desktop = Path.home() / "Library" / "Application Support" / "Claude"
    else:
        desktop = Path.home() / ".config" / "Claude"
    return {"Claude Desktop": desktop / "claude_desktop_config.json", "Cursor": Path.home() / ".cursor" / "mcp.json"}


def merge_mcp_config(cfg, entry, name=SERVER):
    """New config with only mcpServers[name] set; every other key and server is kept."""
    return {**cfg, "mcpServers": {**cfg.get("mcpServers", {}), name: entry}}


def register(path, entry=LAUNCH):
    path = Path(path)
    cfg = {}
    if path.exists():
        try:
            cfg = json.loads(path.read_text(encoding="utf-8-sig") or "{}")
        except json.JSONDecodeError:
            spotify.die(f"{path}가 올바른 JSON이 아니라 건드리지 않았습니다. 직접 고친 뒤 setup을 다시 실행하세요.")
        bak = path.with_name(f"{path.name}.bak-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(path, bak)
        print(f"  백업: {bak}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(merge_mcp_config(cfg, entry), ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  등록: {path}")


PLATFORM_CHOICES = {"1": ("spotify",), "2": ("ytmusic",), "3": ("spotify", "ytmusic")}


def pick_platforms(argv):
    """--platform spotify|ytmusic|both, else ask (Spotify when not a terminal)."""
    if "--platform" in argv:
        i = argv.index("--platform")
        value = argv[i + 1] if i + 1 < len(argv) else ""
        rest = argv[:i] + argv[i + 2:]
        if value not in ("spotify", "ytmusic", "both"):
            spotify.die("--platform은 spotify, ytmusic, both 중 하나입니다.")
        return (("spotify", "ytmusic") if value == "both" else (value,)), rest
    if not sys.stdin.isatty():
        return ("spotify",), argv
    print("어떤 서비스를 쓸까요?\n  1) Spotify\n  2) YouTube Music\n  3) 둘 다")
    return PLATFORM_CHOICES.get(spotify.ask("> [1] ") or "1", ("spotify",)), argv


def setup(argv):
    platforms, argv = pick_platforms(argv)
    for name in platforms:
        mod = spotify if name == "spotify" else ytmusic
        print(f"\n== {'Spotify' if name == 'spotify' else 'YouTube Music'} ==")
        try:  # keys -> config.json, then doctor (fails until logged in; that's expected here)
            mod.main(["setup", *(argv if name == "spotify" else [])])
        except SystemExit:
            pass
        if not mod.TOKEN_FILE.exists():
            mod.login()
    spotify.save_config({"PLATFORM": platforms[0]})
    print("\n어느 앱에서 쓸까요? (여러 개면 쉼표로: 1,2)")
    apps = list(client_configs().items())
    for i, (app, path) in enumerate(apps, 1):
        print(f"  {i}) {app}  ({path})")
    print(f"  {len(apps) + 1}) Claude Code (명령만 안내)\n  엔터) 건너뛰기")
    picks = spotify.ask("> ").replace(" ", "").split(",") if sys.stdin.isatty() else []
    for p in filter(None, picks):
        if p == str(len(apps) + 1):
            print(f"  실행하세요: claude mcp add {SERVER} -- {RUN} serve")
        elif p.isdigit() and 1 <= int(p) <= len(apps):
            register(apps[int(p) - 1][1])
    print()
    for name in platforms:
        try:
            (spotify if name == "spotify" else ytmusic).cmd_doctor(None)
        except SystemExit:
            pass
    print("앱을 완전히 종료했다가 다시 열면 music-curator 도구가 보입니다.")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["serve"]:
        import mcp_server
        mcp_server.main()
    elif argv[:1] == ["setup"]:
        for s in (sys.stdout, sys.stderr):
            if hasattr(s, "reconfigure"):
                s.reconfigure(encoding="utf-8")
        setup(argv[1:])
    elif argv[:1] == ["yt"]:
        ytmusic.main(argv[1:])
    else:
        spotify.main(argv)


if __name__ == "__main__":
    main()
