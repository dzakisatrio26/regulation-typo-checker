"""
Jalankan analyze_pdf (tanpa menulis PDF) pada daftar sampel, lalu tulis:

- <out>/candidates.csv : satu baris per kandidat kata (kolom `label` kosong
  untuk anotasi manual: typo / fp / kategori_salah);
- <out>/documents.csv  : satu baris per dokumen (jumlah per status/kategori).

Dipakai untuk membandingkan baseline dengan setiap fase V2:

    .venv\\Scripts\\python eval\\scan_typo.py --sample eval\\sample_v2.txt --out tmp\\runs\\baseline
    .venv\\Scripts\\python eval\\compare_runs.py tmp\\runs\\baseline tmp\\runs\\fase1
"""

import argparse
import csv
import importlib.util
import sys
import time
import warnings
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORPUS = Path(r"D:\STEALIEN\project verificator\Peraturan_0911")

_td = None
_resources = None


def _load():
    global _td, _resources
    if _td is None:
        warnings.filterwarnings("ignore")
        spec = importlib.util.spec_from_file_location("typo_detector", ROOT / "typoDetectorV0.0.py")
        _td = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_td)
        _td.OCR_WORKERS = 1  # dokumennya sudah diproses paralel
        d = ROOT / "dictionary"
        dict_set, dict_list, categories = _td.load_dictionary_with_categories(d / "kbbi.csv", d / "legal_terms.txt", d)
        _resources = (dict_set, dict_list, _td.KbbiStemmer(dict_set), categories)
    return _td, _resources


def _folder(path: Path) -> str:
    try:
        return path.relative_to(CORPUS).parts[0]
    except ValueError:
        return path.parent.name


def scan_one(path_str: str, ocr: bool) -> tuple:
    td, (dict_set, dict_list, stemmer, categories) = _load()
    path = Path(path_str)
    started = time.time()
    try:
        with td.fitz.open(path) as doc:
            n_pages = len(doc)
            analysis = td.analyze_pdf(doc, path, dict_set, dict_list, stemmer, categories, ocr_enabled=ocr)
    except Exception as exc:  # noqa: BLE001
        return {"folder": _folder(path), "file": path.name, "error": str(exc)}, []
    sources = Counter(source for _, _, source in analysis.pages)
    rows = []
    for c in analysis.candidates:
        rows.append(
            {
                "folder": _folder(path),
                "file": path.name,
                "year": analysis.year or "",
                "page": c.page,
                "source": c.source,
                "word": c.original_word,
                "suggestion": c.suggestion,
                "status": c.status,
                "category": c.category,
                "highlighted": int(td._is_highlighted(c, False)),
                "detail": c.detail,
                "context": c.context,
                "label": "",
            }
        )
    statuses = Counter(c.status for c in analysis.candidates)
    highlighted = sum(r["highlighted"] for r in rows)
    doc_row = {
        "folder": _folder(path),
        "file": path.name,
        "year": analysis.year or "",
        "pages": n_pages,
        "native_pages": sources.get("native", 0),
        "ocr_pages": sources.get("ocr", 0) + sources.get("ocr_layer", 0),
        "candidates": len(rows),
        "highlighted": highlighted,
        "high": statuses.get("HIGH", 0),
        "review": statuses.get("REVIEW", 0),
        "seconds": round(time.time() - started, 1),
        "error": "",
    }
    return doc_row, rows


def read_sample(path: Path) -> list:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--ocr", action="store_true", help="Aktifkan OCR fallback (lambat)")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    files = read_sample(args.sample)
    args.out.mkdir(parents=True, exist_ok=True)
    doc_rows, cand_rows = [], []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(scan_one, f, args.ocr) for f in files]
        for i, future in enumerate(as_completed(futures), 1):
            doc_row, rows = future.result()
            doc_rows.append(doc_row)
            cand_rows += rows
            if i % 20 == 0 or i == len(files):
                print(f"{i}/{len(files)}", flush=True)

    order = {f: i for i, f in enumerate(Path(f).name for f in files)}
    doc_rows.sort(key=lambda r: order.get(r["file"], 0))
    cand_rows.sort(key=lambda r: (order.get(r["file"], 0), r["page"]))
    doc_columns = ["folder", "file", "year", "pages", "native_pages", "ocr_pages", "candidates", "highlighted",
                   "high", "review", "seconds", "error"]
    cand_columns = ["folder", "file", "year", "page", "source", "word", "suggestion", "status", "category",
                    "highlighted", "detail", "context", "label"]
    for name, columns, rows in (("documents.csv", doc_columns, doc_rows), ("candidates.csv", cand_columns, cand_rows)):
        with open(args.out / name, "w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
    print(f"{len(doc_rows)} dokumen, {len(cand_rows)} kandidat -> {args.out}")


if __name__ == "__main__":
    main()
