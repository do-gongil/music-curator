"""music-curator command.

    music-curator setup      guided setup: Spotify keys -> login -> register the MCP server in your AI app
    music-curator serve      run the MCP server (stdio); AI apps start this themselves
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

SERVER = "music-curator"
REPO = "git+https://github.com/do-gongil/music-curator"
LAUNCH = {"command": "uvx", "args": ["--from", REPO, "music-curator", "serve"]}
RUN = f"uvx --from {REPO} music-curator"  # works without installing anything
spotify.CLI = RUN


def client_configs():
    """MCP config files of apps that read {"mcpServers": {...}}."""
    if sys.platform == "win32":
        desktop = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "Claude"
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


def setup(argv):
    try:  # keys -> config.json, then doctor (fails until logged in; that's expected here)
        spotify.main(["setup", *argv])
    except SystemExit:
        pass
    if not spotify.TOKEN_FILE.exists():
        spotify.login()
    print("\n어느 앱에서 쓸까요? (여러 개면 쉼표로: 1,2)")
    apps = list(client_configs().items())
    for i, (app, path) in enumerate(apps, 1):
        print(f"  {i}) {app}  ({path})")
    print(f"  {len(apps) + 1}) Claude Code (명령만 안내)\n  엔터) 건너뛰기")
    picks = input("> ").replace(" ", "").split(",") if sys.stdin.isatty() else []
    for p in filter(None, picks):
        if p == str(len(apps) + 1):
            print(f"  실행하세요: claude mcp add {SERVER} -- {RUN} serve")
        elif p.isdigit() and 1 <= int(p) <= len(apps):
            register(apps[int(p) - 1][1])
    print()
    try:
        spotify.cmd_doctor(None)
        print("앱을 완전히 종료했다가 다시 열면 music-curator 도구가 보입니다.")
    except SystemExit:
        pass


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
    else:
        spotify.main(argv)


if __name__ == "__main__":
    main()
