"""
Tampilkan metadata hasil deteksi untuk daftar PDF berbahasa Inggris, satu blok per
dokumen, untuk diperiksa manual.

    .venv\\Scripts\\python eval\\scan_metadata_en.py --sample eval\\sample_english.txt [--no-ocr]
"""

import argparse
import importlib.util
import sys
import warnings
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_cache = {}


def scan(args) -> str:
    path_str, ocr = args
    if not _cache:
        warnings.filterwarnings("ignore")
        spec = importlib.util.spec_from_file_location("typo_detector", ROOT / "typoDetectorV0.0.py")
        td = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(td)
        d = ROOT / "dictionary"
        dict_set, dict_list, categories = td.load_dictionary_with_categories(d / "kbbi.csv", d / "legal_terms.txt", d)
        _cache.update(td=td, res=(dict_set, dict_list, td.KbbiStemmer(dict_set), categories))
    td = _cache["td"]
    path = Path(path_str)
    with td.fitz.open(path) as doc:
        analysis = td.analyze_pdf(doc, path, *_cache["res"], ocr_enabled=ocr)
    lines = [f"== {path.name} (bahasa {analysis.language}, {analysis.english_pages} hal. Inggris)"]
    for f in analysis.metadata_fields:
        if f.category == td.METADATA_MISSING:
            if f.status == "REVIEW":
                lines.append(f"   HILANG  {f.label}: {f.detail}")
        elif f.category == td.METADATA_MISMATCH:
            lines.append(f"   BEDA[{f.status}] {f.label} hal.{f.page}: {f.value} -> {f.normalized} | {f.detail}")
        elif f.field != "judul":
            normalized = f" ({f.normalized})" if f.normalized and f.normalized != f.value else ""
            lines.append(f"   {f.label} hal.{f.page}: {f.value[:90]}{normalized}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=Path, required=True)
    parser.add_argument("--no-ocr", action="store_true", help="Tiru server tanpa OCR (Vercel)")
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    lines = args.sample.read_text(encoding="utf-8").splitlines()
    files = [line.strip() for line in lines if line.strip() and not line.startswith("#")]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for block in pool.map(scan, ((f, not args.no_ocr) for f in files)):
            print(block, flush=True)


if __name__ == "__main__":
    main()
