"""
Bangun statistik korpus V2 dari folder Peraturan_0911 (UU, PP, PERPRES).

Hanya halaman ber-text layer ketikan yang dihitung (halaman OCR dan scan
dengan text layer OCR tak terlihat dilewati), supaya salah baca OCR yang
berulang lintas dokumen ("tndonesia") tidak ikut dianggap kosakata. Kata
diambil setelah perbaikan encoding dan penggabungan kata terpotong, sama
seperti pipeline deteksi.

Output (di --dictionary):
- corpus_lexicon.csv : token, doc_freq, total_freq, first_year, last_year,
  years (jumlah tahun berbeda), valid (dikenali dictionary + stemmer) untuk
  token dengan doc_freq >= --min-docs.
- corpus_bigrams.csv : pasangan "di X"/"ke X" (kata depan + kata berikutnya)
  dengan doc_freq-nya, dasar deteksi "di ubah" vs "diubah".
- corpus_terms.txt   : token tak dikenal dictionary yang lolos syarat leksikon
  korpus (dimuat typoDetectorV0.0.py sebagai kosakata valid).

PDF di --exclude (mis. eval/sample_v2.txt) tidak dibaca supaya evaluasi tetap
hold-out.

    .venv\\Scripts\\python build_corpus_lexicon.py --exclude eval\\sample_v2.txt
"""

import argparse
import csv
import importlib.util
import sys
import warnings
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CORPUS = Path(r"D:\STEALIEN\project verificator\Peraturan_0911")
FOLDERS = ("UU", "PP", "PERPRES")
ENGLISH_FOLDER = "TERJEMAHAN"
ENGLISH_MIN_DOCS = 3
ENGLISH_COMMON_DOCS = 5
PREPOSITIONS = ("di", "ke")
LEXICON_COLUMNS = ["token", "doc_freq", "total_freq", "first_year", "last_year", "years", "valid"]

_td = None
_resources = None


def _load():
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


def scan_document(path_str: str) -> tuple:
    """(year, Counter token->freq, set pasangan (prep, X)) satu dokumen, atau None kalau gagal."""
    td, (dict_set, _, stemmer, _) = _load()
    path = Path(path_str)
    try:
        with td.fitz.open(path) as doc:
            year = td.detect_document_year(path, doc)
            pages = []
            for page_number, page in enumerate(doc, start=1):
                if len(page.get_text().strip()) < td.NATIVE_TEXT_THRESHOLD or td.is_ocr_text_layer(page):
                    continue
                words = td.extract_words(page)
                if words:
                    pages.append((page_number, words, "native"))
    except Exception:  # noqa: BLE001 - PDF rusak dilewati
        return None
    fixes = td.learn_encoding_fixes(pages, dict_set, stemmer)
    td.apply_encoding_fixes(pages, fixes, path.name, dict_set, stemmer)
    tokens = Counter()
    pairs = set()
    for _, words, _ in pages:
        normalized = [td.normalize_word(item["text"]) for item in td.rejoin_split_words(words, dict_set, stemmer)]
        for i, token in enumerate(normalized):
            if token and td._ALPHA_WORD_PATTERN.fullmatch(token):
                tokens[token] += 1
                if token in PREPOSITIONS and i + 1 < len(normalized) and normalized[i + 1].isalpha():
                    pairs.add((token, normalized[i + 1]))
    return year, tokens, pairs


