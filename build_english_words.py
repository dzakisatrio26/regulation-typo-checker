"""
Bangun dictionary/english_words.txt dari SCOWL (Spell Checker Oriented Word
Lists, http://wordlist.aspell.net/, lisensi permisif - lihat
dictionary/LICENSE-SCOWL.txt).

Unduh dan ekstrak tarball SCOWL lebih dulu, mis. ke tmp/downloads/scowl/:
    https://sourceforge.net/projects/wordlist/files/SCOWL/2020.12.07/scowl-2020.12.07.tar.gz

    .venv\\Scripts\\python build_english_words.py tmp\\downloads\\scowl\\x\\scowl-2020.12.07

Level 50 = kosakata umum (ukuran kamus spell checker standar). Level di atasnya
memuat banyak kata langka yang mulai bertabrakan dengan typo bahasa Indonesia.
Hanya kata huruf kecil alfabetis (tanpa nama diri, singkatan, atau bentuk 's).
"""

import argparse
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LEVELS = (10, 20, 35, 40, 50)
VARIANTS = ("english", "american", "british")
_WORD = re.compile(r"[a-z]+(?:-[a-z]+)*")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("scowl_dir", type=Path, help="Folder hasil ekstrak scowl-YYYY.MM.DD")
    parser.add_argument("--out", type=Path, default=ROOT / "dictionary" / "english_words.txt")
    args = parser.parse_args()

    words = set()
    used = []
    for variant in VARIANTS:
        for level in LEVELS:
            path = args.scowl_dir / "final" / f"{variant}-words.{level}"
            if not path.exists():
                continue
            used.append(path.name)
            for line in path.read_text(encoding="latin-1").splitlines():
                word = line.strip()
                if _WORD.fullmatch(word):
                    words.add(word)
    version = (args.scowl_dir / "VERSION").read_text(encoding="latin-1").strip()
    header = [
        f"# Wordlist bahasa Inggris dari SCOWL {version}, level <= {LEVELS[-1]}, varian US + GB.",
        "# Copyright 2000-2018 by Kevin Atkinson; lisensi: dictionary/LICENSE-SCOWL.txt.",
        f"# Sumber: {', '.join(used)}. Dibuat oleh build_english_words.py.",
    ]
    args.out.write_text("\n".join(header + sorted(words)) + "\n", encoding="utf-8")
    shutil.copyfile(args.scowl_dir / "Copyright", args.out.parent / "LICENSE-SCOWL.txt")
    print(f"{len(words)} kata -> {args.out}")


if __name__ == "__main__":
    main()
