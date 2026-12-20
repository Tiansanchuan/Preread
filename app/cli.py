import argparse
import getpass
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from .config import Settings


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="python -m app.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("backup", help="safely copy vocab.db to <dest>").add_argument("dest")
    sv = sub.add_parser("serve", help="run the web app")
    sv.add_argument("--port", type=int, default=8765)
    sv.add_argument("--require-login", action="store_true", help="refuse to start without a password (public server)")
    sv.add_argument("--mcp", nargs="?", const="", metavar="HOST",
                    help="serve the ChatGPT tools on /mcp; HOST: the public host name, which needs a password")
    pw = sub.add_parser("set-password", help="turn on the login, or change a password; restart the server after")
    pw.add_argument("user", nargs="?", help="a user made with add-user; without it, the owner")
    sub.add_parser("add-user", help="let one more person sign in; restart the server after").add_argument("user")
    args = p.parse_args(argv)

    settings = Settings()
    if args.cmd in ("set-password", "add-user"):
        from .auth import NAME, OWNER, set_password
        name = args.user or OWNER
        if not NAME.fullmatch(name):
            print("ERROR: a user name is up to 32 of a-z, 0-9, _ and -")
            return 1
        path = (settings if name == OWNER else settings.user(name)).auth_path
        if args.cmd == "add-user" and (name == OWNER or path.exists()):
            print(f"ERROR: {name} exists already; to change the password run set-password")
            return 1
        if name != OWNER and not settings.auth_path.exists():
            print("ERROR: set the owner's password first: set-password")
            return 1
        if args.cmd == "set-password" and name != OWNER and not path.exists():
            print(f"ERROR: no user {name}; run add-user {name}")
            return 1
        password = getpass.getpass("New password: ")
        if password != getpass.getpass("Again: "):
            print("ERROR: the passwords differ")
            return 1
        try:
            set_password(path, password)
        except ValueError as e:
            print(f"ERROR: {e}")
            return 1
        print(f"ok: restart the server, then sign in as {name}")
        return 0

    if args.cmd == "serve":
        if args.require_login and not settings.auth_path.exists():
            print("ERROR: no password yet; run `python -m app.cli set-password` first")
            return 1
        if args.mcp and not re.fullmatch(r"[A-Za-z0-9.-]+", args.mcp):
            print(f"ERROR: --mcp needs a host name such as words.example.com, not {args.mcp}")
            return 1
        if args.mcp and not settings.auth_path.exists():
            print("ERROR: a public /mcp needs a password; run `python -m app.cli set-password` first")
            return 1
        import uvicorn
        from .providers import Providers
        from .server import create_app
        print(f"open http://127.0.0.1:{args.port}")
        mcp_url = None
        if args.mcp is not None:
            mcp_url = f"https://{args.mcp}" if args.mcp else f"http://127.0.0.1:{args.port}"
            print(f"MCP: {mcp_url}/mcp")
        uvicorn.run(create_app(settings, Providers.of, mcp_url), host="127.0.0.1", port=args.port)
        return 0

    # backup
    if not Path(settings.db_path).exists():
        print(f"ERROR: no database at {settings.db_path}")
        return 1
    dest = Path(args.dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(settings.db_path)) as src, closing(sqlite3.connect(dest)) as dst:
        src.backup(dst)
    print(dest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
