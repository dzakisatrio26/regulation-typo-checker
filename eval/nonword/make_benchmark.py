"""
Benchmark recall typo non-word (salah ketik yang menghasilkan bukan-kata,
"dengsn" untuk dengan), langkah 1: ekstraksi dokumen hold-out + butir sintetis.

eval/gold.csv hanya berisi kandidat yang sudah ditemukan detektor, sehingga
typo yang terlewat tidak pernah terukur. Benchmark ini menyuntikkan satu typo
ke kata sah di teks asli dokumen hold-out (eval/sample_v2.txt, tidak ikut
leksikon korpus), lalu eval/nonword/run.py memeriksa apakah detektor
menangkapnya, dengan konteks dokumen yang sama seperti produksi.

- Ekstraksi memakai analyze_pdf tanpa OCR (sama dengan Vercel). Hanya halaman
  native berbahasa Indonesia yang dipakai. Hasilnya disimpan per dokumen di
  <out>/docs/<n>.pkl supaya run.py tidak perlu membaca PDF lagi.
- Posisi diambil acak dari teks asli (distribusi kata alami, termasuk kata
  3-4 huruf). Kata aslinya harus sah (dictionary/stem/leksikon korpus).
- Jenis typo: sub (ganti huruf, 70% tombol bersebelahan), del (huruf hilang),
  ins (huruf sisip, 70% tombol tetangga), dup (huruf ganda), trn (tukar dua
  huruf bersebelahan). Mutasi yang menghasilkan kata sah (exact di dictionary
  atau leksikon korpus) dicatat sebagai porsi real-word dan tidak dijadikan
  butir; itu ranah eval/realword.
- Typo yang kebetulan sama dengan entri KBBI langka ("drai" dari, "berlau"
  berlaku; tidak tercatat di leksikon korpus) ditulis terpisah ke
  benchmark_kbbi.jsonl: gerbang kamus menganggapnya sah, jadi recall-nya
  dilaporkan sendiri dan angka benchmark.jsonl tetap sebanding antar versi.
- Dokumen genap = split A, ganjil = split B (seperti eval/realword).

    .venv\\Scripts\\python eval\\nonword\\make_benchmark.py --sample eval\\sample_v2.txt
"""

import argparse
import csv
import importlib.util
import json
import pickle
import random
import re
import sys
import warnings
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KINDS = ("sub", "del", "ins", "dup", "trn")
LETTERS = "abcdefghijklmnopqrstuvwxyz"
_ROWS = ("qwertyuiop", "asdfghjkl", "zxcvbnm")
CORE_PATTERN = re.compile(r"^(\W*)(.*?)(\W*)$", flags=re.UNICODE)

_td = None
_resources = None


def load_detector():
    """Modul detektor + resource (dict_set, dict_list, stemmer, categories), sekali per proses."""
    global _td, _resources
    if _td is None:
        warnings.filterwarnings("ignore")
        spec = importlib.util.spec_from_file_location("typo_detector", ROOT / "typoDetectorV0.0.py")
        _td = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_td)
        d = ROOT / "dictionary"
        dict_set, dict_list, categories = _td.load_dictionary_with_categories(d / "kbbi.csv", d / "legal_terms.txt", d)
        _resources = (dict_set, dict_list, _td.KbbiStemmer(dict_set), categories)
    return _td, _resources


def load_corpus_lexicon() -> dict:
    lexicon = {}
    with open(ROOT / "dictionary" / "corpus_lexicon.csv", encoding="utf-8") as fh:
        next(fh)  # baris komentar
        for row in csv.DictReader(fh):
            lexicon[row["token"]] = (int(row["doc_freq"]), row["valid"] == "1")
    return lexicon


def _neighbours() -> dict:
    """Tombol bersebelahan pada keyboard QWERTY (kiri/kanan + baris atas/bawah)."""
    grid = {ch: (r, c) for r, row in enumerate(_ROWS) for c, ch in enumerate(row)}
    result = {}
    for ch, (r, c) in grid.items():
        result[ch] = [
            other for other, (r2, c2) in grid.items()
            if other != ch and abs(r - r2) <= 1 and abs(c - c2) <= 1 + (r2 != r)
        ]
    return result


