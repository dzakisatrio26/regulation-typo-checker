"""
Typo Detector V1 - mendeteksi typo "obvious" pada PDF berbahasa Indonesia
(text-layer maupun hasil scan lewat OCR fallback), menandai lokasinya lewat
highlight di PDF (warna sesuai confidence), dan mengekspor laporan CSV.

Lihat typo_detector_v0.md untuk spesifikasi dasar (V0).
"""

import argparse
import io
import os
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

import fitz
import pandas as pd
import pytesseract
from PIL import Image
from rapidfuzz import fuzz, process
from rapidfuzz.distance import Levenshtein
from Sastrawi.Dictionary.ArrayDictionary import ArrayDictionary
from Sastrawi.Stemmer.Stemmer import Stemmer
from Sastrawi.Stemmer.StemmerFactory import StemmerFactory

# Nilai di bawah dikalibrasi ulang dari re-analisis output smoke test V0
# (output/pmesdm02-2024-A_typos.csv - dokumen PERMEN 2024 asli yang diasumsikan
# tanpa typo nyata, dan output/1608. PP 18-1993_typos.csv - dokumen nyata yang
# mengandung typo asli "INDONSIA"->"indonesia"):
# - fuzz.ratio (RapidFuzz) berbasis indel distance (substitusi = 2 operasi), jadi
#   typo asli pada kata >=8 huruf ("Indonsia"/"INDONSIA") mendarat di ~94.1%,
#   SEDIKIT di bawah threshold HIGH lama (95) -> diturunkan ke 94.
# - False positive pada kata pendek/nama/akronim (mis. "Control"->"kontrol",
#   "MULYANA"->"maulana", "SLO"->"slot") konsisten mentok di 85.7-88.9%, TIDAK
#   PERNAH menyentuh 94%+ -> menurunkan HIGH ke 94 tidak mengikutsertakan noise ini.
# - Menaikkan REVIEW_THRESHOLD 85->88 dan MIN_WORD_LENGTH 3->5 memangkas kandidat
#   false-positive pada dokumen modern dari 26 menjadi ~4 tanpa mempengaruhi
#   deteksi typo asli di atas (keduanya lolos kedua syarat baru).
HIGH_THRESHOLD = 94
REVIEW_THRESHOLD = 88
MIN_WORD_LENGTH = 5

# Kata yang sama (dinormalisasi) muncul >= N kali dengan status HIGH dalam satu
# dokumen -> diturunkan ke REVIEW. Rasional (dikonfirmasi dari batch nyata 14 PDF
# PERMENDAG): typo asli jarang terulang identik berkali-kali; pengulangan persis
# lebih mungkin istilah yang disengaja (loanword, istilah teknis, singkatan) -
# mis. "Inventory"/"Regulatory"/"Management" yang konsisten dipakai 2x dalam satu
# dokumen tapi kebetulan fuzzy-match ke kata KBBI dengan skor HIGH. Isi 0 untuk
# matikan. Hanya menurunkan status (bukan menghapus), jadi tetap terlihat di
# CSV/PDF sebagai REVIEW (kuning), tidak hilang - typo asli yang kebetulan
# ter-copy-paste berulang pun tetap kelihatan, hanya confidence-nya diturunkan.
FREQUENCY_THRESHOLD = 2
CONTEXT_WINDOW = 2
OCR_UNCERTAIN_THRESHOLD = 75.0
# Halaman yang >= rasio ini karakternya tak terlihat (render mode 3) dianggap
# hasil scan yang diberi text layer OCR (pola PDF UU 2023-2024 di JDIH), bukan
# teks ketikan, dan diperlakukan seperti halaman OCR.
OCR_LAYER_INVISIBLE_RATIO = 0.5
OCR_SOURCES = {"ocr", "ocr_layer"}

# fuzz.ratio menghitung transposisi huruf bersebelahan sebagai 2 operasi indel,
# sehingga typo klasik seperti "Indoneisa" (9 huruf) hanya mendapat 88.9 dan
# tidak pernah mencapai HIGH. Transposisi tunggal yang menghasilkan tepat satu
# kata valid dinaikkan langsung ke HIGH, asalkan kata cukup panjang (6 huruf
# terlalu pendek: kata Inggris "single" kebetulan transposisi dari "singel").
TRANSPOSITION_MIN_LENGTH = 7
SUGGESTION_ALTERNATIVES = 3  # jumlah kandidat saran (1 utama + alternatif) di CSV

# Panjang minimal tiap bagian saat memecah token gabungan ("latarbelakang" ->
# "latar belakang") atau memeriksa bagian kata bertanda hubung. Di bawah 3
# huruf terlalu banyak potongan kebetulan valid ("se-bagaimana" lolos karena
# "se" ada di KBBI).
COMPOUND_MIN_PART_LENGTH = 3
# Bagian tengah gabungan kata berkonfiks harus lebih panjang lagi: KBBI memuat
# banyak kata 3 huruf yang langka, sehingga typo "pemakainan" sempat lolos
# sebagai pe- + "mak"+"ain" + -an.
CONFIX_MIN_PART_LENGTH = 4

# Deteksi encoding text layer yang rusak per dokumen (mis. tanda hubung
# tersimpan sebagai "Ä" sehingga "Undang-undang" terbaca "UndangÄundang").
# Karakter non-ASCII di tengah kata dicoba diganti kandidat di bawah; kalau
# >= ENCODING_VALID_RATIO token unik jadi valid, penggantian itu dipakai untuk
# seluruh dokumen. Setiap kata yang diperbaiki ditandai ENCODING_ARTIFACT.
ENCODING_MIN_TOKENS = 3
ENCODING_VALID_RATIO = 0.6
ENCODING_REPLACEMENT_CANDIDATES = ("-", "'")

# Pola salah baca OCR yang dianggap "menjelaskan" selisih token OCR dengan
# kata dictionary. Selain daftar statis di bawah, pola yang berulang pada >=
# OCR_CONFUSION_MIN_TOKENS token unik dalam satu dokumen (mis. "PF" untuk "P"
# atau "s" untuk "g" pada scan tertentu) dipelajari otomatis per dokumen.
OCR_CONFUSION_MIN_TOKENS = 3
OCR_MAX_EDIT_OPS = 2
STATIC_OCR_CONFUSIONS = {
    ("replace", *sorted(pair)) for pair in ("il", "ij", "lt", "ft", "ce", "co", "eo", "nu", "bh", "mn", "gq")
}

# Dokumen sebelum EYD (1972) memakai ejaan lama, sehingga aturan "j" -> "y"
# boleh berlaku umum, bukan hanya untuk kata di historical_terms.txt.
HISTORICAL_ERA_END_YEAR = 1972

# Leksikon korpus: token yang muncul di >= N dokumen berbeda dianggap valid.
CORPUS_MIN_DOCS = 3

HIGH_COLOR = (1, 0, 0)  # merah - kandidat typo kuat (confidence tinggi)
REVIEW_COLOR = (1, 1, 0)  # kuning - confidence rendah, perlu review manual
HISTORICAL_COLOR = (1, 0.5, 0)  # oranye - ejaan historis
FOREIGN_COLOR = (0, 0.5, 1)  # biru - istilah asing
TECHNICAL_COLOR = (0, 0.7, 0.3)  # hijau - istilah teknis
SPACING_COLOR = (1, 0.4, 0.7)  # merah muda - spasi/tanda hubung hilang
ENCODING_COLOR = (0, 0.8, 0.8)  # cyan - karakter text layer rusak
OCR_REVIEW_COLOR = (0.6, 0.2, 0.8)  # ungu - selisih OCR yang tidak dijelaskan pola salah baca
OCR_ARTIFACT_COLOR = (0.8, 0.6, 1)  # ungu muda - kemungkinan besar salah baca OCR
OCR_UNCERTAIN_COLOR = (0.5, 0.5, 0.5)  # abu-abu - OCR confidence rendah
INFO_COLOR = (0.6, 0.6, 0.6)  # abu-abu - kategori informatif lain
STATUS_COLORS = {"HIGH": HIGH_COLOR, "REVIEW": REVIEW_COLOR, "INFO": INFO_COLOR}
CATEGORY_COLORS = {
    "HISTORICAL_SPELLING": HISTORICAL_COLOR,
    "FOREIGN_TERM": FOREIGN_COLOR,
    "TECHNICAL_TERM": TECHNICAL_COLOR,
    "SPACING": SPACING_COLOR,
    "ENCODING_ARTIFACT": ENCODING_COLOR,
    "OCR_REVIEW": OCR_REVIEW_COLOR,
    "OCR_ARTIFACT": OCR_ARTIFACT_COLOR,
    "OCR_UNCERTAIN": OCR_UNCERTAIN_COLOR,
}
# Pada halaman OCR, kata yang mirip kata valid jauh lebih mungkin salah baca
# OCR daripada typo dokumen. Kategori ini tetap ada di CSV, tapi tidak
# di-highlight kecuali --show-ocr-noise.
OCR_NOISE_CATEGORIES = {"OCR_ARTIFACT", "OCR_UNCERTAIN"}
SHOW_OCR_NOISE = False

# Kandidat REVIEW yang sarannya tidak didukung kosakata dokumen itu sendiri
# (lihat _attested_suggestion). Evaluasi pada 35 PDF UU: typo asli hampir
# selalu salah ketik dari kata yang dipakai penulis di tempat lain dalam
# dokumen yang sama ("dengann", "angaran", "Repubik"), sedangkan nama diri dan
# istilah asing tidak ("Kartanegara" -> "kertanegara", "small" -> "mall").
# Tetap ada di CSV, tapi tidak di-highlight kecuali --show-unverified.
UNVERIFIED_CATEGORY = "UNVERIFIED"
SHOW_UNVERIFIED = False

# Kata fungsi bahasa Inggris sebagai sinyal konteks frasa asing ("pooling of
# interest", "the Islamic Corporation for the Development of"). Sengaja tanpa
# "a": huruf "a" adalah penanda butir di regulasi ("huruf a dan huruf b").
ENGLISH_FUNCTION_WORDS = {"the", "of", "and", "for", "in", "on", "to", "by", "with", "from", "or", "an", "at", "is"}
ACRONYM_MAX_LENGTH = 6

# Catatan margin: halaman PDF hasil diperlebar ke kanan, lalu tiap highlight
# diberi label singkat (FreeText) di kolom tambahan itu, tersambung garis
# callout ke kata yang ditandai. Keterangan lengkap ada di popup highlight.
MARGIN_NOTES = True
MARGIN_NOTE_WIDTH = 190  # pt, lebar kolom tambahan di kanan halaman
# Celah antara tepi halaman asli dan label: garis callout berjalan horizontal
# dari ujung baris sampai tepi halaman, lalu baru berbelok ke label di celah
# ini, supaya tidak melintasi teks baris lain.
MARGIN_NOTE_GUTTER = 28
MARGIN_NOTE_FONTSIZE = 6.5
MARGIN_NOTE_GAP = 2  # pt, jarak vertikal minimal antar label
MARGIN_NOTE_MAX_CHARS = 44  # per baris label; sisanya dipotong dengan "..."

