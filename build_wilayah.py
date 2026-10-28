"""
Bangun dictionary/wilayah.txt: token nama wilayah administratif Indonesia
(provinsi, kabupaten/kota, kecamatan, desa/kelurahan) dari db/wilayah.sql
repo cahyadsn/wilayah (https://github.com/cahyadsn/wilayah, lisensi MIT -
lihat dictionary/LICENSE-WILAYAH.txt; data bersumber dari Kepmendagri kode
dan data wilayah administrasi pemerintahan).

    .venv\\Scripts\\python build_wilayah.py tmp\\downloads\\wilayah\\wilayah.sql tmp\\downloads\\wilayah\\LICENSE

Hanya tokennya yang disimpan ("Kabupaten Kutai Kartanegara" -> kutai,
kartanegara): nama wilayah di dokumen sering terpotong baris atau ditulis
dengan tanda hubung, sehingga pencocokan per token lebih andal.
"""

import argparse
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent
_ROW = re.compile(r"\('([0-9.]+)','((?:[^'\\]|\\.|'')*)'\)")
_TOKEN = re.compile(r"[a-z]+(?:'[a-z]+)?")
_PREFIXES = re.compile(r"^(?:kabupaten|kota administrasi|kota|kab\.)\s+", flags=re.IGNORECASE)
MIN_TOKEN_LENGTH = 3


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("sql", type=Path)
    parser.add_argument("license", type=Path)
    parser.add_argument("--out", type=Path, default=ROOT / "dictionary" / "wilayah.txt")
    args = parser.parse_args()

    tokens = set()
    regions = 0
    for code, name in _ROW.findall(args.sql.read_text(encoding="utf-8")):
        regions += 1
        name = _PREFIXES.sub("", name.replace("\\'", "'").replace("''", "'"))
        tokens.update(t for t in _TOKEN.findall(name.lower()) if len(t) >= MIN_TOKEN_LENGTH)
    header = [
        f"# Token nama wilayah administratif Indonesia ({regions} wilayah: provinsi s.d. desa/kelurahan).",
        "# Sumber: github.com/cahyadsn/wilayah db/wilayah.sql (MIT, dictionary/LICENSE-WILAYAH.txt).",
        "# Dibuat oleh build_wilayah.py.",
    ]
    args.out.write_text("\n".join(header + sorted(tokens)) + "\n", encoding="utf-8")
    shutil.copyfile(args.license, args.out.parent / "LICENSE-WILAYAH.txt")
    print(f"{regions} wilayah, {len(tokens)} token -> {args.out}")


if __name__ == "__main__":
    main()
