"""
Benchmark recall typo non-word, langkah 2: jalankan detektor versi saat ini.

Untuk setiap dokumen di <bench>/docs/, konteks dokumen dibangun seperti
analyze_pdf (kosakata, hitungan token, nama penandatangan, era ejaan lama),
lalu:

1. butir sintetis (benchmark.jsonl): kata di posisi itu diganti typo, lalu
   classify_word dipanggil dengan words/word_index halaman tersebut. Typo
   "tertangkap" kalau hasilnya TYPO/SPACING berstatus HIGH/REVIEW. Kalau
   tidak, dicatat gerbang yang menelannya (valid lewat dictionary/stem,
   leksikon korpus, kata pendek, skor fuzzy rendah, atau kategori INFO).
   Butir yang kata aslinya sudah ditandai detektor dilewati;
2. teks bersih: setiap kata halaman native diklasifikasi apa adanya. Tanda
   TYPO/SPACING HIGH/REVIEW per 1.000 kata adalah batas atas alarm palsu
   (teks asli juga mengandung typo sungguhan). Dengan --compare, token yang
   baru ditandai dibanding run lain ditulis ke new_flags.csv untuk diperiksa.

    .venv\\Scripts\\python eval\\nonword\\run.py --name v2_base
    .venv\\Scripts\\python eval\\nonword\\run.py --name v3 --compare v2_base
"""

import argparse
import csv
import json
import pickle
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_benchmark import ROOT, load_detector  # noqa: E402

CAUGHT_CATEGORIES = ("TYPO", "SPACING")
CAUGHT_STATUSES = ("HIGH", "REVIEW")
LENGTH_BUCKETS = ((3, 4, "3-4"), (5, 6, "5-6"), (7, 8, "7-8"), (9, 99, "9+"))


def _bucket(length: int) -> str:
    return next(label for low, high, label in LENGTH_BUCKETS if low <= length <= high)


def _caught(result) -> bool:
    return (
        result is not None
        and result.get("category", "TYPO") in CAUGHT_CATEGORIES
        and result["status"] in CAUGHT_STATUSES
    )


def _gate(td, token: str, result, dict_set, stemmer, categories) -> str:
    """Nama gerbang yang menelan typo (untuk diagnosis)."""
    if result is not None:
        return f"{result.get('category', 'TYPO')}/{result['status']}"
    normalized = td.normalize_word(token)
    if td._is_dictionary_valid(normalized, dict_set, stemmer):
        return "valid(dict/stem)"
    if normalized in categories["corpus"]:
        return "valid(corpus_terms)"
    if len(normalized) < td.MIN_WORD_LENGTH:
        return "short"
    return "dropped"


def _era_group(td, data: dict, dict_set: set, stemmer) -> str:
    """Kelompok dokumen: modern, pra-1972 yang diketik ulang dengan EYD, atau asli berejaan lama."""
    pages = [(number, words, "native") for number, words in data["pages"]]
    density, tokens = td.historical_spelling_density(pages, dict_set, stemmer)
    if tokens >= td.HISTORICAL_DENSITY_MIN_TOKENS and density >= td.HISTORICAL_DENSITY_MIN:
        return "ejaan lama"
    return "pra-1972 EYD" if data["historical_era"] else "modern"


def _document_categories(td, data: dict, categories: dict, dict_set: set, extra_tokens=()) -> dict:
    counts = Counter(data["token_counts"])
    counts.update(extra_tokens)
    vocabulary = set(counts)
    return {
        **categories,
        "document_names": set(data["document_names"]),
        "document_token_counts": counts,
        "document_vocabulary": vocabulary,
        "document_dictionary_words": sorted(vocabulary & dict_set),
    }