NEIGHBOURS = _neighbours()


def _near(rng, ch: str) -> str:
    if ch in NEIGHBOURS and rng.random() < 0.7:
        return rng.choice(NEIGHBOURS[ch])
    return rng.choice([x for x in LETTERS if x != ch])


def mutate(rng, core: str, kind: str):
    """Satu typo pada core huruf kecil; None kalau jenis itu tidak bisa diterapkan."""
    n = len(core)
    i = rng.randrange(n)
    if kind == "sub":
        return core[:i] + _near(rng, core[i]) + core[i + 1:]
    if kind == "del":
        return core[:i] + core[i + 1:] if n > 3 else None
    if kind == "ins":
        anchor = core[min(i, n - 1)]
        return core[:i] + _near(rng, anchor) + core[i:]
    if kind == "dup":
        return core[:i] + core[i] + core[i:]
    if kind == "trn":
        candidates = [j for j in range(n - 1) if core[j] != core[j + 1]]
        if not candidates:
            return None
        j = rng.choice(candidates)
        return core[:j] + core[j + 1] + core[j] + core[j + 2:]
    raise ValueError(kind)


def apply_case(pattern: str, core: str) -> str:
    if pattern.isupper() and len(pattern) > 1:
        return core.upper()
    if pattern[:1].isupper():
        return core[:1].upper() + core[1:]
    return core