# --- Konfigurasi OCR (fallback untuk halaman tanpa text layer / hasil scan) ---
OCR_LANG = "ind"
OCR_DPI = 300
NATIVE_TEXT_THRESHOLD = 20  # panjang minimal native text (karakter) sebelum jatuh ke OCR
TESSERACT_CMD = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
TESSDATA_DIR = Path(__file__).resolve().parent.parent / "tessdata"

pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD
# TESSDATA_PREFIX dipakai (bukan config="--tessdata-dir ...") karena pytesseract
# memecah config string pakai shlex mode POSIX di Windows, yang rusak oleh spasi
# pada path "project verificator" - sama seperti pola di scripts/ocrPeraturan.py.
os.environ["TESSDATA_PREFIX"] = str(TESSDATA_DIR)

# Path tujuan (file PDF tunggal ATAU folder berisi PDF) yang akan diperiksa.
# Kosongkan ("") untuk pakai folder input/ default di sebelah script ini.
# Bisa juga di-override lewat flag CLI --input (prioritas lebih tinggi dari variabel ini).
TARGET_PATH = ""

_STRIP_PATTERN = re.compile(r"^\W+|\W+$", flags=re.UNICODE)
_TRAILING_ALPHA_PATTERN = re.compile(r"[^\W\d_]+$", flags=re.UNICODE)
# Varian tanda hubung/pisah (hyphen, non-breaking hyphen, en/em dash, minus,
# soft hyphen) diseragamkan jadi "-" sebelum dicek ke dictionary.
_DASH_PATTERN = re.compile("[\u00ad\u2010\u2011\u2012\u2013\u2014\u2015\u2212]")
_MULTI_HYPHEN_PATTERN = re.compile(r"-{2,}")
_TRAILING_DASH_PATTERN = re.compile("[-\u00ad\u2010\u2011\u2012\u2013\u2014\u2015\u2212]+$")
_ALPHA_WORD_PATTERN = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)*", flags=re.UNICODE)
_ROMAN_NUMERAL_PATTERN = re.compile(r"[ivxlcdm]+")
_YEAR_PATTERN = re.compile(r"(?<!\d)((?:18|19|20)\d{2})(?!\d)")
_TITLE_YEAR_PATTERN = re.compile(r"TAHUN\s+((?:18|19|20)\d{2})(?!\d)", flags=re.IGNORECASE)

# Unsur terikat (PUEBI) yang ditulis serangkai dengan kata dasarnya, mis.
# "antarjenis", "pascapanen", "nonaktif". Gabungan ini sering tidak ada di
# wordlist KBBI tapi ejaannya benar.
BOUND_PREFIXES = (
    "adi", "aero", "antar", "anti", "audio", "awa", "bio", "dasa", "dwi", "eka", "ekstra", "geo",
    "hidro", "infra", "inter", "intra", "kontra", "maha", "makro", "mikro", "mono", "multi", "neo",
    "nir", "non", "panca", "para", "pasca", "poli", "pra", "pro", "purna", "semi", "serba", "sub",
    "super", "swa", "tele", "trans", "tri", "tuna", "ultra",
)
# Gabungan kata yang mendapat konfiks ditulis serangkai (PUEBI), mis.
# "dilipatgandakan" (di- + lipat ganda + -kan). Bentuk serangkai seperti ini
# tidak ada di wordlist KBBI yang hanya memuat entri satu token.
_CONFIX_PREFIXES = (
    "memper", "diper", "mem", "men", "meng", "meny", "me", "pem", "pen", "peng", "peny", "pe",
    "per", "ber", "ter", "di", "ke", "se",
)
_CONFIX_SUFFIXES = ("kan", "an", "i", "nya")


def _trailing_alpha(text: str) -> str:
    """
    Ambil runtun huruf di ujung akhir teks - bagian yang kemungkinan benar-benar
    menyambung ke baris berikutnya saat kata terpotong, mengabaikan prefix
    non-alfabet seperti "(BUMN/BUMD/" pada token "(BUMN/BUMD/PE" (PyMuPDF
    menganggap seluruh klaster bertanda "/" itu satu "word" karena tidak ada
    spasi, padahal bagian yang benar-benar terpotong hanya "PE" di ujungnya).
    """
    match = _TRAILING_ALPHA_PATTERN.search(text)
    return match.group(0) if match else ""


@dataclass
class TypoCandidate:
    file: str
    page: int
    original_word: str
    suggestion: str
    similarity: float
    bbox: tuple
    block: int
    line: int
    word: int
    status: str  # "HIGH" | "REVIEW" | "INFO"
    source: str = "native"  # "native" | "ocr"
    category: str = "TYPO"
    context: str = ""
    ocr_confidence: Optional[float] = None
    alternatives: str = ""  # kandidat saran lain, dipisah "|"
    detail: str = ""  # alasan klasifikasi untuk reviewer
    # Bbox per potongan untuk kata yang digabung lintas baris ("sebagai-" + "mana"):
    # highlight per potongan, bukan satu kotak gabungan yang menutupi dua baris penuh.
    bboxes: tuple = ()


class KbbiStemmer:
    """
    Gabungan dua stemmer Sastrawi: default (kamus root bawaan Sastrawi) dan yang
    berkamus dictionary proyek. Stemmer default saja gagal pada kata yang kata
    dasarnya tidak ada di kamus bawaannya (mis. "dipertanggungjawabkan"
    dikembalikan utuh karena "tanggungjawab" tidak dikenal), padahal kata
    dasarnya ada di kbbi.csv. Sebaliknya stemmer berkamus KBBI kadang berhenti
    lebih awal karena kbbi.csv juga memuat kata turunan ("pemindahan"), jadi
    keduanya dipakai: kata valid kalau salah satu hasil stem ada di dictionary.
    """

    def __init__(self, dictionary_words):
        self._stemmers = (
            StemmerFactory().create_stemmer(),
            Stemmer(ArrayDictionary(list(dictionary_words))),
        )
        self._cache = {}

    def stems(self, word: str) -> tuple:
        if word not in self._cache:
            self._cache[word] = tuple({stemmer.stem(word) for stemmer in self._stemmers})
        return self._cache[word]


def _load_word_file(path: Path) -> set:
    """Load one newline-delimited word list, treating missing optional files as empty."""
    if not path.exists():
        return set()
    with open(path, encoding="utf-8") as f:
        return {
            line.strip().lower()
            for line in f
            if line.strip() and not line.lstrip().startswith("#")
        }


def _load_replacements(path: Path) -> dict:
    """Load old=new replacement pairs from an optional tab-separated file."""
    if not path.exists():
        return {}
    replacements = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "\t" not in line:
                continue
            old, modern = (part.strip().lower() for part in line.split("\t", 1))
            if old and modern:
                replacements[old] = modern
    return replacements


def load_dictionary_with_categories(
    kbbi_path: Path, legal_terms_path: Path, dictionary_dir: Optional[Path] = None
):
    """Load base words and labeled domain dictionaries.

    The first two return values remain the legacy combined set/list. The third
    value is a mapping used by the lightweight context classifier.
    """
    words = set()
    words.update(_load_word_file(kbbi_path))
    words.update(_load_word_file(legal_terms_path))
    dictionary_dir = dictionary_dir or kbbi_path.parent
    categories = {
        "foreign": _load_word_file(dictionary_dir / "foreign_terms.txt"),
        "historical": _load_word_file(dictionary_dir / "historical_terms.txt"),
        "technical": _load_word_file(dictionary_dir / "technical_terms.txt"),
        "historical_replacements": _load_replacements(dictionary_dir / "historical_replacements.txt"),
        # Hasil --build-corpus-lexicon: valid, tapi sengaja tidak masuk dict_list
        # supaya tidak pernah dipakai sebagai saran koreksi.
        "corpus": _load_word_file(dictionary_dir / "corpus_terms.txt"),
    }
    return words, list(words), categories


def load_dictionary(kbbi_path: Path, legal_terms_path: Path):
    """Backward-compatible base dictionary loader."""
    words, word_list, _ = load_dictionary_with_categories(kbbi_path, legal_terms_path)
    return words, word_list


def _normalize_dashes(text: str) -> str:
    """Seragamkan varian tanda hubung jadi "-" dan ringkas "--" jadi "-"."""
    return _MULTI_HYPHEN_PATTERN.sub("-", _DASH_PATTERN.sub("-", text))


def normalize_word(raw: str) -> str:
    """Lowercase + strip tanda baca di awal/akhir. Teks asli tetap disimpan terpisah."""
    return _STRIP_PATTERN.sub("", _normalize_dashes(raw)).lower()


def _is_hyphen_fragment(raw_word: str) -> bool:
    """True kalau token adalah potongan kata yang diawali/diakhiri tanda hubung ("masing-")."""
    core = _normalize_dashes(raw_word).strip(" \t\"'()[]{}.,;:!?")
    return core.endswith("-") or core.startswith("-")


def extract_words(page: fitz.Page) -> list:
    """Ekstrak kata + bbox dari satu halaman menggunakan page.get_text('words')."""
    result = []
    for x0, y0, x1, y1, word, block_no, line_no, word_no in page.get_text("words"):
        result.append(
            {
                "text": word,
                "bbox": (x0, y0, x1, y1),
                "block": block_no,
                "line": line_no,
                "word": word_no,
            }
        )
    return result


def mark_italic_words(page: fitz.Page, words: list) -> None:
    """
    Tandai kata (mutasi in-place, key "italic") yang ditulis miring. PUEBI
    mewajibkan istilah asing dicetak miring (mis. "Crude Price", "lifting",
    "algae"); pada evaluasi 35 PDF UU tidak ada satu pun typo asli yang
    italic, jadi italic dipakai untuk menyaring kandidat REVIEW.
    """
    italic_rects = [
        fitz.Rect(span["bbox"])
        for block in page.get_text("dict")["blocks"]
        for line in block.get("lines", [])
        for span in line["spans"]
        if span["flags"] & 2 or any(style in span["font"].lower() for style in ("italic", "oblique"))
    ]
    for item in words:
        x0, y0, x1, y1 = item["bbox"]
        center = fitz.Point((x0 + x1) / 2, (y0 + y1) / 2)
        item["italic"] = any(center in rect for rect in italic_rects)


def is_ocr_text_layer(page: fitz.Page) -> bool:
    """
    True kalau text layer halaman sebagian besar tak terlihat (render mode 3):
    pola PDF hasil scan yang diberi lapisan teks OCR. Teksnya hasil OCR, bukan
    ketikan penulis, jadi salah baca OCR-nya ("tndonesia", "fresiden" - berulang
    di banyak UU 2023-2024) tidak boleh diperlakukan sebagai typo dokumen
    maupun masuk leksikon korpus.
    """
    total = invisible = 0
    for span in page.get_texttrace():
        count = len(span["chars"])
        total += count
        if span["type"] == 3:
            invisible += count
    return total > 0 and invisible / total >= OCR_LAYER_INVISIBLE_RATIO