def run_document(args) -> dict:
    pkl, items = args
    td, (dict_set, dict_list, stemmer, categories) = load_detector()
    with open(pkl, "rb") as fh:
        data = pickle.load(fh)
    pages = dict(data["pages"])
    era = data["historical_era"]
    group = _era_group(td, data, dict_set, stemmer)

    def classify(words, index, doc_categories):
        return td.classify_word(
            words[index]["text"], dict_set, dict_list, stemmer,
            categories=doc_categories, words=words, word_index=index, historical_era=era,
            historical_document=group == "ejaan lama",
        )

    base_categories = _document_categories(td, data, categories, dict_set)
    # Teks bersih.
    flags, words_total = [], 0
    for page_number, words in data["pages"]:
        for index, item in enumerate(words):
            if item.get("hyphenation"):
                continue
            if not any(ch.isalpha() for ch in item["text"]):
                continue
            words_total += 1
            result = classify(words, index, base_categories)
            if _caught(result):
                flags.append({
                    "doc": data["file"], "split": data["split"], "page": page_number, "index": index,
                    "word": item["text"], "category": result.get("category", "TYPO"), "status": result["status"],
                    "suggestion": result["suggestion"], "detail": result.get("detail", ""),
                    "context": " ".join(w["text"] for w in words[max(0, index - 5):index + 6]),
                })
    flagged_positions = {(f["page"], f["index"]) for f in flags}

    # Butir sintetis.
    outcomes = []
    for item in items:
        item = {**item, "era": group}
        words = pages.get(item["page"])
        if words is None or (item["page"], item["index"]) in flagged_positions:
            outcomes.append({**item, "gate": "skip(original flagged)"})
            continue
        shown_words = list(words)
        shown_words[item["index"]] = {**words[item["index"]], "text": item["shown"]}
        shown_norm = td.normalize_word(item["shown"])
        doc_categories = _document_categories(td, data, categories, dict_set, extra_tokens=[shown_norm])
        result = classify(shown_words, item["index"], doc_categories)
        caught = _caught(result)
        outcomes.append({
            **item,
            "caught": int(caught),
            "correct": int(caught and result["suggestion"] == item["original"]),
            "gate": "caught" if caught else _gate(td, item["shown"], result, dict_set, stemmer, doc_categories),
            "suggestion": result["suggestion"] if result else "",
            "detail": result.get("detail", "") if result else "",
        })
    return {"file": data["file"], "split": data["split"], "words": words_total, "flags": flags, "items": outcomes}


def _print_recall(outcomes: list, title: str):
    rows = [o for o in outcomes if o["gate"] != "skip(original flagged)"]
    print(f"\n== Recall {title} ({len(rows)} butir) ==")
    by_kind = defaultdict(list)
    for o in rows:
        by_kind[o["kind"]].append(o)
    header = "jenis  n     recall  saran tepat  " + "  ".join(f"{b[2]:>5}" for b in LENGTH_BUCKETS)
    print(header)
    for kind, group in list(by_kind.items()) + [("total", rows)]:
        caught = sum(o["caught"] for o in group)
        correct = sum(o["correct"] for o in group)
        per_bucket = []
        for low, high, _ in LENGTH_BUCKETS:
            sub = [o for o in group if low <= len(o["original"]) <= high]
            per_bucket.append(f"{sum(o['caught'] for o in sub) / len(sub):5.0%}" if sub else "    -")
        print(
            f"{kind:6} {len(group):5} {caught / len(group):6.1%}  {correct / max(caught, 1):10.1%}   "
            + "  ".join(per_bucket)
        )
    gates = Counter(o["gate"] for o in rows if not o["caught"])
    print("tertelan di: " + ", ".join(f"{gate} {count / len(rows):.1%}" for gate, count in gates.most_common()))


