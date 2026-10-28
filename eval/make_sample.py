"""
Buat daftar sampel PDF evaluasi (satu path per baris) dari korpus Peraturan_0911.

Stratifikasi: UU N per folder tahun, ditambah PP dan PERPRES acak. Seed tetap
supaya baseline dan hasil setiap fase V2 dibandingkan pada dokumen yang sama.

    .venv\\Scripts\\python eval\\make_sample.py --out eval\\sample_v2.txt
"""

import argparse
import random
from pathlib import Path

CORPUS = Path(r"D:\STEALIEN\project verificator\Peraturan_0911")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--corpus", type=Path, default=CORPUS)
    parser.add_argument("--seed", type=int, default=20261028)
    parser.add_argument("--uu-per-year", type=int, default=1)
    parser.add_argument("--pp", type=int, default=30)
    parser.add_argument("--perpres", type=int, default=30)
    parser.add_argument("--exclude", type=Path, nargs="*", default=[], help="Daftar .txt yang PDF-nya tidak boleh ikut")
    args = parser.parse_args()

    excluded = set()
    for path in args.exclude:
        excluded |= {line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()}

    rng = random.Random(args.seed)
    files = []
    for year_dir in sorted((args.corpus / "UU").iterdir()):
        pdfs = [p for p in sorted(year_dir.rglob("*.pdf")) if str(p) not in excluded]
        files += rng.sample(pdfs, min(args.uu_per_year, len(pdfs)))
    for folder, n in (("PP", args.pp), ("PERPRES", args.perpres)):
        pdfs = [p for p in sorted((args.corpus / folder).rglob("*.pdf")) if str(p) not in excluded]
        files += rng.sample(pdfs, min(n, len(pdfs)))

    header = [
        f"# Sampel evaluasi V2 (seed={args.seed}): UU {args.uu_per_year}/tahun, PP {args.pp}, PERPRES {args.perpres}.",
        f"# Dibuat oleh eval/make_sample.py dari {args.corpus}.",
    ]
    args.out.write_text("\n".join(header + [str(p) for p in files]) + "\n", encoding="utf-8")
    print(f"{len(files)} PDF -> {args.out}")


if __name__ == "__main__":
    main()
