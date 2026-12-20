"""Run once: give the phrases saved before `entries.display` existed the spelling the AI wrote in each prep.json.
Changes nothing else and can be repeated. Back up data/ first. Covers the owner and all users of VOCAB_HOME."""
import json
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import Settings  # noqa: E402
from app.db import connect  # noqa: E402


def fill(conn, reading: Path) -> list[tuple[str, str]]:
    done = []
    for path in sorted(reading.glob("*/prep.json")):
        for p in json.loads(path.read_text(encoding="utf-8")).get("phrases") or []:
            key = " ".join(w.strip().lower() for w in p.get("words") or [] if w.strip())
            text = " ".join((p.get("text") or "").split())
            if key and text:
                with conn:
                    if conn.execute("UPDATE entries SET display=? WHERE type='phrase' AND text=? AND display=''",
                                    (text, key)).rowcount:
                        done.append((key, text))
    return done


if __name__ == "__main__":
    root = Settings()
    for s in [root, *(root.user(d.name) for d in sorted(root.users_dir.glob("*")) if d.is_dir())]:
        if s.db_path.exists():
            with closing(connect(s.db_path)) as conn:
                done = fill(conn, Path(s.root) / "reading")
            print(f"{s.root}: {len(done)} phrases")
            for key, text in done:
                if key != text.lower():
                    print(f"  {key} -> {text}")
