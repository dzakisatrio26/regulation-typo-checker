"""
Lembar acuan pemeriksa konteks (V3): semua butir yang akan dikirim ke LLM pada
dokumen sampel (tanda TYPO/SPACING/REAL_WORD + kandidat REAL_WORD berambang
longgar), masing-masing dengan kalimatnya persis seperti yang dikirim.

    .venv\\Scripts\\python eval\\context\\make_sheet.py   # -> tmp/context/sheet.csv

Dokumen dibagi tetap menurut hash nama berkas: "setel" (menyusun prompt dan
ambang) dan "uji" (angka akhir). Label ada di eval/context/labels.csv.
"""

import csv
import hashlib
import sys
import zlib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "eval"))
import scan_typo  # noqa: E402

SAMPLES = ("sample_v2.txt", "sample_permen.txt")
COLUMNS = ["id", "split", "sample", "file", "page", "kind", "category", "status", "margin", "word", "suggestion",
           "sentence", "detail", "path"]


class Recorder:
    """Pengganti GeminiContext: mencatat butir tanpa menilai."""

    def __init__(self):
        self.items = []

    def judge(self, items, progress=None):
        self.items = items
        return type("Result", (), {"verdicts": [None] * len(items), "note": "", "models": []})()


def split_of(name: str) -> str:
    return "uji" if zlib.crc32(name.encode("utf-8")) % 2 else "setel"


def item_id(name: str, page: int, word: str, sentence: str) -> str:
    return hashlib.sha1("\x1f".join((name, str(page), word, sentence)).encode("utf-8")).hexdigest()[:10]


def sheet_one(args: tuple) -> list:
    sample, path_str = args
    td, (dict_set, dict_list, stemmer, categories) = scan_typo._load()
    path, rows = Path(path_str), []
    original = td.apply_context

    def capture(candidates, extras, pages, context, is_valid, progress=None):
        for kind, group in (("tanda", candidates), ("tambahan", extras)):
            for c in group:
                recorder = Recorder()
                original([c], [], pages, recorder, is_valid)
                if not recorder.items:
                    continue
                sentence = recorder.items[0]["kalimat"]
                rows.append({
                    "id": item_id(path.name, c.page, c.original_word, sentence), "split": split_of(path.name),
                    "sample": sample, "file": path.name, "page": c.page, "kind": kind, "category": c.category,
                    "status": c.status, "margin": f"{c.margin:.2f}" if c.margin else "", "word": c.original_word,
                    "suggestion": c.suggestion, "sentence": sentence, "detail": c.detail, "path": path_str,
                })
        return {}

    td.apply_context = capture
    try:
        with td.fitz.open(path) as doc:
            td.analyze_pdf(doc, path, dict_set, dict_list, stemmer, categories, ocr_enabled=False, context=Recorder())
    finally:
        td.apply_context = original
    return rows


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    jobs = [(s.split(".")[0], f) for s in SAMPLES for f in scan_typo.read_sample(ROOT / "eval" / s)]
    out = ROOT / "tmp" / "context"
    out.mkdir(parents=True, exist_ok=True)
    seen, rows = set(), []
    with ProcessPoolExecutor(max_workers=6) as pool:
        for part in pool.map(sheet_one, jobs):
            for row in part:
                if row["id"] not in seen:  # butir identik (kalimat dan kata sama) cukup sekali
                    seen.add(row["id"])
                    rows.append(row)
    with open(out / "sheet.csv", "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(jobs)} dokumen, {len(rows)} butir -> {out / 'sheet.csv'}")


if __name__ == "__main__":
    main()