def extract_words_ocr(page: fitz.Page, zoom: float, lang: str) -> list:
    """Render halaman -> gambar -> OCR (Tesseract), return bentuk sama dengan extract_words()."""
    matrix = fitz.Matrix(zoom, zoom)
    pixmap = page.get_pixmap(matrix=matrix)
    image = Image.open(io.BytesIO(pixmap.tobytes("png")))

    data = pytesseract.image_to_data(image, lang=lang, output_type=pytesseract.Output.DICT)

    result = []
    for i in range(len(data["text"])):
        text = data["text"][i].strip()
        if not text:
            continue
        if int(data["conf"][i]) < 0:
            continue  # -1 = baris struktural Tesseract (block/par/line), bukan kata

        x = data["left"][i] / zoom
        y = data["top"][i] / zoom
        w = data["width"][i] / zoom
        h = data["height"][i] / zoom

        result.append(
            {
                "text": text,
                "bbox": (x, y, x + w, y + h),
                "block": data["block_num"][i],
                "line": data["line_num"][i],
                "word": data["word_num"][i],
                "ocr_confidence": float(data["conf"][i]),
            }
        )
    return result


def learn_encoding_fixes(pages: list, dict_set: set, stemmer) -> dict:
    """
    Pelajari karakter text layer yang rusak encoding-nya dalam satu dokumen.

    Contoh nyata (uu4-1955.pdf): font dokumen memetakan glyph tanda hubung ke
    "Ä", sehingga "Undang-undang", "tiap-tiap", "peraturan-peraturan" terbaca
    "UndangÄundang" dst. Ini bukan typo penulis, jadi tidak boleh muncul
    sebagai puluhan kandidat REVIEW. Karakter non-ASCII yang diapit huruf dicoba
    diganti tiap kandidat di ENCODING_REPLACEMENT_CANDIDATES; penggantian
    dipakai kalau mayoritas token unik yang memuatnya jadi valid. Huruf
    non-ASCII yang sah (mis. "é" pada "café") tidak lolos syarat ini.

    `pages` berisi tuple (page_number, words, source); hanya halaman native
    yang dipakai. Return {karakter_lowercase: pengganti}.
    """
    tokens_by_char = defaultdict(list)
    for _, words, source in pages:
        if source != "native":
            continue
        for item in words:
            text = _normalize_dashes(item["text"])
            for pos in range(1, len(text) - 1):
                ch = text[pos]
                if ord(ch) > 127 and text[pos - 1].isalpha() and text[pos + 1].isalpha():
                    tokens_by_char[ch.lower()].append(normalize_word(text))

    fixes = {}
    for ch, tokens in tokens_by_char.items():
        if len(tokens) < ENCODING_MIN_TOKENS:
            continue
        distinct = set(tokens)
        for replacement in ENCODING_REPLACEMENT_CANDIDATES:
            valid = sum(
                1
                for token in distinct
                if _is_dictionary_valid(normalize_word(token.replace(ch, replacement)), dict_set, stemmer)
            )
            if valid / len(distinct) >= ENCODING_VALID_RATIO:
                fixes[ch] = replacement
                break
    return fixes


def _direct_encoding_repair(text: str, dict_set: set, stemmer) -> str:
    """
    Perbaikan per kata, tanpa statistik dokumen: karakter non-ASCII di tengah
    kata yang jika diganti salah satu ENCODING_REPLACEMENT_CANDIDATES langsung
    menghasilkan kata valid ("buktiÄbukti" -> "bukti-bukti"). Menangkap dokumen
    yang kemunculannya terlalu sedikit untuk dipelajari learn_encoding_fixes().
    Huruf beraksen yang sah tidak lolos ("café" -> "caf-" tidak valid).
    Return teks perbaikan, atau "" kalau tidak ada.
    """
    normalized = _normalize_dashes(text)
    for pos in range(1, len(normalized) - 1):
        ch = normalized[pos]
        if ord(ch) > 127 and normalized[pos - 1].isalpha() and normalized[pos + 1].isalpha():
            for replacement in ENCODING_REPLACEMENT_CANDIDATES:
                candidate = normalized.replace(ch, replacement)
                if _is_dictionary_valid(normalize_word(candidate), dict_set, stemmer):
                    return candidate
    return ""


def apply_encoding_fixes(
    pages: list, fixes: dict, filename: str, dict_set: Optional[set] = None, stemmer=None
) -> list:
    """
    Perbaiki kata-kata halaman native yang encoding-nya rusak (mutasi in-place;
    teks asli disimpan di "raw_text"): pakai `fixes` hasil learn_encoding_fixes(),
    lalu - kalau dict_set/stemmer diberikan - perbaikan per kata lewat
    _direct_encoding_repair(). Return satu TypoCandidate ENCODING_ARTIFACT per
    kata yang terdampak, supaya setiap lokasi terlihat di PDF (uu4-1955.pdf:
    "tuntutanÄtuntutan", "buktiÄbukti", "BadanÄbadan", ...), bukan hanya
    kemunculan pertama.
    """
    hits = []
    for page_number, words, source in pages:
        if source != "native":
            continue
        for index, item in enumerate(words):
            fixed = item["text"]
            for ch, replacement in fixes.items():
                fixed = fixed.replace(ch, replacement).replace(ch.upper(), replacement)
            if fixed == item["text"] and dict_set is not None:
                fixed = _direct_encoding_repair(item["text"], dict_set, stemmer) or fixed
            if fixed != item["text"]:
                item["raw_text"] = item["text"]
                item["text"] = fixed
                hits.append((page_number, words, index, item))

    findings = []
    for page_number, words, index, item in hits:
        broken = "".join(sorted({ch for ch in item["raw_text"] if ord(ch) > 127 and ch not in item["text"]}))
        findings.append(
            TypoCandidate(
                file=filename,
                page=page_number,
                original_word=item["raw_text"],
                suggestion=item["text"],
                similarity=100.0,
                bbox=item["bbox"],
                block=item["block"],
                line=item["line"],
                word=item["word"],
                status="INFO",
                category="ENCODING_ARTIFACT",
                context=_context_text(words, index),
                detail=f"karakter '{broken}' pada text layer rusak (encoding font); "
                f"{len(hits)} kata terdampak di dokumen ini",
            )
        )
    return findings


def _is_split_candidate(w1: dict, w2: dict, dict_set: set, stemmer) -> bool:
    """
    True kalau w1/w2 kemungkinan satu kata yang terpotong word-wrap tanpa spasi
    (mis. kolom tabel sempit): block sama, baris w2 persis +1 dari baris w1, DAN
    w1 sendiri BUKAN kata yang sudah valid di dictionary.

    Syarat "w1 belum valid sendiri" ini penting: tanpa itu, heuristik block/line
    saja akan cocok pada SETIAP wrap baris paragraf biasa (bukan hanya kolom
    tabel sempit), dan karena banyak kata Indonesia pendek (preposisi/prefiks
    seperti "di", "ke", "sumber") sudah valid sendiri sekaligus kebetulan lolos
    stem check saat digabung dengan kata berikutnya, tanpa syarat ini akan
    muncul false-merge seperti "di"+"bidang" atau "sumber"+"daya" (dua kata sah
    yang kebetulan bersebelahan di batas wrap, bukan satu kata yang terpotong).
    """
    if w1["block"] != w2["block"] or w2["line"] != w1["line"] + 1:
        return False
    norm_w1 = normalize_word(w1["text"])
    return bool(norm_w1) and not _is_dictionary_valid(norm_w1, dict_set, stemmer)


def _hyphen_join_text(w1: dict, w2: dict, dict_set: set, stemmer) -> tuple:
    """
    (gabungan, jenis) kalau w1 diakhiri tanda hubung dan hasilnya valid, atau
    ("", "") kalau tidak. Jenis: "reduplication" / "compound" (tanda hubung
    memang bagian kata) atau "hyphenation" (pemenggalan suku kata - tanda
    hubungnya harus hilang). Menangani dua pola nyata:
    - kata ulang terpotong: "masing-" + "masing" -> "masing-masing" (ganti baris
      di UU 10/2010, atau satu baris "masing- masing" di UU 18/1946);
    - pemenggalan suku kata: "pemerin-" + "tahan" -> "pemerintahan".
    Berbeda dengan _is_split_candidate, w2 boleh berada di baris yang sama, dan
    w1 tidak perlu invalid - tanda hubung di ujung token sudah sinyal yang kuat.

    Urutan cek penting: bentuk bertanda hubung hanya didahulukan kalau benar-
    benar kata ulang (entri dictionary utuh, atau kedua bagian berbagi kata
    dasar seperti "setinggi-"+"tingginya"). Kalau tidak, potongan suku kata
    yang kebetulan lolos stemming ("pemerin") akan menghasilkan "pemerin-tahan"
    alih-alih "pemerintahan".
    """
    if w1["block"] != w2["block"] or w2["line"] not in (w1["line"], w1["line"] + 1):
        return "", ""
    # Potongan kedua harus diawali huruf: "Undang-" + "…" (templat "Undang-Undang
    # Nomor …") sempat dianggap pemenggalan karena elipsis terbuang saat normalisasi.
    if not w2["text"][:1].isalpha():
        return "", ""
    head = _TRAILING_DASH_PATTERN.sub("", w1["text"])
    if head == w1["text"]:
        return "", ""
    stem_part = _trailing_alpha(head)
    if not stem_part:
        return "", ""
    left, right = normalize_word(stem_part), normalize_word(w2["text"])
    hyphenated = f"{left}-{right}"
    is_reduplication = hyphenated in dict_set or bool(set(stemmer.stems(left)) & set(stemmer.stems(right)))
    if is_reduplication and _is_dictionary_valid(hyphenated, dict_set, stemmer):
        return f"{head}-{w2['text']}", "reduplication"
    if _is_dictionary_valid(normalize_word(stem_part + w2["text"]), dict_set, stemmer):
        return head + w2["text"], "hyphenation"
    if _is_dictionary_valid(hyphenated, dict_set, stemmer):
        return f"{head}-{w2['text']}", "compound"
    return "", ""


def _build_merged_entry(w1: dict, w2: dict, text: Optional[str] = None) -> dict:
    """Gabungkan dua fragmen jadi satu entry kata (bentuk sama dengan extract_words())."""
    union = fitz.Rect(*w1["bbox"]) | fitz.Rect(*w2["bbox"])
    merged = {
        "text": text if text is not None else w1["text"] + w2["text"],
        "bbox": (union.x0, union.y0, union.x1, union.y1),
        "parts": (w1["bbox"], w2["bbox"]),
        "block": w1["block"],
        "line": w1["line"],
        "word": w1["word"],
    }
    if "raw_text" in w1 or "raw_text" in w2:
        merged["raw_text"] = w1.get("raw_text", w1["text"]) + w2.get("raw_text", w2["text"])
    if "ocr_confidence" in w1:
        merged["ocr_confidence"] = min(w1["ocr_confidence"], w2.get("ocr_confidence", w1["ocr_confidence"]))
    return merged


