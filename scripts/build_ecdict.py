"""Download ECDICT (MIT, github.com/skywind3000/ECDICT) and build data/ecdict.db."""
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import Settings  # noqa: E402
from app.dictionary import build  # noqa: E402

URL = "https://raw.githubusercontent.com/skywind3000/ECDICT/master/ecdict.csv"


def main():
    s = Settings()
    csv_path = s.data_dir / "ecdict.csv"
    s.data_dir.mkdir(parents=True, exist_ok=True)
    if not csv_path.exists():
        print("downloading", URL)
        urllib.request.urlretrieve(URL, csv_path)
    print("rows:", build(csv_path, s.ecdict_path))


if __name__ == "__main__":
    main()