def _recall(rows: list) -> dict:
    rows = [o for o in rows if "caught" in o]
    caught = sum(o["caught"] for o in rows)
    return {
        "n": len(rows),
        "recall": round(caught / max(1, len(rows)), 4),
        "correct": round(sum(o["correct"] for o in rows) / max(1, caught), 4),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bench", type=Path, default=ROOT / "tmp" / "nonword")
    parser.add_argument("--name", required=True, help="nama run, hasil ke <bench>/runs/<name>/")
    parser.add_argument("--compare", help="run lain untuk daftar tanda baru di teks bersih")
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    items_by_doc = defaultdict(list)
    for name in ("benchmark.jsonl", "benchmark_kbbi.jsonl"):
        if not (args.bench / name).exists():
            continue
        with open(args.bench / name, encoding="utf-8") as fh:
            for line in fh:
                item = json.loads(line)
                items_by_doc[item["doc"]].append(item)
    jobs = [
        (pkl, items_by_doc.get(int(pkl.stem), []))
        for pkl in sorted((args.bench / "docs").glob("*.pkl"), key=lambda p: int(p.stem))
    ]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(run_document, jobs))

    out = args.bench / "runs" / args.name
    out.mkdir(parents=True, exist_ok=True)
    outcomes = [o for r in results for o in r["items"]]
    flags = [f for r in results for f in r["flags"]]
    all_outcomes, outcomes = outcomes, [o for o in outcomes if o["kind"] != "kbbi"]
    kbbi = [o for o in all_outcomes if o["kind"] == "kbbi"]
    words = sum(r["words"] for r in results)
    fields = ["id", "doc", "split", "page", "index", "era", "kind", "original", "shown", "caught", "correct", "gate",
              "suggestion", "detail"]
    with open(out / "items.csv", "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(all_outcomes)
    flag_fields = ["doc", "split", "page", "index", "word", "category", "status", "suggestion", "detail", "context"]
    with open(out / "clean_flags.csv", "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=flag_fields)
        writer.writeheader()
        writer.writerows(flags)

    for split in ("A", "B"):
        _print_recall([o for o in outcomes if o["split"] == split], f"split {split}")
    _print_recall(outcomes, "semua")
    eras = {era: _recall([o for o in outcomes if o["era"] == era]) for era in sorted({o["era"] for o in outcomes})}
    print("\nper era: " + "; ".join(f"{era} {r['recall']:.1%} (n={r['n']})" for era, r in eras.items()))
    if kbbi:
        _print_recall(kbbi, "typo = entri KBBI langka")
    per_status = Counter((f["category"], f["status"]) for f in flags)
    print(f"\n== Teks bersih: {words} kata, {len(flags)} tanda = {1000 * len(flags) / words:.2f} per 1.000 kata ==")
    print(", ".join(f"{c}/{s} {n}" for (c, s), n in per_status.most_common()))

    summary = {
        "words": words,
        "flags": len(flags),
        "flags_per_1000": round(1000 * len(flags) / words, 3),
        "total": _recall(outcomes),
        "eras": eras,
        "kbbi": _recall(kbbi),
        "recall": {
            kind: round(
                sum(o["caught"] for o in outcomes if o["kind"] == kind and "caught" in o)
                / max(1, sum(1 for o in outcomes if o["kind"] == kind and "caught" in o)), 4)
            for kind in sorted({o["kind"] for o in outcomes})
        },
    }
    if args.compare:
        with open(args.bench / "runs" / args.compare / "clean_flags.csv", encoding="utf-8-sig") as fh:
            before = {(r["doc"], r["page"], r["index"]) for r in csv.DictReader(fh)}
        after = {(f["doc"], str(f["page"]), str(f["index"])) for f in flags}
        new = [f for f in flags if (f["doc"], str(f["page"]), str(f["index"])) not in before]
        removed = len(before - after)
        with open(out / "new_flags.csv", "w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.DictWriter(fh, fieldnames=flag_fields + ["label"])
            writer.writeheader()
            writer.writerows(new)
        print(f"dibanding {args.compare}: +{len(new)} tanda baru ({1000 * len(new) / words:.2f} per 1.000 kata), "
              f"-{removed} hilang -> {out / 'new_flags.csv'}")
        summary.update(new_flags=len(new), removed_flags=removed)
    (out / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