def rejoin_split_words(
    words: list, dict_set: set, stemmer, filename: str = "", page_number: int = 0, verbose: bool = False
) -> list:
    """
    Gabungkan kata yang terpotong word-wrap tanpa spasi dalam block yang sama
    (mis. kolom tabel sempit: "...(BUMN/BUMD/PE" lalu "RUSAHAAN" di baris
    berikutnya, padahal aslinya "PERUSAHAAN"). Harus berjalan SEBELUM
    classify_word, karena begitu kata terpotong, tiap fragmen jadi kandidat
    typo sendiri-sendiri yang menyesatkan.

    Gate penggabungan SENGAJA ketat (exact/stem dictionary match, bukan fuzzy):
    merge adalah perubahan teks senyap sebelum sempat direview manusia, jadi
    harus lebih ketat daripada deteksi typo itu sendiri.

    Scope V1: hanya pasangan 2 fragmen (bukan rantai 3+ baris) - belum ada
    bukti kasus itu di data nyata.
    """
    result = []
    i = 0
    n = len(words)
    while i < n:
        merged_text, join_kind = "", ""
        if i + 1 < n:
            merged_text, join_kind = _hyphen_join_text(words[i], words[i + 1], dict_set, stemmer)
        if not merged_text and i + 1 < n and _is_split_candidate(words[i], words[i + 1], dict_set, stemmer):
            # Cek validitas pakai runtun huruf di ujung words[i] saja (bukan
            # keseluruhan teksnya), karena PyMuPDF kadang menggabungkan klaster
            # bertanda "/" atau "(" jadi satu "word" (mis. "(BUMN/BUMD/PE") -
            # yang benar-benar tersambung ke baris berikutnya hanya suffix "PE".
            suffix = _trailing_alpha(words[i]["text"])
            merge_check_text = suffix + words[i + 1]["text"]
            normalized = normalize_word(merge_check_text)
            if suffix and normalized and _is_dictionary_valid(normalized, dict_set, stemmer):
                merged_text = words[i]["text"] + words[i + 1]["text"]
        if merged_text:
            if verbose:
                print(
                    f"[MERGE] {filename} hal.{page_number}: "
                    f"'{words[i]['text']}'+'{words[i + 1]['text']}' -> '{merged_text}'"
                )
            merged = _build_merged_entry(words[i], words[i + 1], merged_text)
            if join_kind == "hyphenation":
                # Kata valid, tapi tanda hubung pemenggalannya ikut terbawa saat PDF
                # dikonversi ke teks ("sebagai-" + "mana" -> "sebagai-mana"), jadi
                # tetap ditandai REVIEW di process_page.
                merged["hyphenation"] = _TRAILING_DASH_PATTERN.sub("-", words[i]["text"]) + words[i + 1]["text"]
            result.append(merged)
            i += 2
            continue
        result.append(words[i])
        i += 1
    return result


def _is_base_valid(normalized: str, dict_set: set, stemmer) -> bool:
    """
    True kalau `normalized` ada di dictionary langsung, atau setelah distem.
    Dictionary KBBI hanya berisi kata dasar; kata berimbuhan (di-, me-, ber-,
    ke-...-an, dst) yang valid perlu dicek lewat stemming agar tidak jadi
    false positive (mis. "dipasang" -> stem "pasang").
    """
    return normalized in dict_set or any(stem in dict_set for stem in stemmer.stems(normalized))


def _has_bound_prefix(normalized: str, dict_set: set, stemmer) -> bool:
    """True untuk unsur terikat + kata valid yang ditulis serangkai ("antarjenis")."""
    for prefix in BOUND_PREFIXES:
        rest = normalized[len(prefix):]
        if (
            normalized.startswith(prefix)
            and len(rest) >= COMPOUND_MIN_PART_LENGTH
            and _is_base_valid(rest, dict_set, stemmer)
        ):
            return True
    return False


def _split_two_words(text: str, is_valid, min_part_length: int = COMPOUND_MIN_PART_LENGTH) -> Optional[tuple]:
    """
    Pecah `text` jadi dua bagian yang sama-sama lolos `is_valid`. Kalau ada
    beberapa titik potong, pilih yang bagian terpendeknya paling panjang
    (potongan seimbang lebih mungkin dua kata sungguhan).
    """
    best = None
    best_score = 0
    for i in range(min_part_length, len(text) - min_part_length + 1):
        left, right = text[:i], text[i:]
        score = min(len(left), len(right))
        if score > best_score and is_valid(left) and is_valid(right):
            best, best_score = (left, right), score
    return best


def _is_confix_compound(normalized: str, dict_set: set) -> bool:
    """True untuk gabungan kata berkonfiks yang ditulis serangkai ("dilipatgandakan")."""
    if len(normalized) < 10 or not normalized.isalpha():
        return False
    for prefix in _CONFIX_PREFIXES:
        if not normalized.startswith(prefix):
            continue
        for suffix in _CONFIX_SUFFIXES:
            if not normalized.endswith(suffix):
                continue
            middle = normalized[len(prefix):-len(suffix)]
            if _split_two_words(middle, lambda part: part in dict_set, CONFIX_MIN_PART_LENGTH):
                return True
    return False


def _is_dictionary_valid(normalized: str, dict_set: set, stemmer) -> bool:
    """
    True kalau `normalized` adalah kata yang valid: ada di dictionary (langsung
    atau setelah distem), kata ulang/kata bertanda hubung yang tiap bagiannya
    valid ("setinggi-tingginya", "kegotong-royongan"), unsur terikat yang
    ditulis serangkai ("antarjenis"), atau gabungan kata berkonfiks
    ("dilipatgandakan").
    """
    if _is_base_valid(normalized, dict_set, stemmer):
        return True
    if "-" in normalized:
        parts = normalized.split("-")
        return all(len(part) >= COMPOUND_MIN_PART_LENGTH for part in parts) and all(
            _is_base_valid(part, dict_set, stemmer) or _has_bound_prefix(part, dict_set, stemmer)
            for part in parts
        )
    return _has_bound_prefix(normalized, dict_set, stemmer) or _is_confix_compound(normalized, dict_set)


def _historical_forms(normalized: str) -> list:
    """Return possible modern forms using Van Ophuijsen/Soewandi mappings."""
    markers = {
        "oe": "\x01",
        "tj": "\x02",
        "dj": "\x03",
        "nj": "\x04",
        "sj": "\x05",
        "ch": "\x06",
        "j": "\x07",
        "'": "\x08",
    }
    pattern = re.compile("|".join(re.escape(key) for key in markers))
    marked = pattern.sub(lambda match: markers[match.group(0)], normalized)
    forms = []
    for apostrophe_replacement in ("", "k"):
        modern = marked
        modern = modern.replace("\x01", "u")
        modern = modern.replace("\x02", "c")
        modern = modern.replace("\x03", "j")
        modern = modern.replace("\x04", "ny")
        modern = modern.replace("\x05", "sy")
        modern = modern.replace("\x06", "kh")
        modern = modern.replace("\x07", "y")
        modern = modern.replace("\x08", apostrophe_replacement)
        if modern != normalized and modern not in forms:
            forms.append(modern)
    return forms


def _historical_suggestion(
    normalized: str, dict_set: set, stemmer, categories: dict, historical_era: bool = False
) -> str:
    """
    Find a dictionary-valid modern spelling for a historical token. Aturan
    tunggal "j" -> "y" hanya berlaku umum pada dokumen pra-EYD (historical_era);
    di dokumen modern hanya untuk kata yang terdaftar di historical_terms.txt.
    """
    explicit = categories["historical_replacements"].get(normalized)
    if explicit:
        return explicit
    old_markers = ("oe", "tj", "dj", "nj", "sj", "ch", "'")
    only_j_rule = "j" in normalized and not any(marker in normalized for marker in old_markers)
    if only_j_rule and normalized not in categories["historical"]:
        if not historical_era:
            return ""
        # Aturan "j" -> "y" yang berlaku umum hanya menerima entri dictionary
        # utuh: lewat stemming, typo "mejadi" (menjadi) sempat lolos sebagai
        # ejaan lama dari "meyadi".
        return next((modern for modern in _historical_forms(normalized) if modern in dict_set), "")
    for modern in _historical_forms(normalized):
        if _is_dictionary_valid(modern, dict_set, stemmer):
            return modern
    return ""


def _transposition_suggestion(normalized: str, dict_set: set) -> str:
    """
    Kata dictionary yang hanya berselisih satu transposisi huruf bersebelahan
    ("indoneisa" -> "indonesia"), atau "" kalau tidak ada / lebih dari satu.
    Sengaja exact match saja (tanpa stemming): stemming meloloskan varian
    karangan seperti "pemakianan" (pe- + "makian" + -an) untuk typo
    "pemakainan", padahal saran yang benar "pemakaian" ditemukan fuzzy match.
    """
    if len(normalized) < TRANSPOSITION_MIN_LENGTH or not normalized.isalpha():
        return ""
    found = set()
    for i in range(len(normalized) - 1):
        a, b = normalized[i], normalized[i + 1]
        if a == b:
            continue
        variant = normalized[:i] + b + a + normalized[i + 2:]
        if variant in dict_set:
            found.add(variant)
    return found.pop() if len(found) == 1 else ""


def _missing_separator_suggestion(
    normalized: str, raw_word: str, dict_set: set, stemmer, vocabulary: Optional[set] = None
) -> str:
    """
    Token tak dikenal yang sebenarnya kata ulang tanpa tanda hubung
    ("undangundang" -> "undang-undang", harus entri dictionary utuh) atau dua
    kata tanpa spasi ("latarbelakang" -> "latar belakang"). Pemecahan spasi
    dilewati untuk token Title Case karena biasanya nama diri ("Jayapura" =
    "jaya"+"pura" bukan kesalahan spasi).

    KBBI memuat banyak kata langka, sehingga hampir semua kata panjang bisa
    dipecah jadi dua "kata valid" ("amortasi" = "amor"+"tasi", "indeksasi" =
    "indeks"+"asi"). Karena itu kedua bagian juga harus muncul sebagai kata
    tersendiri di `vocabulary` (kosakata dokumen yang sedang diperiksa); tanpa
    vocabulary, pemecahan spasi tidak dilakukan sama sekali.
    """
    if not normalized.isalpha():
        return ""
    for i in range(COMPOUND_MIN_PART_LENGTH, len(normalized) - COMPOUND_MIN_PART_LENGTH + 1):
        hyphenated = f"{normalized[:i]}-{normalized[i:]}"
        if hyphenated in dict_set:
            return hyphenated
    if vocabulary is None or normalize_word(raw_word).capitalize() == _STRIP_PATTERN.sub("", raw_word):
        return ""
    split = _split_two_words(
        normalized, lambda part: part in vocabulary and _is_base_valid(part, dict_set, stemmer)
    )
    if not split:
        return ""
    # Dua bagian identik = kata ulang tanpa tanda hubung ("barangbarang").
    return "-".join(split) if split[0] == split[1] else " ".join(split)


def _looks_like_foreign_word(normalized: str) -> bool:
    """Conservative heuristic for common English loanword morphology."""
    return (
        len(normalized) >= 6
        and normalized.isascii()
        and normalized.isalpha()
        and normalized.endswith(
            ("ing", "tion", "sion", "ment", "ness", "ity", "ive", "ous", "al")
        )
    )


