import argparse
import getpass
import json
import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from . import workflow
from .articles import ArticleStore
from .config import Settings
from .db import connect
from .dictionary import Dictionary


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="python -m app.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="list articles needing OCR/prep and entries missing meanings")
    sub.add_parser("ocr-done", help="build candidates from reading/<slug>/ocr.md").add_argument("slug")
    sub.add_parser("import", help="validate and import reading/<slug>/prep.json").add_argument("slug")
    sub.add_parser("meanings", help="apply a meanings JSON list [{id, meaning, note}]").add_argument("file")
    sub.add_parser("backup", help="safely copy vocab.db to <dest>").add_argument("dest")
    sv = sub.add_parser("serve", help="run the web app")
    sv.add_argument("--port", type=int, default=8765)
    sv.add_argument("--no-ai", action="store_true", help="leave the AI step to /prep")
    sv.add_argument("--require-login", action="store_true", help="refuse to start without a password (public server)")
    sub.add_parser("set-password", help="turn on the login, or change the password; restart the server after")
    args = p.parse_args(argv)

    settings = Settings()
    if args.cmd == "set-password":
        from .auth import set_password
        password = getpass.getpass("New password: ")
        if password != getpass.getpass("Again: "):
            print("ERROR: the passwords differ")
            return 1
        try:
            set_password(settings.auth_path, password)
        except ValueError as e:
            print(f"ERROR: {e}")
            return 1
        print("ok: restart the server; every device must sign in again")
        return 0

    if args.cmd == "serve":
        if args.require_login and not settings.auth_path.exists():
            print("ERROR: no password yet; run `python -m app.cli set-password` first")
            return 1
        import uvicorn
        from .ai import ask_claude
        from .server import create_app
        ask = ask_claude if not args.no_ai and shutil.which("claude") else None
        print("AI step: " + ("from the article page, on the Claude plan" if ask else "run /prep in Claude Code"))
        print(f"open http://127.0.0.1:{args.port}")
        uvicorn.run(create_app(settings, ask), host="127.0.0.1", port=args.port)
        return 0

    if args.cmd == "backup":
        if not Path(settings.db_path).exists():
            print(f"ERROR: no database at {settings.db_path}")
            return 1
        dest = Path(args.dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(settings.db_path)) as src, closing(sqlite3.connect(dest)) as dst:
            src.backup(dst)
        print(dest)
        return 0

    store = ArticleStore(settings.reading_dir)
    with closing(connect(settings.db_path)) as conn:
        if args.cmd == "status":
            _print(workflow.status(store, conn))
        elif args.cmd == "ocr-done":
            try:
                workflow.finish_ocr(store, conn, args.slug, Dictionary(settings.ecdict_path))
            except (OSError, ValueError) as e:
                print(f"ERROR: {e}")
                return 1
            print(f"ok: {args.slug} is ready for word selection in the web app")
        elif args.cmd == "import":
            try:
                warnings = workflow.import_prep(store, conn, args.slug)
            except (OSError, ValueError, json.JSONDecodeError) as e:
                print(f"ERROR: {e}")
                return 1
            print("ok" if not warnings else "ok with warnings:\n" + "\n".join(warnings))
        elif args.cmd == "meanings":
            f = Path(args.file)
            try:
                items = json.loads(f.read_text(encoding="utf-8"))
                if not isinstance(items, list):
                    raise ValueError("meanings file must be a JSON list")
            except (ValueError, json.JSONDecodeError) as e:
                print(f"ERROR: {e}")
                return 1
            n, warnings = workflow.apply_meanings(conn, items)
            f.unlink()
            print(f"updated {n}" + ("\n" + "\n".join(warnings) if warnings else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
