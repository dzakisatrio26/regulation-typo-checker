"""
Eksperimen kata-sah-tapi-salah (bagian B), langkah 1-2:

1. confusion set: pasangan kata Indonesia yang keduanya valid, umum di korpus
   (doc_freq >= --min-docs di corpus_lexicon.csv), dan berjarak satu huruf
   ("pasal"/"pasar", "jatuh"/"jauh", "dikenai"/"dikenal");
2. n-gram korpus di sekitar kata confusion set, dari halaman native PDF
   UU/PP/Perpres (sampel eval dikecualikan): unigram, bigram (kiri/kanan), dan
   trigram (kiri, kata, kanan).

Hasil ke --out (default tmp/realword/): confusion.json dan ngrams.pkl.

    .venv\\Scripts\\python eval\\realword\\build_ngrams.py --exclude eval\\sample_v2.txt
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


def confusion_set(td, min_docs: int) -> dict:
    lexicon = td._load_corpus_lexicon(ROOT / "dictionary" / "corpus_lexicon.csv")
    words = {token for token, (df, valid) in lexicon.items() if df >= min_docs and valid and len(token) >= 3 and token.isalpha()}
    partners = {}
    for word in sorted(words):
        near = sorted(other for other in td._edits1(word) if other in words and other != word)
        if near:
            partners[word] = near
    return partners


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--exclude", type=Path, nargs="*", default=[])
    parser.add_argument("--out", type=Path, default=ROOT / "tmp" / "realword")
    parser.add_argument("--min-docs", type=int, default=50)
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    args.out.mkdir(parents=True, exist_ok=True)

    td, _ = _load()
    partners = confusion_set(td, args.min_docs)
    vocab = frozenset(partners)
    (args.out / "confusion.json").write_text(json.dumps(partners, ensure_ascii=False, indent=0), encoding="utf-8")
    pairs = {tuple(sorted((w, o))) for w, others in partners.items() for o in others}
    print(f"confusion set: {len(pairs)} pasangan, {len(vocab)} kata", flush=True)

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