def _context_text(words: list, index: int, window: int = CONTEXT_WINDOW) -> str:
    start = max(0, index - window)
    end = min(len(words), index + window + 1)
    return " ".join(normalize_word(item["text"]) for item in words[start:end] if normalize_word(item["text"]))


def _has_foreign_context(
    words: list, index: int, categories: dict, dict_set: Optional[set] = None, stemmer=None
) -> bool:
    """
    Detect a local foreign/technical context without requiring a model: a
    neighbour is a listed foreign/technical term, an English function word
    ("of", "the"), or - when dict_set/stemmer are given - a non-dictionary word
    that has English morphology ("development") or is printed in italics
    ("Crude" in "[Indonesian Crude Price"). Both checks deliberately skip valid
    Indonesian words: "tanggal" (-al) and "garing" (-ing) once made the real
    typo "Paril" (April) look like part of an English phrase.
    """
    start = max(0, index - CONTEXT_WINDOW)
    end = min(len(words), index + CONTEXT_WINDOW + 1)
    foreign_terms = categories["foreign"] | categories["technical"] | ENGLISH_FUNCTION_WORDS
    for item in words[start:end]:
        if item is words[index]:
            continue
        neighbour = normalize_word(item["text"])
        if neighbour in foreign_terms:
            return True
        # Minimal 4 huruf dan bukan angka Romawi: penanda butir miring "(iii)" di
        # sebelah typo asli "tekonologi" sempat membuatnya dianggap frasa asing.
        if (
            dict_set is not None
            and (item.get("italic") or _looks_like_foreign_word(neighbour))
            and len(neighbour) >= 4
            and not _ROMAN_NUMERAL_PATTERN.fullmatch(neighbour)
            and not _is_dictionary_valid(neighbour, dict_set, stemmer)
        ):
            return True
    return False


def _is_acronym(raw_word: str) -> bool:
    """Singkatan huruf kapital pendek ("PIPPA", "KUMKM)") - bukan kata yang bisa salah eja."""
    core = _STRIP_PATTERN.sub("", raw_word)
    return core.isalpha() and core.isupper() and len(core) <= ACRONYM_MAX_LENGTH


def _fold_accents(normalized: str) -> str:
    """Buang diakritik ("bagìan" -> "bagian")."""
    decomposed = unicodedata.normalize("NFKD", normalized)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _attested_suggestion(normalized: str, targets: list, categories: dict) -> Optional[str]:
    """
    Saran yang didukung kosakata dokumen: target fuzzy match yang memang muncul
    di dokumen, atau kata dictionary di dokumen yang mirip >= REVIEW_THRESHOLD
    (lebih tepat daripada saran KBBI global, mis. "renana" -> "rencana" yang
    dipakai di dokumen, bukan "renjana"). None kalau kosakata dokumen tidak
    tersedia (pemanggilan per kata tanpa konteks dokumen), "" kalau tidak ada
    yang mendukung.
    """
    vocabulary = categories["document_vocabulary"]
    if vocabulary is None:
        return None
    for target in targets:
        if target in vocabulary:
            return target
    document_words = categories["document_dictionary_words"]
    if document_words:
        match = process.extractOne(normalized, document_words, scorer=fuzz.ratio, score_cutoff=REVIEW_THRESHOLD)
        if match:
            return match[0]
    return ""


def _is_noise(normalized: str) -> bool:
    """Filter kata yang tidak layak dicek: terlalu pendek, numerik, atau campuran digit."""
    if len(normalized) < MIN_WORD_LENGTH:
        return True
    if any(ch.isdigit() for ch in normalized):
        return True
    return False


def classify_word(
    raw_word: str,
    dict_set: set,
    dict_list: list,
    stemmer,
    categories: Optional[dict] = None,
    words: Optional[list] = None,
    word_index: int = 0,
    historical_era: bool = False,
):
    """
    Cek satu kata terhadap dictionary. Return dict info kandidat typo jika
    HIGH/REVIEW, atau None jika valid/noise/ignore.
    """
    categories = {
        "foreign": set(),
        "historical": set(),
        "technical": set(),
        "historical_replacements": {},
        "corpus": set(),
        "document_vocabulary": None,  # diisi process_pdf: semua token dokumen yang sedang diperiksa
        "document_dictionary_words": None,  # diisi process_pdf: token dokumen yang ada di dictionary
        **(categories or {}),
    }
    normalized = normalize_word(raw_word)
    if not normalized:
        return None

    if normalized in categories["historical"]:
        return {
            "suggestion": _historical_suggestion(normalized, dict_set, stemmer, categories, historical_era),
            "similarity": 100.0,
            "status": "INFO",
            "category": "HISTORICAL_SPELLING",
        }

    if _is_dictionary_valid(normalized, dict_set, stemmer):
        return None

    if normalized in categories["corpus"]:
        return None

    if _is_noise(normalized):
        return None

    if normalized in categories["foreign"]:
        return {
            "suggestion": "",
            "similarity": 100.0,
            "status": "INFO",
            "category": "FOREIGN_TERM",
        }
    if normalized in categories["technical"]:
        return {
            "suggestion": "",
            "similarity": 100.0,
            "status": "INFO",
            "category": "TECHNICAL_TERM",
        }
    historical_suggestion = _historical_suggestion(normalized, dict_set, stemmer, categories, historical_era)
    if historical_suggestion:
        return {
            "suggestion": historical_suggestion,
            "similarity": 100.0,
            "status": "INFO",
            "category": "HISTORICAL_SPELLING",
        }
    transposed = _transposition_suggestion(normalized, dict_set)
    if transposed:
        return {
            "suggestion": transposed,
            "similarity": fuzz.ratio(normalized, transposed),
            "status": "HIGH",
            "category": "TYPO",
            "detail": "transposisi dua huruf bersebelahan",
        }
    # Potongan bertanda hubung ("masing-") bukan kata utuh, jadi akhiran
    # Inggris-nya kebetulan ("-ing") tidak boleh dijadikan bukti istilah asing.
    # Dicek sebelum pemecahan spasi supaya "drilling" tidak jadi "dril ling".
    if not _is_hyphen_fragment(raw_word) and _looks_like_foreign_word(normalized):
        return {
            "suggestion": "",
            "similarity": 100.0,
            "status": "INFO",
            "category": "FOREIGN_TERM",
        }
    separated = _missing_separator_suggestion(
        normalized, raw_word, dict_set, stemmer, categories["document_vocabulary"]
    )
    if separated:
        return {
            "suggestion": separated,
            "similarity": fuzz.ratio(normalized, separated),
            # Kata ulang tanpa tanda hubung hampir pasti salah tulis; dua kata
            # tanpa spasi masih mungkin gabungan sah yang tidak ada di KBBI.
            "status": "HIGH" if "-" in separated else "REVIEW",
            "category": "SPACING",
            "detail": "tanda hubung hilang" if "-" in separated else "spasi hilang",
        }

    folded = _fold_accents(normalized)
    if folded != normalized and _is_dictionary_valid(folded, dict_set, stemmer):
        return {
            "suggestion": folded,
            "similarity": fuzz.ratio(normalized, folded),
            "status": "REVIEW",
            "category": "TYPO",
            "detail": "huruf beraksen/diakritik",
        }

    matches = process.extract(normalized, dict_list, scorer=fuzz.ratio, limit=SUGGESTION_ALTERNATIVES)
    if not matches:
        return None

    suggestion, similarity, _ = matches[0]
    if similarity < REVIEW_THRESHOLD:
        return None  # IGNORE
    alternatives = [match[0] for match in matches[1:] if match[1] >= REVIEW_THRESHOLD]

    # Istilah asing yang kebetulan mirip kata Indonesia ("[Indonesian Crude Price"
    # -> "indonesia" 94.7, "Crude" -> "cude"): ditulis miring (PUEBI) atau berada
    # di frasa asing. Berlaku untuk HIGH maupun REVIEW, dilaporkan FOREIGN_TERM.
    item = words[word_index] if words is not None else {}
    foreign_reason = ""
    if item.get("italic"):
        foreign_reason = "ditulis miring"
    elif (
        words is not None
        and not _is_hyphen_fragment(raw_word)
        and _has_foreign_context(words, word_index, categories, dict_set, stemmer)
    ):
        foreign_reason = "berada di frasa bahasa asing"
    if foreign_reason:
        return {
            "suggestion": "",
            "similarity": 100.0,
            "status": "INFO",
            "category": "FOREIGN_TERM",
            "detail": f"{foreign_reason}; mirip kata '{suggestion}'",
        }

    if similarity >= HIGH_THRESHOLD:
        return {
            "suggestion": suggestion,
            "similarity": similarity,
            "status": "HIGH",
            "category": "TYPO",
            "alternatives": "|".join(alternatives),
        }

    # --- REVIEW: saring sinyal non-typo (dikalibrasi pada 184 kandidat REVIEW dari 35 PDF UU) ---
    if _is_acronym(raw_word):
        return None
    result = {
        "suggestion": suggestion,
        "similarity": similarity,
        "status": "REVIEW",
        "category": "TYPO",
        "alternatives": "|".join(alternatives),
    }
    attested = _attested_suggestion(normalized, [suggestion] + alternatives, categories)
    if attested:
        if attested != suggestion:
            result["alternatives"] = "|".join([suggestion] + [alt for alt in alternatives if alt != attested])
            result["suggestion"] = attested
            result["similarity"] = fuzz.ratio(normalized, attested)
    elif attested == "":
        result["status"] = "INFO"
        result["category"] = UNVERIFIED_CATEGORY
        result["detail"] = "saran tidak didukung kosakata dokumen (kemungkinan nama diri/istilah asing)"
    return result


def process_page(
    page: fitz.Page,
    page_number: int,
    filename: str,
    dict_set,
    dict_list,
    stemmer,
    words: list,
    categories: Optional[dict] = None,
    source: str = "native",
    historical_era: bool = False,
) -> list:
    """
    Proses satu halaman dari daftar kata yang sudah diekstrak (native atau OCR),
    return list TypoCandidate. Kandidat dari halaman OCR masih berkategori
    TYPO/SPACING di sini - classify_ocr_candidates() memetakannya ke kategori
    OCR_* setelah seluruh dokumen selesai (butuh statistik per dokumen).
    """
    candidates = []
    for index, item in enumerate(words):
        if item.get("hyphenation"):
            suggestion = normalize_word(item["text"])
            candidates.append(
                TypoCandidate(
                    file=filename,
                    page=page_number,
                    original_word=item["hyphenation"],
                    suggestion=suggestion,
                    similarity=fuzz.ratio(normalize_word(item["hyphenation"]), suggestion),
                    bbox=item["parts"][0],
                    block=item["block"],
                    line=item["line"],
                    word=item["word"],
                    status="REVIEW",
                    source=source,
                    category="TYPO",
                    context=_context_text(words, index),
                    detail="kata terpenggal tanda hubung; hasil konversi teks jadi "
                    f"'{item['hyphenation']}'",
                    bboxes=tuple(item["parts"]),
                )
            )
            continue
        result = classify_word(
            item["text"],
            dict_set,
            dict_list,
            stemmer,
            categories=categories,
            words=words,
            word_index=index,
            historical_era=historical_era,
        )
        if result is None:
            continue
        candidates.append(
            TypoCandidate(
                file=filename,
                page=page_number,
                original_word=item.get("raw_text", item["text"]),
                suggestion=result["suggestion"],
                similarity=result["similarity"],
                bbox=item["bbox"],
                block=item["block"],
                line=item["line"],
                word=item["word"],
                status=result["status"],
                source=source,
                category=result.get("category", "TYPO"),
                context=_context_text(words, index),
                ocr_confidence=item.get("ocr_confidence"),
                alternatives=result.get("alternatives", ""),
                detail=result.get("detail", ""),
                bboxes=tuple(item.get("parts", ())),
            )
        )
    return candidates