def extract_document(args) -> dict:
    """analyze_pdf tanpa OCR -> halaman native Indonesia + konteks dokumen."""
    index, path_str, out_dir = args
    td, (dict_set, dict_list, stemmer, categories) = load_detector()
    path = Path(path_str)
    try:
        with td.fitz.open(path) as doc:
            analysis = td.analyze_pdf(doc, path, dict_set, dict_list, stemmer, categories, ocr_enabled=False)
    except Exception as exc:  # noqa: BLE001
        return {"index": index, "file": path.name, "error": str(exc)}
    pages = []
    for page_number, words, source in analysis.pages:
        if source != "native":
            continue
        if td.page_language(words, dict_set, stemmer, categories) == "en":
            continue
        pages.append((page_number, words))
    data = {
        "index": index,
        "file": path.name,
        "path": path_str,
        "split": "A" if index % 2 == 0 else "B",
        "historical_era": analysis.historical_era,
        "document_names": sorted(td._signer_name_tokens(analysis.metadata_fields)),
        # Hitungan token seluruh dokumen (semua halaman, seperti analyze_pdf).
        "token_counts": Counter(td.normalize_word(item["text"]) for _, ws, _ in analysis.pages for item in ws),
        "pages": pages,
    }
    with open(Path(out_dir) / "docs" / f"{index}.pkl", "wb") as fh:
        pickle.dump(data, fh)
    words = sum(len(ws) for _, ws in pages)
    return {"index": index, "file": path.name, "pages": len(pages), "words": words}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=ROOT / "tmp" / "nonword")
    parser.add_argument("--per-kind", type=int, default=800)
    parser.add_argument("--kbbi-items", type=int, default=800, help="jumlah butir benchmark_kbbi.jsonl")
    parser.add_argument("--seed", type=int, default=20261112)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--skip-extract", action="store_true", help="pakai docs/*.pkl yang sudah ada")
    parser.add_argument(
        "--kbbi-only", action="store_true",
        help="hanya tulis benchmark_kbbi.jsonl; benchmark.jsonl dibiarkan (isinya bergeser kalau kamus berubah)",
    )
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    files = [
        line.strip() for line in args.sample.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    (args.out / "docs").mkdir(parents=True, exist_ok=True)
    if not args.skip_extract:
        jobs = [(index, path, str(args.out)) for index, path in enumerate(files)]
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            for result in pool.map(extract_document, jobs):
                if "error" in result:
                    print(f"[ERROR] {result['file']}: {result['error']}")

    td, (dict_set, _, stemmer, categories) = load_detector()
    lexicon = load_corpus_lexicon()

    def attested(token: str) -> bool:
        """Kata sah yang tertulis apa adanya: exact dictionary atau token valid leksikon korpus."""
        return token in dict_set or (token in lexicon and lexicon[token][1])

    def valid_original(token: str) -> bool:
        return attested(token) or td._is_dictionary_valid(token, dict_set, stemmer)

    positions, total_words = [], 0
    for index in range(len(files)):
        pkl = args.out / "docs" / f"{index}.pkl"
        if not pkl.exists():
            continue
        with open(pkl, "rb") as fh:
            data = pickle.load(fh)
        for page_number, words in data["pages"]:
            for i, item in enumerate(words):
                if item.get("hyphenation"):
                    continue
                lead, core, trail = CORE_PATTERN.match(item["text"]).groups()
                if not core.isalpha():
                    continue
                total_words += 1
                if len(core) >= 3 and valid_original(core.lower()):
                    positions.append((index, page_number, i, item["text"]))

    rng = random.Random(args.seed)
    rng.shuffle(positions)
    items, realword, attempts = [], Counter(), Counter()
    cursor = 0
    for kind in KINDS:
        made = 0
        while made < args.per_kind and cursor < len(positions):
            index, page_number, i, text = positions[cursor]
            cursor += 1
            lead, core, trail = CORE_PATTERN.match(text).groups()
            typo = mutate(rng, core.lower(), kind)
            if not typo or typo == core.lower():
                continue
            attempts[kind] += 1
            if attested(typo):
                realword[kind] += 1
                continue
            items.append({
                "id": len(items),
                "doc": index,
                "split": "A" if index % 2 == 0 else "B",
                "page": page_number,
                "index": i,
                "kind": kind,
                "original": core.lower(),
                "shown": lead + apply_case(core, typo) + trail,
            })
            made += 1

    if not args.kbbi_only:
        with open(args.out / "benchmark.jsonl", "w", encoding="utf-8") as fh:
            for item in items:
                fh.write(json.dumps(item, ensure_ascii=False) + "\n")
    # RNG sendiri: butir benchmark.jsonl di atas tidak berubah.
    kbbi_rng = random.Random(args.seed + 1)
    kbbi_items = []
    for _ in range(400 * args.kbbi_items):
        if len(kbbi_items) >= args.kbbi_items:
            break
        index, page_number, i, text = kbbi_rng.choice(positions)
        lead, core, trail = CORE_PATTERN.match(text).groups()
        typo = mutate(kbbi_rng, core.lower(), kbbi_rng.choice(KINDS))
        if not typo or typo == core.lower() or typo not in dict_set or typo in lexicon:
            continue
        kbbi_items.append({
            "id": f"kbbi-{len(kbbi_items)}", "doc": index, "split": "A" if index % 2 == 0 else "B",
            "page": page_number, "index": i, "kind": "kbbi", "original": core.lower(),
            "shown": lead + apply_case(core, typo) + trail,
        })
    with open(args.out / "benchmark_kbbi.jsonl", "w", encoding="utf-8") as fh:
        for item in kbbi_items:
            fh.write(json.dumps(item, ensure_ascii=False) + "\n")
    if args.kbbi_only:
        print(f"{len(kbbi_items)} butir -> {args.out / 'benchmark_kbbi.jsonl'}")
        return
    stats = {
        "kbbi_items": len(kbbi_items),
        "documents": len(files),
        "words": total_words,
        "eligible_positions": len(positions),
        "items": Counter(item["kind"] for item in items),
        # Porsi mutasi yang kebetulan menjadi kata sah (tidak bisa ditangkap kamus).
        "realword_share": {kind: round(realword[kind] / attempts[kind], 3) for kind in KINDS if attempts[kind]},
        "seed": args.seed,
    }
    (args.out / "benchmark_stats.json").write_text(json.dumps(stats, indent=1), encoding="utf-8")
    print(json.dumps(stats, indent=1))


if __name__ == "__main__":
    main()
