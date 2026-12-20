"""
Eksperimen kata-sah-tapi-salah (bagian B), langkah 1-2:

1. confusion set: pasangan kata Indonesia yang keduanya valid, umum di korpus
   (doc_freq >= --min-docs di corpus_lexicon.csv), dan berjarak satu huruf
   ("pasal"/"pasar", "jatuh"/"jauh", "dikenai"/"dikenal");
2. n-gram korpus di sekitar kata confusion set, dari halaman native PDF
   UU/PP/Perpres (sampel eval dikecualikan): unigram, bigram (kiri/kanan), dan
   trigram (kiri, kata, kanan).

Hasil ke --out (default tmp/realword/): confusion.json (pasangan dua arah, dipakai
benchmark), directional.json, dan ngrams.pkl.

- Pasangan di dictionary/realword_exclude.txt tidak dipakai: varian ejaan yang
  keduanya sah ("praktik"/"praktek") dan pasangan yang sama-sama lazim di
  konteks yang sama, sumber utama alarm palsu eksperimen.
- Pasangan satu arah (directional.json): token korpus yang lolos stemmer tetapi
  tidak ada di KBBI, berjarak satu huruf dari kata umum yang >= 20x lebih
  sering. Sebagian besar typo yang ter-copy-paste ("kemanan" -> keamanan,
  "menganggu" -> mengganggu); sisanya kata sah ("dipasarkan") yang konteksnya
  akan membedakan.

3. --export: tulis model ringkas untuk detektor ke dictionary/
   (realword_ngrams.npz: hash 64-bit + hitungan, n-gram dengan hitungan <
   --min-count dibuang; realword_confusion.json: pasangan + unigram).

    .venv\\Scripts\\python eval\\realword\\build_ngrams.py --exclude eval\\sample_v2.txt
    .venv\\Scripts\\python eval\\realword\\build_ngrams.py --export
"""

import argparse
import importlib.util
import json
import pickle
import sys
import warnings
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CORPUS = Path(r"D:\STEALIEN\project verificator\Peraturan_0911")
FOLDERS = ("UU", "PP", "PERPRES")
BOUNDARY = "<s>"  # awal/akhir halaman

_td = None
_resources = None
_vocab = None


def _load(vocab=None):
    global _td, _resources, _vocab
    if _td is None:
        warnings.filterwarnings("ignore")
        spec = importlib.util.spec_from_file_location("typo_detector", ROOT / "typoDetectorV0.0.py")
        _td = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_td)
        d = ROOT / "dictionary"
        dict_set, _, categories = _td.load_dictionary_with_categories(d / "kbbi.csv", d / "legal_terms.txt", d)
        _resources = (dict_set, _td.KbbiStemmer(dict_set), categories)
    if vocab is not None:
        _vocab = vocab
    return _td, _resources


def page_tokens(td, words: list) -> list:
    """Token huruf kecil satu halaman; token non-alfabet (angka, tanda baca) menjadi pemisah."""
    tokens = []
    for item in words:
        token = td.normalize_word(item["text"])
        tokens.append(token if token.isalpha() else BOUNDARY)
    return tokens


def native_pages(td, path: Path, dict_set, stemmer) -> list:
    """Daftar kata per halaman native (encoding diperbaiki, kata terpotong digabung)."""
    with td.fitz.open(path) as doc:
        pages = []
        for number, page in enumerate(doc, start=1):
            if len(page.get_text().strip()) < td.NATIVE_TEXT_THRESHOLD or td.is_ocr_text_layer(page):
                continue
            words = td.extract_words(page)
            if words:
                pages.append((number, words, "native"))
    fixes = td.learn_encoding_fixes(pages, dict_set, stemmer)
    td.apply_encoding_fixes(pages, fixes, path.name, dict_set, stemmer)
    return [(number, td.rejoin_split_words(words, dict_set, stemmer)) for number, words, _ in pages]


def count_document(args) -> tuple:
    path_str, vocab = args
    td, (dict_set, stemmer, _) = _load(vocab)
    unigram, bigram, trigram = Counter(), Counter(), Counter()
    try:
        pages = native_pages(td, Path(path_str), dict_set, stemmer)
    except Exception:  # noqa: BLE001 - PDF rusak dilewati
        return unigram, bigram, trigram
    for _, words in pages:
        tokens = [BOUNDARY] + page_tokens(td, words) + [BOUNDARY]
        for i in range(1, len(tokens) - 1):
            word = tokens[i]
            if word not in vocab:
                continue
            left, right = tokens[i - 1], tokens[i + 1]
            unigram[word] += 1
            bigram[(left, word)] += 1
            bigram[(word, right)] += 1
            trigram[(left, word, right)] += 1
    return unigram, bigram, trigram


def load_excluded_pairs(path: Path) -> set:
    """Pasangan "kata1 kata2" per baris (baris # = komentar), tanpa memperhatikan urutan."""
    pairs = set()
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            parts = line.split("#")[0].split()
            if len(parts) == 2:
                pairs.add(frozenset(parts))
    return pairs


def confusion_set(td, min_docs: int, excluded: set = frozenset()) -> dict:
    lexicon = td._load_corpus_lexicon(ROOT / "dictionary" / "corpus_lexicon.csv")
    words = {token for token, (df, valid) in lexicon.items() if df >= min_docs and valid and len(token) >= 3 and token.isalpha()}
    partners = {}
    for word in sorted(words):
        near = sorted(
            other for other in td._edits1(word)
            if other in words and other != word and frozenset((word, other)) not in excluded
        )
        if near:
            partners[word] = near
    return partners