def _ocr_edit_signatures(token: str, target: str) -> list:
    """
    Operasi edit token OCR -> kata dictionary dalam bentuk yang bisa dihitung
    lintas kata: ("replace", a, b) dengan a/b terurut, ("delete", c) untuk
    karakter ekstra di token, ("insert", c) untuk karakter yang hilang.
    """
    signatures = []
    for tag, src, dest in Levenshtein.editops(token, target):
        if tag == "replace":
            signatures.append(("replace", *sorted((token[src], target[dest]))))
        elif tag == "delete":
            signatures.append(("delete", token[src]))
        else:
            signatures.append(("insert", target[dest]))
    return signatures


def _ocr_explanation(token: str, targets: list, confusions: set) -> str:
    """Deskripsi pola salah baca yang menjelaskan token -> salah satu target, atau ""."""
    for target in targets:
        signatures = _ocr_edit_signatures(token, target.replace(" ", ""))
        if 0 < len(signatures) <= OCR_MAX_EDIT_OPS and all(sig in confusions for sig in signatures):
            return "pola salah baca OCR: " + ", ".join(" ".join(sig) for sig in signatures)
    return ""


def classify_ocr_candidates(candidates: list) -> None:
    """
    Petakan kandidat dari halaman OCR ke kategori OCR_* (mutasi in-place).
    Kandidat OCR tidak pernah diklaim sebagai typo dokumen (status INFO):
    - OCR_ARTIFACT: selisihnya dijelaskan pola salah baca OCR (statis, atau
      dipelajari karena berulang di >= OCR_CONFUSION_MIN_TOKENS token unik pada
      dokumen ini, mis. "FPemindahan"/"PFembangunan"/"PFertahanan" -> huruf
      "f" ekstra), atau kata yang tergabung saat OCR ("LATARBELAKANG");
    - OCR_UNCERTAIN: tidak dijelaskan pola, confidence OCR rendah;
    - OCR_REVIEW: tidak dijelaskan pola dan confidence OCR tinggi - satu-satunya
      kelompok OCR yang masih mungkin typo asli dokumen, jadi tetap di-highlight.
    """
    ocr = [
        c
        for c in candidates
        if c.source in OCR_SOURCES
        and c.category in {"TYPO", "HISTORICAL_SPELLING", "SPACING", UNVERIFIED_CATEGORY}
    ]
    signature_counts = Counter()
    seen_tokens = set()
    for c in ocr:
        token = normalize_word(c.original_word)
        if c.suggestion and token not in seen_tokens:
            seen_tokens.add(token)
            signature_counts.update(set(_ocr_edit_signatures(token, c.suggestion.replace(" ", ""))))
    confusions = STATIC_OCR_CONFUSIONS | {
        sig for sig, count in signature_counts.items() if count >= OCR_CONFUSION_MIN_TOKENS
    }

    for c in ocr:
        token = normalize_word(c.original_word)
        targets = [c.suggestion] + [alt for alt in c.alternatives.split("|") if alt]
        explanation = _ocr_explanation(token, [t for t in targets if t], confusions)
        if c.category == "SPACING":
            c.category = "OCR_ARTIFACT"
            c.detail = "kata tergabung/terpisah saat OCR"
        elif explanation:
            c.category = "OCR_ARTIFACT"
            c.detail = explanation
        elif c.category == UNVERIFIED_CATEGORY:
            continue  # saran tidak didukung dokumen: tetap UNVERIFIED (tidak di-highlight)
        elif c.ocr_confidence is not None and c.ocr_confidence < OCR_UNCERTAIN_THRESHOLD:
            c.category = "OCR_UNCERTAIN"
        else:
            c.category = "OCR_REVIEW"
        c.status = "INFO"


def apply_frequency_downgrade(candidates: list, threshold: int) -> None:
    """
    Turunkan status HIGH -> REVIEW untuk kata (dinormalisasi) yang muncul >=
    threshold kali dalam dokumen yang sama. Typo asli jarang terulang identik
    berkali-kali; pengulangan persis lebih mungkin istilah yang disengaja
    (loanword, istilah teknis, singkatan). Mutasi in-place pada `candidates`.
    """
    if threshold <= 0:
        return
    high_word_counts = Counter(normalize_word(c.original_word) for c in candidates if c.status == "HIGH")
    for c in candidates:
        if c.status == "HIGH" and high_word_counts[normalize_word(c.original_word)] >= threshold:
            c.status = "REVIEW"


def _is_highlighted(candidate: TypoCandidate, show_ocr_noise: bool) -> bool:
    if candidate.category == UNVERIFIED_CATEGORY:
        return SHOW_UNVERIFIED
    return show_ocr_noise or candidate.category not in OCR_NOISE_CATEGORIES


def _candidate_color(candidate: TypoCandidate) -> tuple:
    return CATEGORY_COLORS.get(candidate.category, STATUS_COLORS.get(candidate.status, HIGH_COLOR))


def _lighten(color: tuple, keep: float) -> tuple:
    """Campur warna dengan putih; `keep` = porsi warna asli yang dipertahankan."""
    return tuple(1 - (1 - v) * keep for v in color)


def _highlight_color(candidate: TypoCandidate) -> tuple:
    """
    Versi pastel warna kategori untuk highlight. Viewer PDF menimpakan warna
    highlight ke teks (multiply) dan menebalkannya saat hover, sehingga warna
    pekat seperti biru (0, 0.5, 1) membuat teks hitam di bawahnya sulit dibaca.
    """
    return _lighten(_candidate_color(candidate), 0.5)


def _truncate(text: str, limit: int = MARGIN_NOTE_MAX_CHARS) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _note_lines(candidate: TypoCandidate) -> tuple:
    """(judul, isi) label: kategori/status, lalu kata asli -> saran."""
    header = candidate.category if candidate.status == "INFO" else f"{candidate.category} {candidate.status}"
    if candidate.suggestion:
        body = f"{candidate.original_word} -> {candidate.suggestion}"
    else:
        body = candidate.original_word
    if candidate.detail and candidate.category in {"TYPO", "SPACING"}:
        header = f"{header} ({candidate.detail})"
    return header, body


def _popup_text(candidate: TypoCandidate) -> str:
    """Keterangan lengkap untuk popup highlight."""
    header, body = _note_lines(candidate)
    lines = [header, body, f"similarity: {candidate.similarity:.1f}"]
    if candidate.alternatives:
        lines.append("alternatif: " + candidate.alternatives.replace("|", ", "))
    if candidate.ocr_confidence is not None:
        lines.append(f"confidence OCR: {candidate.ocr_confidence:.0f}")
    if candidate.detail:
        lines.append(candidate.detail)
    return "\n".join(lines)


def highlight_candidates(doc: fitz.Document, candidates: list, show_ocr_noise: bool = False) -> None:
    """Highlight candidates using category colors, with status as fallback."""
    for candidate in candidates:
        if not _is_highlighted(candidate, show_ocr_noise):
            continue
        page = doc[candidate.page - 1]
        rects = [fitz.Rect(*bbox) for bbox in candidate.bboxes] or [fitz.Rect(*candidate.bbox)]
        annot = page.add_highlight_annot(rects)
        annot.set_colors(stroke=_highlight_color(candidate))
        annot.set_info(content=_popup_text(candidate))
        annot.update()


def _stack_note_tops(desired_tops: list, note_height: float, page_height: float) -> list:
    """
    Posisi atas tiap label (urut dari atas) supaya tidak saling menimpa: label
    didorong ke bawah kalau bertabrakan, lalu seluruh tumpukan digeser ke atas
    kalau melewati batas bawah halaman.
    """
    tops = []
    next_top = 0.0
    for desired in desired_tops:
        top = max(desired, next_top)
        tops.append(top)
        next_top = top + note_height + MARGIN_NOTE_GAP
    limit = page_height - note_height
    for i in range(len(tops) - 1, -1, -1):
        tops[i] = max(0.0, min(tops[i], limit))
        limit = tops[i] - note_height - MARGIN_NOTE_GAP
    return tops


def _row_right_edge(bbox: tuple, words: list) -> float:
    """
    Ujung kanan baris visual tempat `bbox` berada: x1 kata paling kanan yang
    tumpang-tindih vertikal >= 50% dengan bbox. Dipakai sebagai titik awal
    garis callout supaya garis tidak melintasi kata lain di baris yang sama.
    """
    y0, y1 = bbox[1], bbox[3]
    right = bbox[2]
    for item in words:
        word_y0, word_y1 = item["bbox"][1], item["bbox"][3]
        overlap = min(y1, word_y1) - max(y0, word_y0)
        if overlap >= 0.5 * min(y1 - y0, word_y1 - word_y0) and item["bbox"][2] > right:
            right = item["bbox"][2]
    return right


