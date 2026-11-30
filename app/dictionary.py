import csv
import re
import sqlite3
from pathlib import Path

TAGS = {"zk": "中考", "gk": "高考", "cet4": "四级", "cet6": "六级", "ky": "考研",
        "ielts": "雅思", "toefl": "托福", "gre": "GRE"}


def _int(v) -> int:
    try:
        return int(v or 0)
    except ValueError:
        return 0


def _get(row, key, default=0):
    return row[key] if key in row.keys() else default


def _base(exchange: str) -> str:
    """ECDICT exchange field: '0:<lemma>' names the base form of an inflected entry."""
    for part in exchange.split("/"):
        if part.startswith("0:"):
            return part[2:].strip().lower()
    return ""


def build(csv_path, db_path) -> int:
    csv.field_size_limit(10 ** 8)
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        "DROP TABLE IF EXISTS dict;"
        "CREATE TABLE dict(word TEXT PRIMARY KEY, phonetic TEXT, translation TEXT,"
        " tag TEXT, bnc INTEGER, frq INTEGER, base TEXT, cap INTEGER);")
    lower_seen = set()

    def rows(f):
        for r in csv.DictReader(f):
            raw = (r.get("word") or "").strip()
            if not raw:
                continue
            if raw == raw.lower():
                lower_seen.add(raw)
            yield (raw.lower(), r.get("phonetic") or "",
                   (r.get("translation") or "").replace("\\n", "\n").strip(),
                   r.get("tag") or "", _int(r.get("bnc")), _int(r.get("frq")),
                   _base(r.get("exchange") or ""), 0 if raw == raw.lower() else 1)

    with open(csv_path, encoding="utf-8", newline="") as f:
        conn.executemany("INSERT OR IGNORE INTO dict VALUES (?,?,?,?,?,?,?,?)", rows(f))
    # a word written in lowercase somewhere in ECDICT is an ordinary word, not only a name
    conn.executemany("UPDATE dict SET cap=0 WHERE word=? AND cap=1", ((w,) for w in lower_seen))
    conn.commit()
    n = conn.execute("SELECT COUNT(*) FROM dict").fetchone()[0]
    conn.close()
    return n


class Dictionary:
    def __init__(self, db_path):
        self.path = Path(db_path)
        self._conn = None
        self._bases = None

    def _c(self):
        if self._conn is None and self.path.exists():
            self._conn = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro",
                                         uri=True, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
        return self._conn

    @staticmethod
    def _fmt(r) -> dict:
        return {"word": r["word"], "phonetic": r["phonetic"] or "",
                "translation": r["translation"] or "",
                "tags": [TAGS[t] for t in (r["tag"] or "").split() if t in TAGS],
                "rank": r["frq"] or r["bnc"] or 0,
                "ordinary": bool((r["frq"] or r["bnc"]) and not _get(r, "cap"))}

    def available(self) -> bool:
        return self._c() is not None

    def lookup_many(self, words) -> dict:
        c = self._c()
        if c is None:
            return {}
        words, out = list({w.lower() for w in words}), {}
        for i in range(0, len(words), 500):
            chunk = words[i:i + 500]
            q = "SELECT * FROM dict WHERE word IN (%s)" % ",".join("?" * len(chunk))
            out.update({r["word"]: self._fmt(r) for r in c.execute(q, chunk)})
        return out

    def bases(self, words) -> dict:
        """{word: base form ('' if the word is itself a base)} for words present in the dictionary."""
        c = self._c()
        if c is None:
            return {}
        words, out = list({w.lower() for w in words}), {}
        for i in range(0, len(words), 500):
            chunk = words[i:i + 500]
            q = "SELECT word, base FROM dict WHERE word IN (%s)" % ",".join("?" * len(chunk))
            out.update({r["word"]: r["base"] or "" for r in c.execute(q, chunk)})
        return out

    def lookup(self, word):
        return self.lookup_many([word]).get(word.lower())


    def ranked_bases(self) -> list:
        """[(word, rank)] of plain lowercase base forms with a COCA rank, most common first."""
        if self._bases is None:
            c = self._c()
            if c is None:
                return []
            cols = {r[1] for r in c.execute("PRAGMA table_info(dict)")}
            q = "SELECT word, frq FROM dict WHERE frq>0 AND (base IS NULL OR base='')"
            if "cap" in cols:
                q += " AND cap=0"
            word = re.compile(r"^[a-z]{2,}$")
            self._bases = sorted(((w, r) for w, r in c.execute(q) if word.match(w)),
                                 key=lambda x: (x[1], x[0]))
        return self._bases