def _read_list(path: Path) -> set:
    lines = path.read_text(encoding="utf-8").splitlines()
    return {line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus", type=Path, default=CORPUS)
    parser.add_argument("--dictionary", type=Path, default=ROOT / "dictionary")
    parser.add_argument("--exclude", type=Path, nargs="*", default=[])
    parser.add_argument("--min-docs", type=int, default=3, help="doc_freq minimal untuk masuk corpus_lexicon.csv")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--limit", type=int, default=0, help="Batasi jumlah PDF (uji cepat)")
    parser.add_argument(
        "--reselect", action="store_true", help="Jangan pindai korpus; hitung ulang kolom valid dan corpus_terms.txt"
    )
    parser.add_argument(
        "--english", action="store_true",
        help="Bangun english_corpus_terms.txt dari terjemahan berbahasa Inggris (folder TERJEMAHAN)",
    )
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if args.reselect:
        select(args.dictionary)
        return
    if args.english:
        build_english(args.corpus / ENGLISH_FOLDER, args.dictionary)
        return

    excluded = set()
    for path in args.exclude:
        excluded |= _read_list(path)
    files = [
        str(p) for folder in FOLDERS for p in sorted((args.corpus / folder).rglob("*.pdf")) if str(p) not in excluded
    ]
    if args.limit:
        files = files[: args.limit]
    print(f"{len(files)} PDF ({len(excluded)} dikecualikan)", flush=True)

    doc_freq, total_freq = Counter(), Counter()
    years = defaultdict(set)
    pair_freq = Counter()
    scanned = 0
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for i, result in enumerate(pool.map(scan_document, files, chunksize=8), 1):
            if result is not None:
                year, tokens, pairs = result
                scanned += 1
                doc_freq.update(tokens.keys())
                total_freq.update(tokens)
                pair_freq.update(pairs)
                if year:
                    for token in tokens:
                        years[token].add(year)
            if i % 250 == 0:
                print(f"{i}/{len(files)}", flush=True)

    args.dictionary.mkdir(parents=True, exist_ok=True)
    header = f"# {scanned} PDF native dari {args.corpus} ({', '.join(FOLDERS)}); build_corpus_lexicon.py"
    lexicon_rows = [
        [token, df, total_freq[token], min(years[token], default=""), max(years[token], default=""), len(years[token])]
        for token, df in doc_freq.most_common()
        if df >= args.min_docs
    ]
    _write_lexicon(args.dictionary / "corpus_lexicon.csv", header, lexicon_rows)
    with open(args.dictionary / "corpus_bigrams.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow([f"# {scanned} PDF native; doc_freq pasangan kata depan + kata berikutnya"])
        writer.writerow(["preposition", "word", "doc_freq"])
        writer.writerows((prep, word, df) for (prep, word), df in pair_freq.most_common() if df >= 2)
    print(f"{scanned} PDF dipindai; {len(lexicon_rows)} token di leksikon")
    select(args.dictionary)


def build_english(folder: Path, dictionary: Path) -> None:
    """
    english_corpus_terms.txt: token yang tidak dikenal kamus Inggris (SCOWL <= 80)
    maupun dictionary Indonesia, muncul di >= ENGLISH_MIN_DOCS terjemahan, dan
    tidak berjarak satu huruf dari kata Inggris yang umum di terjemahan (dipakai
    di >= ENGLISH_COMMON_DOCS dokumen) - typo berulang ("goverment") tidak ikut.
    """
    td, (dict_set, _, stemmer, categories) = _load()
    files = sorted(folder.glob("*.pdf"))
    doc_freq = Counter()
    for path in files:
        tokens = set()
        with td.fitz.open(path) as doc:
            for page in doc:
                if len(page.get_text().strip()) < td.NATIVE_TEXT_THRESHOLD:
                    continue
                for item in td.extract_words(page):
                    token = td._english_core(td.normalize_word(item["text"]))
                    if len(token) >= td.MIN_WORD_LENGTH and token.isalpha():
                        tokens.add(token)
        doc_freq.update(tokens)
    english = categories["english_full"]
    common = {token for token, df in doc_freq.items() if df >= ENGLISH_COMMON_DOCS and token in english}
    terms = sorted(
        token
        for token, df in doc_freq.items()
        if df >= ENGLISH_MIN_DOCS
        and token not in english
        and not td._is_dictionary_valid(token, dict_set, stemmer)
        and not td._near_common_word(token, {"common": common})
    )
    lines = [
        f"# Leksikon korpus terjemahan Inggris: token tak dikenal SCOWL <= 80 dan dictionary Indonesia yang",
        f"# muncul di >= {ENGLISH_MIN_DOCS} dari {len(files)} terjemahan di {folder.name}/ dan tidak berjarak satu huruf",
        "# dari kata Inggris yang umum di terjemahan. Dibuat oleh build_corpus_lexicon.py --english.",
        *terms,
    ]
    (dictionary / "english_corpus_terms.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{len(files)} terjemahan; {len(terms)} term -> {dictionary / 'english_corpus_terms.txt'}: {', '.join(terms)}")


def _write_lexicon(path: Path, header: str, rows: list) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow([header])
        writer.writerow(LEXICON_COLUMNS)
        writer.writerows(rows)


def select(dictionary: Path) -> None:
    """
    Isi kolom `valid` (token dikenali dictionary + stemmer, dipakai untuk set
    kata umum) lalu tulis ulang corpus_terms.txt. Bisa dijalankan ulang
    (--reselect) setelah aturan seleksi berubah, tanpa memindai korpus lagi.
    """
    td, (dict_set, dict_list, stemmer, categories) = _load()
    path = dictionary / "corpus_lexicon.csv"
    with open(path, encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader)[0]
        next(reader)
        rows = [row[:6] for row in reader]
    for row in rows:
        row.append(int(td._is_dictionary_valid(row[0], dict_set, stemmer)))
    _write_lexicon(path, header, rows)

    # Set kata umum dihitung ulang dari kolom valid yang baru.
    categories = {**categories, "common": td.common_words({row[0]: (int(row[1]), row[6]) for row in rows})}
    lexicon_df = {row[0]: int(row[1]) for row in rows}
    year_counts = {row[0]: int(row[5]) for row in rows}
    terms = td.select_corpus_terms(lexicon_df, year_counts, dict_set, dict_list, stemmer, categories)
    lines = [
        f"# Leksikon korpus: token tak dikenal dictionary dengan doc_freq >= {td.CORPUS_MIN_DOCS}, muncul di",
        f"# >= {td.CORPUS_MIN_YEARS} tahun berbeda, dan tidak berjarak satu huruf dari kata umum korpus.",
        f"# Sumber: corpus_lexicon.csv ({header.lstrip('# ')}).",
        "# Dibuat otomatis oleh build_corpus_lexicon.py; dikelompokkan per doc_freq.",
    ]
    previous = None
    for term in terms:
        df = lexicon_df[term]
        if df != previous:
            lines.append(f"\n# --- df={df} ---")
            previous = df
        lines.append(term)
    (dictionary / "corpus_terms.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{len(terms)} corpus term -> {dictionary / 'corpus_terms.txt'}")


if __name__ == "__main__":
    main()
