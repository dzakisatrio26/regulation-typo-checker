"""
Bangun dictionary/english_words.txt dari SCOWL (Spell Checker Oriented Word
Lists, http://wordlist.aspell.net/, lisensi permisif - lihat
dictionary/LICENSE-SCOWL.txt).

Unduh dan ekstrak tarball SCOWL lebih dulu, mis. ke tmp/downloads/scowl/:
    https://sourceforge.net/projects/wordlist/files/SCOWL/2020.12.07/scowl-2020.12.07.tar.gz

    .venv\\Scripts\\python build_english_words.py tmp\\downloads\\scowl\\x\\scowl-2020.12.07

Menulis dua file:
- english_words.txt: level <= 50 (kosakata umum, ukuran kamus spell checker
  standar), hanya kata huruf kecil. Level di atasnya memuat banyak kata langka
  yang mulai bertabrakan dengan typo bahasa Indonesia.
- english_words_full.txt: level <= 80 termasuk kata kapital, nama diri, dan
  singkatan (lowercase), untuk validitas kata di dokumen berbahasa Inggris.
"""

import argparse
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VARIANTS = ("english", "american", "british")
_WORD = re.compile(r"[a-z]+(?:-[a-z]+)*")
# english_words.txt: kata huruf kecil level <= 50. Dipakai untuk saran koreksi
# dokumen Inggris dan untuk mengenali istilah asing di dokumen Indonesia; level
# lebih tinggi mulai menutupi typo bahasa Indonesia.
BASE_LEVELS = (10, 20, 35, 40, 50)
BASE_KINDS = ("words",)
# english_words_full.txt: validitas kata di dokumen berbahasa Inggris. Level <= 80
# memuat istilah hukum ("arbitral", "cadastre", "arrestee"); level 95 sudah memuat
# typo ("adminstrations"). Termasuk kata berhuruf kapital, nama diri, dan
# singkatan (lowercase), mis. "October", "Jakarta", "Indonesian".
FULL_LEVELS = (10, 20, 35, 40, 50, 55, 60, 70, 80)
FULL_KINDS = ("words", "upper", "proper-names", "abbreviations")


def collect(scowl_dir: Path, levels: tuple, kinds: tuple, lowercase: bool) -> tuple:
    """lowercase=False: hanya entri yang aslinya huruf kecil (tanpa "OK", "kHz")."""
    words, used = set(), []
    for variant in VARIANTS:
        for kind in kinds:
            for level in levels:
                path = scowl_dir / "final" / f"{variant}-{kind}.{level}"
                if not path.exists():
                    continue
                used.append(path.name)
                for line in path.read_text(encoding="latin-1").splitlines():
                    word = line.strip().lower() if lowercase else line.strip()
                    if _WORD.fullmatch(word):
                        words.add(word)
    return words, used


def write(path: Path, words: set, description: str, used: list, version: str) -> None:
    header = [
        f"# Wordlist bahasa Inggris dari SCOWL {version}: {description}.",
        "# Copyright 2000-2018 by Kevin Atkinson; lisensi: dictionary/LICENSE-SCOWL.txt.",
        f"# Sumber: {len(used)} file final/ ({', '.join(sorted(set(u.split('.')[0] for u in used)))}).",
        "# Dibuat oleh build_english_words.py.",
    ]
    path.write_text("\n".join(header + sorted(words)) + "\n", encoding="utf-8")
    print(f"{len(words)} kata -> {path}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("scowl_dir", type=Path, help="Folder hasil ekstrak scowl-YYYY.MM.DD")
    parser.add_argument("--dictionary", type=Path, default=ROOT / "dictionary")
    args = parser.parse_args()

    version = (args.scowl_dir / "VERSION").read_text(encoding="latin-1").strip()
    words, used = collect(args.scowl_dir, BASE_LEVELS, BASE_KINDS, lowercase=False)
    write(args.dictionary / "english_words.txt", words, f"kata huruf kecil level <= {BASE_LEVELS[-1]}, varian US + GB",
          used, version)
    words, used = collect(args.scowl_dir, FULL_LEVELS, FULL_KINDS, lowercase=True)
    write(args.dictionary / "english_words_full.txt", words,
          f"level <= {FULL_LEVELS[-1]}, kata + kapital + nama diri + singkatan (lowercase), varian US + GB", used, version)
    shutil.copyfile(args.scowl_dir / "Copyright", args.dictionary / "LICENSE-SCOWL.txt")


if __name__ == "__main__":
    main()