def add_margin_notes(
    doc: fitz.Document, candidates: list, show_ocr_noise: bool = False, page_words: Optional[dict] = None
) -> None:
    """
    Perlebar halaman yang punya highlight sebanyak MARGIN_NOTE_WIDTH ke kanan,
    lalu tambahkan label singkat per highlight di kolom tersebut dengan garis
    callout. Garis dimulai dari ujung baris (bukan dari kata yang ditandai),
    berjalan horizontal sampai tepi halaman asli, lalu berbelok ke label di
    celah MARGIN_NOTE_GUTTER - sehingga tidak menutupi kata di paragraf.
    `page_words` ({nomor halaman: daftar kata}) dipakai untuk mencari ujung
    baris; tanpa itu garis dimulai dari ujung kata yang ditandai.

    Semuanya berupa anotasi + perubahan MediaBox; isi halaman asli tidak
    disentuh. Halaman berotasi dilewati (koordinat kolom kanan di halaman
    berotasi belum ditangani).
    """
    page_words = page_words or {}
    by_page = defaultdict(list)
    for candidate in candidates:
        if _is_highlighted(candidate, show_ocr_noise):
            by_page[candidate.page].append(candidate)

    line_height = MARGIN_NOTE_FONTSIZE * 1.3
    note_height = 2 * line_height + 3
    for page_number, items in by_page.items():
        page = doc[page_number - 1]
        if page.rotation:
            continue
        content_width = page.rect.width
        cropbox, mediabox = page.cropbox, page.mediabox
        page.set_mediabox(fitz.Rect(mediabox.x0, mediabox.y0, mediabox.x1 + MARGIN_NOTE_WIDTH, mediabox.y1))
        if cropbox != mediabox:
            page.set_cropbox(fitz.Rect(cropbox.x0, cropbox.y0, cropbox.x1 + MARGIN_NOTE_WIDTH, cropbox.y1))

        # Kata gabungan lintas baris berlabel di potongan pertamanya.
        anchors = {id(c): c.bboxes[0] if c.bboxes else c.bbox for c in items}
        items.sort(key=lambda c: (anchors[id(c)][1], anchors[id(c)][0]))
        desired = [(anchors[id(c)][1] + anchors[id(c)][3]) / 2 - note_height / 2 for c in items]
        tops = _stack_note_tops(desired, note_height, page.rect.height)
        words = page_words.get(page_number, [])
        x0 = content_width + MARGIN_NOTE_GUTTER
        x1 = content_width + MARGIN_NOTE_WIDTH - 4
        for candidate, top in zip(items, tops):
            rect = fitz.Rect(x0, top, x1, top + note_height)
            anchor = anchors[id(candidate)]
            mark_y = (anchor[1] + anchor[3]) / 2
            row_end = min(_row_right_edge(anchor, words) + 2, content_width)
            header, body = _note_lines(candidate)
            annot = page.add_freetext_annot(
                rect,
                f"{_truncate(header)}\n{_truncate(body)}",
                fontsize=MARGIN_NOTE_FONTSIZE,
                fontname="helv",
                text_color=(0, 0, 0),
                fill_color=_lighten(_candidate_color(candidate), 0.35),
                callout=(
                    fitz.Point(row_end, mark_y),
                    fitz.Point(content_width + 4, mark_y),
                    fitz.Point(x0, rect.y0 + note_height / 2),
                ),
                # Tanpa simbol ujung: lingkaran/panah di titik awal mengganggu
                # teks. Isi FreeText (= teks label) juga tidak boleh ditimpa
                # set_info(content=...).
                line_end=fitz.PDF_ANNOT_LE_NONE,
            )
            annot.update()


def export_csv(candidates: list, output_path: Path) -> None:
    """Ekspor kandidat typo ke CSV dengan urutan kolom sesuai spec."""
    rows = []
    for c in candidates:
        d = asdict(c)
        d.pop("bboxes")
        x0, y0, x1, y1 = d.pop("bbox")
        d["x0"], d["y0"], d["x1"], d["y1"] = x0, y0, x1, y1
        d["original"] = d.pop("original_word")
        rows.append(d)

    columns = [
        "file",
        "page",
        "original",
        "suggestion",
        "similarity",
        "x0",
        "y0",
        "x1",
        "y1",
        "status",
        "category",
        "context",
        "source",
        "ocr_confidence",
        "alternatives",
        "detail",
    ]
    df = pd.DataFrame(rows, columns=columns)
    # utf-8-sig (dengan BOM) supaya Excel di Windows membaca karakter non-ASCII
    # dengan benar (tanpa BOM, "Ä" tampil sebagai "Ã„").
    df.to_csv(output_path, index=False, encoding="utf-8-sig")


def export_summary_csv(candidates: list, output_path: Path, show_ocr_noise: bool = False) -> None:
    """
    Ringkasan per pola: token identik (dinormalisasi) dengan kategori/status/
    saran yang sama digabung jadi satu baris berisi jumlah dan daftar halaman,
    supaya reviewer cukup memutuskan sekali per pola (mis. 16 kemunculan
    "UndangÄundang" atau 13 "stratesis" hasil OCR).
    """
    groups = {}
    for c in candidates:
        key = (normalize_word(c.original_word) or c.original_word, c.category, c.status, c.suggestion)
        group = groups.setdefault(
            key,
            {
                "original": key[0],
                "suggestion": c.suggestion,
                "status": c.status,
                "category": c.category,
                "count": 0,
                "pages": [],
                "example_context": c.context,
                "highlighted": _is_highlighted(c, show_ocr_noise),
                "detail": c.detail,
            },
        )
        group["count"] += 1
        if c.page not in group["pages"]:
            group["pages"].append(c.page)

    status_order = {"HIGH": 0, "REVIEW": 1, "INFO": 2}
    rows = sorted(groups.values(), key=lambda g: (status_order.get(g["status"], 3), g["category"], -g["count"]))
    for row in rows:
        row["pages"] = ",".join(str(p) for p in row["pages"])
    columns = [
        "original", "suggestion", "status", "category", "count", "pages", "example_context", "highlighted", "detail",
    ]
    # Kolom eksplisit supaya dokumen tanpa kandidat tetap menghasilkan CSV ber-header
    # (tanpa ini file-nya kosong dan pd.read_csv gagal: "No columns to parse from file").
    pd.DataFrame(rows, columns=columns).to_csv(output_path, index=False, encoding="utf-8-sig")


def detect_document_year(pdf_path: Path, doc: fitz.Document) -> Optional[int]:
    """
    Tahun dokumen dari nama file ("uu18-1946.pdf", "UU Nomor 3 Tahun 2022-pjl.pdf"),
    atau dari pola "TAHUN 19xx" di halaman pertama. None kalau tidak ditemukan.
    """
    years = _YEAR_PATTERN.findall(pdf_path.stem)
    if years:
        return int(years[-1])
    if len(doc):
        match = _TITLE_YEAR_PATTERN.search(doc[0].get_text())
        if match:
            return int(match.group(1))
    return None


def process_pdf(
    pdf_path: Path,
    output_dir: Path,
    dict_set,
    dict_list,
    stemmer,
    categories,
    verbose: bool = False,
    ocr_enabled: bool = True,
) -> dict:
    """
    Proses satu PDF end-to-end: extract (native, fallback OCR per halaman) ->
    perbaikan encoding per dokumen -> classify -> highlight -> save.
    Return ringkasan {"status": "ok", "candidates": int, ...}.
    """
    doc = fitz.open(pdf_path)
    year = detect_document_year(pdf_path, doc)
    historical_era = year is not None and year < HISTORICAL_ERA_END_YEAR

    # Pass 1: ekstraksi seluruh halaman dulu, karena perbaikan encoding
    # dipelajari dari statistik satu dokumen penuh.
    pages = []
    pages_skipped = 0
    for page_number, page in enumerate(doc, start=1):
        native_text = page.get_text().strip()

        if len(native_text) >= NATIVE_TEXT_THRESHOLD:
            words = extract_words(page)
            source = "ocr_layer" if is_ocr_text_layer(page) else "native"
            if source == "native":
                mark_italic_words(page, words)
        elif ocr_enabled:
            try:
                words = extract_words_ocr(page, OCR_DPI / 72, OCR_LANG)
            except Exception as exc:
                if verbose:
                    print(f"[OCR ERROR] {pdf_path.name} hal.{page_number}: {exc}")
                words = []
            source = "ocr"
        else:
            words = extract_words(page)
            source = "native"

        if not words:
            pages_skipped += 1
            if verbose:
                print(f"[SKIP HAL] {pdf_path.name} hal.{page_number}: tidak ada teks (native maupun OCR)")
            continue
        pages.append((page_number, words, source))

    encoding_fixes = learn_encoding_fixes(pages, dict_set, stemmer)
    all_candidates = apply_encoding_fixes(pages, encoding_fixes, pdf_path.name, dict_set, stemmer)
    if verbose and encoding_fixes:
        print(f"[ENCODING] {pdf_path.name}: " + ", ".join(f"'{ch}' -> '{r}'" for ch, r in encoding_fixes.items()))

    # Pass 2: rejoin + klasifikasi per halaman.
    pages = [
        (
            page_number,
            rejoin_split_words(
                words, dict_set, stemmer, filename=pdf_path.name, page_number=page_number, verbose=verbose
            ),
            source,
        )
        for page_number, words, source in pages
    ]
    document_vocabulary = {normalize_word(item["text"]) for _, words, _ in pages for item in words}
    document_categories = {
        **categories,
        "document_vocabulary": document_vocabulary,
        # Kata dictionary (exact) yang dipakai di dokumen ini: dasar konfirmasi
        # saran kandidat REVIEW di _attested_suggestion.
        "document_dictionary_words": sorted(document_vocabulary & dict_set),
    }
    for page_number, words, source in pages:
        all_candidates.extend(
            process_page(
                doc[page_number - 1],
                page_number,
                pdf_path.name,
                dict_set,
                dict_list,
                stemmer,
                words=words,
                categories=document_categories,
                source=source,
                historical_era=historical_era,
            )
        )

    classify_ocr_candidates(all_candidates)
    apply_frequency_downgrade(all_candidates, FREQUENCY_THRESHOLD)
    highlight_candidates(doc, all_candidates, SHOW_OCR_NOISE)
    if MARGIN_NOTES:
        page_words = {page_number: words for page_number, words, _ in pages}
        add_margin_notes(doc, all_candidates, SHOW_OCR_NOISE, page_words)

    stem = pdf_path.stem
    checked_pdf_path = output_dir / f"{stem}_checked.pdf"
    csv_path = output_dir / f"{stem}_typos.csv"
    summary_path = output_dir / f"{stem}_summary.csv"

    doc.save(checked_pdf_path)
    doc.close()

    export_csv(all_candidates, csv_path)
    export_summary_csv(all_candidates, summary_path, SHOW_OCR_NOISE)

    high_count = sum(1 for c in all_candidates if c.status == "HIGH")
    review_count = sum(1 for c in all_candidates if c.status == "REVIEW")
    category_counts = Counter(c.category for c in all_candidates)
    highlighted_count = sum(1 for c in all_candidates if _is_highlighted(c, SHOW_OCR_NOISE))

    if verbose:
        skip_note = f", {pages_skipped} halaman dilewati" if pages_skipped else ""
        era_note = f", tahun {year}{' (ejaan lama)' if historical_era else ''}" if year else ""
        category_note = ", ".join(f"{category}={count}" for category, count in sorted(category_counts.items()))
        print(
            f"[OK] {pdf_path.name}: {len(all_candidates)} kandidat, {highlighted_count} di-highlight "
            f"(HIGH={high_count}, REVIEW={review_count}"
            f"{', ' + category_note if category_note else ''})"
            f"{era_note}{skip_note} -> {checked_pdf_path.name}, {csv_path.name}, {summary_path.name}"
        )

    return {
        "status": "ok",
        "candidates": len(all_candidates),
        "high": high_count,
        "review": review_count,
        "categories": dict(category_counts),
        "pages_skipped": pages_skipped,
    }


