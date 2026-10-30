"""
Eksperimen kata-sah-tapi-salah (bagian B), langkah 3: benchmark sintetis dari
dokumen hold-out (eval/sample_v2.txt, tidak ikut dihitung di n-gram korpus).

Dari halaman native, posisi yang kata-nya ada di confusion set dipilih acak
(seed tetap):
- positif: kata diganti salah satu pasangannya ("pasal" -> "pasar"), seolah
  salah ketik yang kebetulan menghasilkan kata sah;
- negatif: kata dibiarkan (teks asli).
Setiap butir menyimpan konteks +-12 kata untuk IndoBERT. Dokumen dibagi dua
(split A untuk kalibrasi threshold, split B untuk pengujian) supaya angka
akhir tidak diukur pada data yang dipakai menyetel threshold.

    .venv\\Scripts\\python eval\\realword\\make_benchmark.py --sample eval\\sample_v2.txt
"""

import argparse
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_ngrams import BOUNDARY, ROOT, _load, native_pages, page_tokens  # noqa: E402

WINDOW = 12


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=ROOT / "tmp" / "realword")
    parser.add_argument("--positives", type=int, default=1000)
    parser.add_argument("--negatives", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=20261030)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    partners = json.loads((args.out / "confusion.json").read_text(encoding="utf-8"))
    td, (dict_set, stemmer, _) = _load()
    files = [
        line.strip() for line in args.sample.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    positions, total_words = [], 0
    for doc_index, path in enumerate(files):
        try:
            pages = native_pages(td, Path(path), dict_set, stemmer)
        except Exception:  # noqa: BLE001
            continue
        for number, words in pages:
            tokens = page_tokens(td, words)
            total_words += sum(token != BOUNDARY for token in tokens)
            for i, token in enumerate(tokens):
                if token in partners:
                    positions.append((doc_index, Path(path).name, number, tokens, i))

    rng = random.Random(args.seed)
    rng.shuffle(positions)
    chosen = positions[: args.positives + args.negatives]
    items = []
    for n, (doc_index, name, number, tokens, i) in enumerate(chosen):
        original = tokens[i]
        error = n < args.positives
        shown = rng.choice(partners[original]) if error else original
        items.append({
            "id": n,
            "split": "A" if doc_index % 2 == 0 else "B",
            "doc": name,
            "page": number,
            "label": int(error),
            "original": original,
            "shown": shown,
            "alternatives": partners.get(shown, []),
            "left": tokens[i - 1] if i > 0 else BOUNDARY,
            "right": tokens[i + 1] if i + 1 < len(tokens) else BOUNDARY,
            "context_left": [t for t in tokens[max(0, i - WINDOW):i] if t != BOUNDARY],
            "context_right": [t for t in tokens[i + 1:i + 1 + WINDOW] if t != BOUNDARY],
        })
    with open(args.out / "benchmark.jsonl", "w", encoding="utf-8") as fh:
        for item in items:
            fh.write(json.dumps(item, ensure_ascii=False) + "\n")
    stats = {
        "documents": len(files),
        "words": total_words,
        "confusion_positions": len(positions),
        "positions_per_1000_words": round(1000 * len(positions) / max(total_words, 1), 2),
        "positives": sum(item["label"] for item in items),
        "negatives": sum(1 - item["label"] for item in items),
        "seed": args.seed,
    }
    (args.out / "benchmark_stats.json").write_text(json.dumps(stats, indent=1), encoding="utf-8")
    print(stats)


if __name__ == "__main__":
    main()