def directional_set(td, min_docs: int, dict_set: set, excluded: set = frozenset()) -> dict:
    """Token jarang yang lolos stemmer -> kata umum berjarak satu huruf yang jauh lebih sering."""
    lexicon = td._load_corpus_lexicon(ROOT / "dictionary" / "corpus_lexicon.csv")
    common = td.common_words(lexicon)
    result = {}
    for token, (df, valid) in sorted(lexicon.items()):
        if not valid or df >= min_docs or token in dict_set or len(token) < 4 or not token.isalpha():
            continue
        targets = sorted(
            word for word in td._edits1(token) & common
            if lexicon[word][0] >= df * td.SUGGESTION_TYPO_DF_RATIO and frozenset((token, word)) not in excluded
        )
        if targets:
            result[token] = targets
    return result


def export(td, data_dir: Path, dictionary_dir: Path, min_count: int, excluded: set = frozenset()):
    """
    Model ringkas untuk detektor: hash n-gram terurut + hitungan, dan confusion
    set gabungan. Pasangan di `excluded` dibuang di sini juga, sehingga daftar
    pengecualian bisa diperbarui tanpa menghitung ulang n-gram.
    """
    import numpy as np

    with open(data_dir / "ngrams.pkl", "rb") as fh:
        ngrams = pickle.load(fh)
    partners = json.loads((data_dir / "confusion.json").read_text(encoding="utf-8"))
    directional = json.loads((data_dir / "directional.json").read_text(encoding="utf-8"))
    merged = {}
    for word in sorted(set(partners) | set(directional)):
        others = sorted(
            other for other in set(partners.get(word, [])) | set(directional.get(word, []))
            if frozenset((word, other)) not in excluded
        )
        if others:
            merged[word] = others
    arrays = {}
    for name in ("bigram", "trigram"):
        items = sorted((td.realword_key(key), count) for key, count in ngrams[name].items() if count >= min_count)
        keys = np.array([k for k, _ in items], dtype=np.uint64)
        assert len(np.unique(keys)) == len(keys), f"tabrakan hash {name}"
        arrays[f"{name}_keys"] = keys
        arrays[f"{name}_counts"] = np.array([min(c, 2**32 - 1) for _, c in items], dtype=np.uint32)
    np.savez_compressed(dictionary_dir / td.REAL_WORD_MODEL_FILE, **arrays)
    unigram = {word: count for word, count in sorted(ngrams["unigram"].items())}
    meta = {
        "source": f"{ngrams['files']} PDF UU/PP/Perpres (halaman native), eval/sample_v2.txt dikecualikan",
        "min_count": min_count,
        "pairs": len({frozenset((w, o)) for w, others in merged.items() if w in partners for o in others}),
        "excluded": len(excluded),
        "directional": len(directional),
        "bigram": len(arrays["bigram_keys"]),
        "trigram": len(arrays["trigram_keys"]),
    }
    (dictionary_dir / td.REAL_WORD_CONFUSION_FILE).write_text(
        json.dumps({"meta": meta, "partners": merged, "unigram": unigram}, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    size = (dictionary_dir / td.REAL_WORD_MODEL_FILE).stat().st_size / 1e6
    print(f"{meta} -> {dictionary_dir} ({size:.1f} MB)")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--exclude", type=Path, nargs="*", default=[])
    parser.add_argument("--out", type=Path, default=ROOT / "tmp" / "realword")
    parser.add_argument("--min-docs", type=int, default=50)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--exclude-pairs", type=Path, default=ROOT / "dictionary" / "realword_exclude.txt")
    parser.add_argument("--no-directional", action="store_true")
    parser.add_argument("--export", action="store_true", help="tulis model ringkas ke dictionary/ lalu keluar")
    parser.add_argument("--min-count", type=int, default=2, help="--export: hitungan n-gram minimal")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    args.out.mkdir(parents=True, exist_ok=True)

    td, (dict_set, _, _) = _load()
    excluded = load_excluded_pairs(args.exclude_pairs)
    if args.export:
        export(td, args.out, ROOT / "dictionary", args.min_count, excluded)
        return
    partners = confusion_set(td, args.min_docs, excluded)
    directional = {} if args.no_directional else directional_set(td, args.min_docs, dict_set, excluded)
    vocab = frozenset(partners) | frozenset(directional) | {w for targets in directional.values() for w in targets}
    (args.out / "confusion.json").write_text(json.dumps(partners, ensure_ascii=False, indent=0), encoding="utf-8")
    (args.out / "directional.json").write_text(json.dumps(directional, ensure_ascii=False, indent=0), encoding="utf-8")
    pairs = {tuple(sorted((w, o))) for w, others in partners.items() for o in others}
    print(f"confusion set: {len(pairs)} pasangan ({len(excluded)} dikecualikan), {len(directional)} satu arah, "
          f"{len(vocab)} kata", flush=True)

    excluded = set()
    for path in args.exclude:
        excluded |= {line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()}
    files = [str(p) for folder in FOLDERS for p in sorted((CORPUS / folder).rglob("*.pdf")) if str(p) not in excluded]
    unigram, bigram, trigram = Counter(), Counter(), Counter()
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for i, (u, b, t) in enumerate(pool.map(count_document, ((f, vocab) for f in files), chunksize=8), 1):
            unigram.update(u)
            bigram.update(b)
            trigram.update(t)
            if i % 500 == 0:
                print(f"{i}/{len(files)}", flush=True)
    with open(args.out / "ngrams.pkl", "wb") as fh:
        pickle.dump({"unigram": unigram, "bigram": bigram, "trigram": trigram, "files": len(files)}, fh)
    print(f"{len(files)} PDF; {sum(unigram.values())} kemunculan kata confusion set; "
          f"{len(bigram)} bigram, {len(trigram)} trigram unik -> {args.out}")


if __name__ == "__main__":
    main()