def build_corpus_lexicon(
    pdf_files: list,
    dict_set,
    dict_list,
    stemmer,
    categories: dict,
    output_path: Path,
    min_docs: int,
    verbose: bool = False,
) -> int:
    """
    Bangun leksikon korpus: token tak dikenal dictionary yang muncul di >=
    min_docs dokumen BERBEDA dianggap kosakata sah (istilah hukum, nama
    lembaga, kata ulang/turunan yang tidak tercakup KBBI). Typo asli bersifat
    acak dan jarang berulang lintas dokumen.

    Hanya token yang tanpa leksikon akan menjadi kandidat REVIEW berkategori
    TYPO/SPACING yang dimasukkan. Pengaman:
    - hanya halaman ber-text layer ketikan: halaman OCR maupun halaman scan
      dengan text layer OCR tak terlihat (is_ocr_text_layer) dilewati, supaya
      salah baca OCR yang berulang lintas dokumen ("tndonesia", "fresiden")
      tidak ikut dianggap valid;
    - kandidat HIGH dibuang, karena itu kemungkinan typo yang ter-copy-paste
      antar dokumen ("Undangundang");
    - ejaan lama, istilah asing, dan istilah teknis tidak dimasukkan supaya
      penanda INFO-nya (oranye/biru/hijau) tetap muncul - klasifikasi memakai
      historical_era=True agar ejaan lama korpus UU 1945-1960-an ("jang")
      dikenali;
    - token non-ASCII dibuang: biasanya hasil encoding rusak ("UndangÄundang")
      yang juga berulang di dokumen seangkatan.
    Hasilnya sebaiknya dibaca sekilas sebelum dipakai. Return jumlah term.
    """
    doc_freq = Counter()
    for pdf_path in pdf_files:
        tokens = set()
        with fitz.open(pdf_path) as doc:
            for page in doc:
                if len(page.get_text().strip()) < NATIVE_TEXT_THRESHOLD or is_ocr_text_layer(page):
                    continue
                for item in extract_words(page):
                    normalized = normalize_word(item["text"])
                    if not _is_noise(normalized) and _ALPHA_WORD_PATTERN.fullmatch(normalized):
                        tokens.add(normalized)
        doc_freq.update(tokens)
        if verbose:
            print(f"[LEXICON] {pdf_path.name}: {len(tokens)} token unik")

    base_categories = {**categories, "corpus": set()}
    terms = []
    for token, count in doc_freq.most_common():
        if count < min_docs:
            break
        if not token.isascii():
            continue
        result = classify_word(token, dict_set, dict_list, stemmer, base_categories, historical_era=True)
        if result and result["status"] == "REVIEW" and result["category"] in {"TYPO", "SPACING"}:
            terms.append((token, count))

    lines = [
        f"# Leksikon korpus: token yang muncul di >= {min_docs} dokumen berbeda ({len(pdf_files)} PDF).",
        "# Dibuat otomatis oleh typoDetectorV0.0.py --build-corpus-lexicon.",
        "# Dikelompokkan per df (jumlah dokumen yang memuat token), dari yang paling sering.",
        *(f"# sumber: {pdf_path.name}" for pdf_path in pdf_files),
    ]
    previous_count = None
    for term, count in terms:
        if count != previous_count:
            lines.append(f"\n# --- df={count} ---")
            previous_count = count
        lines.append(term)
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(terms)


def main():
    global HIGH_THRESHOLD, REVIEW_THRESHOLD, MIN_WORD_LENGTH, OCR_LANG
    global OCR_DPI, NATIVE_TEXT_THRESHOLD, FREQUENCY_THRESHOLD, OCR_UNCERTAIN_THRESHOLD, SHOW_OCR_NOISE
    global MARGIN_NOTES, SHOW_UNVERIFIED

    # PDF (terutama hasil OCR/simbol asing) bisa berisi karakter yang tidak ada
    # di codepage default console Windows (mis. minus unicode '−', huruf Sirilik).
    # Tanpa ini, print() pada kata semacam itu akan crash (UnicodeEncodeError)
    # dan menggagalkan seluruh file yang sedang diproses.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    script_dir = Path(__file__).resolve().parent

    parser = argparse.ArgumentParser(description="Typo Detector V1 untuk PDF berbahasa Indonesia")
    parser.add_argument(
        "--input",
        type=Path,
        default=None,
        help="File PDF tunggal atau folder berisi PDF. Default: variabel TARGET_PATH di source, "
        "atau folder input/ jika TARGET_PATH kosong.",
    )
    parser.add_argument("--output", type=Path, default=script_dir / "output")
    parser.add_argument("--dictionary", type=Path, default=script_dir / "dictionary")
    parser.add_argument("--kbbi", type=Path, default=None, help="Path ke kbbi.csv (default: <dictionary>/kbbi.csv)")
    parser.add_argument(
        "--legal-terms", type=Path, default=None, help="Path ke legal_terms.txt (default: <dictionary>/legal_terms.txt)"
    )
    parser.add_argument("--high-threshold", type=float, default=HIGH_THRESHOLD)
    parser.add_argument("--review-threshold", type=float, default=REVIEW_THRESHOLD)
    parser.add_argument("--min-word-len", type=int, default=MIN_WORD_LENGTH)
    parser.add_argument(
        "--frequency-threshold",
        type=int,
        default=FREQUENCY_THRESHOLD,
        help="Kata HIGH yang berulang identik >=N kali dalam satu dokumen diturunkan ke REVIEW (0 = matikan)",
    )
    parser.add_argument("--ocr-lang", type=str, default=OCR_LANG, help="Kode bahasa Tesseract, mis. 'ind' atau 'ind+eng'")
    parser.add_argument("--ocr-dpi", type=int, default=OCR_DPI, help="DPI render halaman sebelum di-OCR")
    parser.add_argument(
        "--ocr-uncertain-threshold",
        type=float,
        default=OCR_UNCERTAIN_THRESHOLD,
        help="Confidence OCR di bawah nilai ini dikategorikan OCR_UNCERTAIN (default: 75)",
    )
    parser.add_argument(
        "--native-text-threshold",
        type=int,
        default=NATIVE_TEXT_THRESHOLD,
        help="Panjang minimal native text (karakter) sebelum halaman dianggap perlu OCR",
    )
    parser.add_argument("--no-ocr", action="store_true", help="Matikan OCR fallback (halaman tanpa text layer dilewati)")
    parser.add_argument(
        "--show-ocr-noise",
        action="store_true",
        help="Highlight juga OCR_ARTIFACT/OCR_UNCERTAIN di PDF (default: hanya di CSV)",
    )
    parser.add_argument(
        "--show-unverified",
        action="store_true",
        help="Highlight juga kandidat UNVERIFIED (saran tidak didukung kosakata dokumen; default: hanya di CSV)",
    )
    parser.add_argument(
        "--no-margin-notes",
        action="store_true",
        help="Jangan tambahkan kolom keterangan di kanan halaman (highlight saja)",
    )
    parser.add_argument(
        "--build-corpus-lexicon",
        action="store_true",
        help="Bangun <dictionary>/corpus_terms.txt dari PDF di --input lalu keluar (tanpa deteksi typo)",
    )
    parser.add_argument(
        "--corpus-min-docs",
        type=int,
        default=CORPUS_MIN_DOCS,
        help="Minimal jumlah dokumen berbeda agar token masuk leksikon korpus (default: 3)",
    )
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    HIGH_THRESHOLD = args.high_threshold
    REVIEW_THRESHOLD = args.review_threshold
    MIN_WORD_LENGTH = args.min_word_len
    FREQUENCY_THRESHOLD = args.frequency_threshold
    OCR_LANG = args.ocr_lang
    OCR_DPI = args.ocr_dpi
    OCR_UNCERTAIN_THRESHOLD = args.ocr_uncertain_threshold
    NATIVE_TEXT_THRESHOLD = args.native_text_threshold
    SHOW_OCR_NOISE = args.show_ocr_noise
    MARGIN_NOTES = not args.no_margin_notes
    SHOW_UNVERIFIED = args.show_unverified

    kbbi_path = args.kbbi or (args.dictionary / "kbbi.csv")
    legal_terms_path = args.legal_terms or (args.dictionary / "legal_terms.txt")

    # Prioritas sumber path target: --input (CLI) > TARGET_PATH (variabel di source) > input/ default.
    if args.input is not None:
        target_path = args.input
    elif TARGET_PATH:
        target_path = Path(TARGET_PATH)
    else:
        target_path = script_dir / "input"

    args.output.mkdir(parents=True, exist_ok=True)

    dict_set, dict_list, dictionary_categories = load_dictionary_with_categories(
        kbbi_path, legal_terms_path, args.dictionary
    )
    stemmer = KbbiStemmer(dict_set)
    if args.verbose:
        category_counts = ", ".join(f"{name}={len(words)}" for name, words in dictionary_categories.items())
        print(f"Dictionary dimuat: {len(dict_set)} kata unik ({category_counts})")

    if not target_path.exists():
        print(f"Path tidak ditemukan: {target_path}")
        return
    elif target_path.is_file() and target_path.suffix.lower() == ".txt":
        # Daftar path PDF satu per baris (mis. dictionary/corpus_sample.txt hasil sampling),
        # baris kosong dan baris berawalan "#" diabaikan.
        lines = target_path.read_text(encoding="utf-8").splitlines()
        pdf_files = [Path(line.strip()) for line in lines if line.strip() and not line.lstrip().startswith("#")]
        missing = [path for path in pdf_files if not path.exists()]
        if missing:
            print(f"{len(missing)} file di {target_path.name} tidak ditemukan, mis. {missing[0]}")
            return
    elif target_path.is_file():
        if target_path.suffix.lower() != ".pdf":
            print(f"File bukan PDF atau daftar .txt: {target_path}")
            return
        pdf_files = [target_path]
    else:
        pdf_files = sorted(target_path.glob("*.pdf"))

    if not pdf_files:
        print(f"Tidak ada file PDF ditemukan di {target_path}")
        return

    if args.build_corpus_lexicon:
        lexicon_path = args.dictionary / "corpus_terms.txt"
        count = build_corpus_lexicon(
            pdf_files,
            dict_set,
            dict_list,
            stemmer,
            dictionary_categories,
            lexicon_path,
            args.corpus_min_docs,
            verbose=args.verbose,
        )
        print(f"Leksikon korpus: {count} term dari {len(pdf_files)} PDF -> {lexicon_path}")
        return

    processed = 0
    failed = 0
    total_candidates = 0
    total_high = 0
    total_review = 0
    total_pages_skipped = 0
    total_categories = Counter()

    for pdf_path in pdf_files:
        try:
            summary = process_pdf(
                pdf_path,
                args.output,
                dict_set,
                dict_list,
                stemmer,
                dictionary_categories,
                verbose=args.verbose,
                ocr_enabled=not args.no_ocr,
            )
        except Exception as exc:
            print(f"[ERROR] {pdf_path.name}: {exc}")
            failed += 1
            continue

        processed += 1
        total_candidates += summary["candidates"]
        total_high += summary["high"]
        total_review += summary["review"]
        total_categories.update(summary["categories"])
        total_pages_skipped += summary["pages_skipped"]

    category_note = ", ".join(f"{category}={count}" for category, count in sorted(total_categories.items()))
    print(
        f"\nSelesai. File diproses: {processed}, gagal: {failed}, "
        f"halaman dilewati (tanpa teks): {total_pages_skipped}, "
        f"total kandidat: {total_candidates} (HIGH={total_high}, REVIEW={total_review}"
        f"{', ' + category_note if category_note else ''})"
    )


if __name__ == "__main__":
    main()
