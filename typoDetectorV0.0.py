"""
Typo Detector V2 - mendeteksi typo "obvious" pada PDF berbahasa Indonesia
(text-layer maupun hasil scan lewat OCR fallback), menandai lokasinya lewat
highlight di PDF (warna sesuai confidence), dan mengekspor laporan CSV.

Lihat typo_detector_v0.md untuk spesifikasi dasar (V0).
"""

import argparse
import bisect
import csv
import io
import os
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Callable, Optional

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
# Halaman ocr_layer di-OCR ulang dengan Tesseract dan teks yang lebih baik
# yang dipakai (_better_ocr_text). Preprocessing gambar (Otsu), 400 dpi,
# tessdata_best, OCR ulang per kata, dan --user-words sudah diuji pada sampel
# yang sama dan tidak memberi perbaikan berarti (lihat README).
REOCR_TEXT_LAYER = True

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
# Era juga ditentukan dari isi: dokumen dengan >= N kata berejaan lama
# ("jang", "djuga", "oentoek") per 1.000 kata ditulis dalam ejaan aslinya
# (uu1-1945: 126, UU 1/1953: 96, PP 41/1950: 30), sedangkan salinan yang sudah
# diketik ulang dengan EYD bernilai ~0 walaupun tahunnya pra-1972. Kutipan
# judul UU lama di dokumen modern ("Propinsi Djawa Timur", UU 12/2023: 16)
# di bawah ambang. Di dokumen berejaan lama, HISTORICAL_SPELLING otentik dan
# hanya dicatat di CSV.
HISTORICAL_DENSITY_MIN = 20.0
HISTORICAL_DENSITY_MIN_TOKENS = 200
_HISTORICAL_MARKERS = ("oe", "dj", "tj", "nj", "sj")

# Leksikon korpus: token yang muncul di >= N dokumen berbeda dianggap valid.
# Untuk leksikon korpus penuh (build_corpus_lexicon.py), token juga harus muncul
# di >= CORPUS_MIN_YEARS tahun berbeda: dokumen perubahan dan pelaksananya
# menyalin teks yang sama, sehingga typo bisa berulang di beberapa dokumen
# seangkatan ("pengetahuam" di 2 dokumen), tetapi jarang lintas tahun.
CORPUS_MIN_DOCS = 3
CORPUS_MIN_YEARS = 3
# Kata dictionary yang muncul di >= N dokumen korpus dianggap "kata umum":
# kata Inggris yang hanya berselisih satu huruf darinya ("mobile"/"mobil",
# "bag"/"bagi") tidak otomatis dianggap istilah asing.
COMMON_WORD_MIN_DOCS = 100
# Kandidat tak terkonfirmasi yang berjarak satu huruf dari kata umum dianggap
# typo, asalkan muncul paling banyak N kali di dokumen: typo jarang berulang
# identik, nama tempat di tabel ("Sangata" 50x) berulang.
COMMON_TYPO_MAX_REPEATS = 2

# Spasi kontekstual (detect_context_spacing), dikalibrasi pada sampel eval:
# "di maksud" (dimaksud 3.599 dokumen vs 15), "ke empat" (612 vs 6), tetapi
# "di sesuatu" (18 vs 5) dan "di situ" (11 vs 5) sah.
SPACING_PREFIX_MIN_DOCS = 10
SPACING_PREFIX_RATIO = 20
# "didalam" (1.206 vs 294), "diatas" (1.383 vs 525); "disamping" (460 vs 363)
# dan kata kerja "didata" (7 vs 4) tidak ditandai.
SPACING_PREPOSITION_MIN_DOCS = 20
SPACING_PREPOSITION_RATIO = 2
SPACING_REDUPLICATION_MIN_DOCS = 20
# Kata fungsi yang tertulis dua kali selalu kata ganda ("dalam dalam" bukan
# kata ulang "dalam-dalam", walaupun bentuk itu ada di KBBI).
FUNCTION_WORDS = {
    "yang", "dan", "atau", "di", "ke", "dari", "dalam", "pada", "untuk", "dengan", "oleh", "ini", "itu", "tidak",
    "akan", "sebagai", "bagi", "terhadap", "atas", "serta", "tersebut", "adalah", "juga", "dapat",
}

HIGH_COLOR = (1, 0, 0)  # merah - kandidat typo kuat (confidence tinggi)
REVIEW_COLOR = (1, 1, 0)  # kuning - confidence rendah, perlu review manual
HISTORICAL_COLOR = (1, 0.5, 0)  # oranye - ejaan historis
FOREIGN_COLOR = (0, 0.5, 1)  # biru - istilah asing
TECHNICAL_COLOR = (0, 0.7, 0.3)  # hijau - istilah teknis
SPACING_COLOR = (1, 0.4, 0.7)  # merah muda - spasi/tanda hubung hilang
ENCODING_COLOR = (0, 0.8, 0.8)  # cyan - karakter text layer rusak
OCR_REVIEW_COLOR = (0.6, 0.2, 0.8)  # ungu - selisih OCR yang tidak dijelaskan pola salah baca
OCR_ARTIFACT_COLOR = (0.8, 0.6, 1)  # ungu muda - kemungkinan besar salah baca OCR
UNTRANSLATED_COLOR = (0.55, 0.85, 0.15)  # hijau limau - kata Indonesia di dokumen berbahasa Inggris
OCR_UNCERTAIN_COLOR = (0.5, 0.5, 0.5)  # abu-abu - OCR confidence rendah
INFO_COLOR = (0.6, 0.6, 0.6)  # abu-abu - kategori informatif lain
# Metadata peraturan: 3 grup warna yang sengaja tidak mirip warna kategori kata.
META_IDENTITAS_COLOR = (0.45, 0.6, 0)  # hijau zaitun - judul, jenis, nomor, tahun, tentang
META_PENETAPAN_COLOR = (0.65, 0.4, 0.1)  # cokelat - tempat/tanggal/pejabat penetapan
META_PENGUNDANGAN_COLOR = (0.15, 0.2, 0.6)  # biru navy - pengundangan, LN, TLN
METADATA_MISSING_COLOR = (0.35, 0.35, 0.35)  # abu-abu gelap - metadata wajib tidak ditemukan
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
    "UNTRANSLATED": UNTRANSLATED_COLOR,
    "META_IDENTITAS": META_IDENTITAS_COLOR,
    "META_PENETAPAN": META_PENETAPAN_COLOR,
    "META_PENGUNDANGAN": META_PENGUNDANGAN_COLOR,
    "METADATA_MISMATCH": HIGH_COLOR,
    "METADATA_MISSING": METADATA_MISSING_COLOR,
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
# Istilah asing di dalam kalimat berbahasa Inggris (naskah perjanjian dua
# bahasa) hanya dicatat di CSV: menandai setiap katanya hanya menambah noise.
ENGLISH_PASSAGE_WINDOW = 3
ENGLISH_PASSAGE_MIN_WORDS = 3

# Dokumen/halaman berbahasa Inggris (terjemahan UU di Peraturan_0911/TERJEMAHAN).
# Halaman >= ENGLISH_PAGE_MIN_WORDS kata (>= 3 huruf) dianggap berbahasa Inggris
# kalau >= ENGLISH_PAGE_RATIO katanya ada di english_words_full.txt dan lebih banyak
# dari kata yang valid di dictionary Indonesia. Pada 1.007 halaman terjemahan rasio
# Inggris >= 0,77 (median 1,00); pada 2.400 halaman dokumen Indonesia median 0,15,
# dan hanya satu halaman lampiran berbahasa Inggris (Perpres 158/2014) yang lolos.
ENGLISH_PAGE_MIN_WORDS = 40
ENGLISH_PAGE_RATIO = 0.6
UNTRANSLATED_CATEGORY = "UNTRANSLATED"
# Awalan yang di bahasa Inggris lazim ditulis dengan tanda hubung ("non-communicable").
ENGLISH_PREFIXES = {
    "non", "sub", "anti", "post", "pre", "inter", "intra", "socio", "multi", "co", "self", "cross", "semi",
    "ex", "agro", "bio", "eco", "geo", "trans", "counter", "pro", "micro", "macro", "mid", "cyber", "e", "re",
    "un", "de", "over", "under", "well", "long", "short", "high", "low", "tele", "para", "neo", "pan",
}
_ENGLISH_SUFFIX_PATTERN = re.compile(r"(?:['’]s|['’]|\((?:e?s)?\)?)$")
_ENGLISH_PART_SPLIT = re.compile(r"[-/]")
# Kata yang wajar tertulis dua kali dalam kalimat Inggris ("had had", "that that").
ENGLISH_LEGIT_REPEATS = {"had", "that"}
_QUOTE_CHARS = "\"'‘’“”"

# Nama diri (tempat, orang) yang tidak ada di KBBI: kandidat non-HIGH yang
# ditulis berhuruf awal kapital dan dikenali sebagai nama dilaporkan
# PROPER_NAME (INFO, hanya CSV). Kata HIGH tidak pernah dianggap nama, supaya
# typo "Kabupaten Bandumg" tetap terlihat.
PROPER_NAME_CATEGORY = "PROPER_NAME"
# Kata penanda nama geografis: "Kabupaten Kutai Kartanegara", "Sungai Kelay",
# "PKW Tanjung Redeb", "Long Midang". Rantai kata berhuruf kapital setelah
# penanda (maks. GEO_CHAIN_MAX kata) dianggap bagian nama.
GEO_CLASS_WORDS = {
    "provinsi", "propinsi", "kabupaten", "kab", "kota", "kotamadya", "kotapraja", "kecamatan", "distrik",
    "desa", "kelurahan", "dusun", "kampung", "nagari", "gampong", "sungai", "danau", "teluk", "pulau",
    "kepulauan", "gunung", "pegunungan", "bukit", "tanjung", "muara", "kuala", "selat", "laut", "waduk",
    "bendungan", "pelabuhan", "bandara", "bandar", "udara", "jalan", "jl", "pkw", "pksn", "pkn", "ws", "das",
    "long", "nanga", "ujung", "tanah", "kawasan", "cagar", "alam", "taman", "wilayah", "daerah", "sub", "gosong",
    "kali", "batang", "air", "lembah", "rawa",
}
GEO_CHAIN_MAX = 3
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

# --- Deteksi metadata peraturan (judul, penetapan, pengundangan, LN/TLN) ---
DETECT_METADATA = True
# Baris visual dipecah pada celah horizontal selebar ini: blok tanda tangan
# bisa sejajar dengan teks lain di kolom kiri (mis. "Salinan sesuai dengan
# aslinya"), dan anchor "Disahkan di ..." harus tetap berada di awal baris.
METADATA_COLUMN_GAP = 40  # pt
METADATA_TITLE_MAX_ROWS = 15  # batas baris blok judul (jenis s.d. akhir "tentang")
METADATA_SIGNER_MAX_ROWS = 8  # batas baris jabatan + "ttd." + nama setelah baris tanggal
# Ruang tanda tangan: baris yang terpisah dari baris jabatan sebelumnya oleh
# celah > (jarak baris normal blok itu + rasio ini x tinggi baris) adalah nama,
# walaupun jabatannya tidak diakhiri "," / "." dan tidak ada "ttd." (uu15-1946:
# "SEKRETARIS NEGARA" / <kosong> / "A.G. PRINGGODIGDO.").
METADATA_SIGNER_GAP_RATIO = 0.8
# Kata yang bbox-nya jauh lebih tinggi dari median kata di halaman DAN tidak
# jauh lebih lebar dari tingginya adalah teks miring/vertikal, mis. watermark
# diagonal djpp "ditjen Peraturan Perundang-undangan" yang terselip di blok
# tanda tangan. Judul berfont besar tetap lolos karena bbox-nya melebar.
METADATA_ROTATED_HEIGHT_RATIO = 1.4
METADATA_RECT_PADDING = 1.5  # pt, jarak kotak metadata dari teks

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
    field_label: str = ""  # nama field untuk kandidat metadata ("Nomor", "Pejabat penetapan", ...)
    # False = hanya dicatat di CSV (mis. kata di dalam paragraf berbahasa Inggris).
    highlight: bool = True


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


class _NoStemmer:
    """Pengganti KbbiStemmer untuk kamus Inggris (SCOWL sudah memuat bentuk turunan)."""

    @staticmethod
    def stems(word: str) -> tuple:
        return (word,)


NO_STEMMER = _NoStemmer()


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


def _load_corpus_lexicon(path: Path) -> dict:
    """
    token -> (doc_freq, valid) dari corpus_lexicon.csv (build_corpus_lexicon.py);
    {} kalau belum dibuat. valid = token dikenali dictionary + stemmer.
    """
    if not path.exists():
        return {}
    lexicon = {}
    with open(path, encoding="utf-8", newline="") as f:
        for row in csv.reader(f):
            if not row or row[0].startswith("#") or row[0] == "token":
                continue
            lexicon[row[0]] = (int(row[1]), len(row) > 6 and row[6] == "1")
    return lexicon


def _load_preposition_pairs(path: Path) -> dict:
    """(kata depan, kata berikutnya) -> doc_freq dari corpus_bigrams.csv; {} kalau belum dibuat."""
    if not path.exists():
        return {}
    pairs = {}
    with open(path, encoding="utf-8", newline="") as f:
        for row in csv.reader(f):
            if len(row) < 3 or row[0].startswith("#") or row[0] == "preposition":
                continue
            pairs[(row[0], row[1])] = int(row[2])
    return pairs


def common_words(lexicon: dict) -> set:
    """Kata valid (termasuk berimbuhan, "pelaksanaannya") yang muncul di >= COMMON_WORD_MIN_DOCS dokumen."""
    return {token for token, (df, valid) in lexicon.items() if df >= COMMON_WORD_MIN_DOCS and int(valid)}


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
    corpus_lexicon = _load_corpus_lexicon(dictionary_dir / "corpus_lexicon.csv")
    categories = {
        "foreign": _load_word_file(dictionary_dir / "foreign_terms.txt"),
        "historical": _load_word_file(dictionary_dir / "historical_terms.txt"),
        "technical": _load_word_file(dictionary_dir / "technical_terms.txt"),
        "historical_replacements": _load_replacements(dictionary_dir / "historical_replacements.txt"),
        # Hasil --build-corpus-lexicon: valid, tapi sengaja tidak masuk dict_list
        # supaya tidak pernah dipakai sebagai saran koreksi.
        "corpus": _load_word_file(dictionary_dir / "corpus_terms.txt"),
        # SCOWL (build_english_words.py). Tidak digabung ke dictionary: hanya
        # dipakai untuk mengenali istilah asing.
        "english": _load_word_file(dictionary_dir / "english_words.txt"),
        # Dokumen berbahasa Inggris: validitas kata (SCOWL <= 80 + nama diri), saran
        # koreksi dari english_list (<= 50), istilah korpus terjemahan, dan istilah
        # Indonesia yang lazim dipertahankan di terjemahan ("adat", "rupiah").
        "english_full": _load_word_file(dictionary_dir / "english_words_full.txt"),
        "english_corpus": _load_word_file(dictionary_dir / "english_corpus_terms.txt"),
        "untranslated_ok": _load_word_file(dictionary_dir / "untranslated_terms.txt"),
        # Token nama wilayah administratif (build_wilayah.py), untuk PROPER_NAME.
        "wilayah": _load_word_file(dictionary_dir / "wilayah.txt"),
        "common": common_words(corpus_lexicon),
        "common_df": {token: df for token, (df, _) in corpus_lexicon.items()},
        "preposition_pairs": _load_preposition_pairs(dictionary_dir / "corpus_bigrams.csv"),
    }
    # dict_list diurutkan: urutan set berubah antar proses Python (hash acak), dan
    # saran fuzzy yang skornya seri mengikuti urutan itu - hasil CLI dan web
    # untuk PDF yang sama sempat berbeda ("pengembarlgan" -> pengembangan/pengembalian).
    # Daftar saran koreksi dokumen berbahasa Inggris, terurut dengan alasan yang sama.
    categories["english_list"] = sorted(categories["english"])
    return words, sorted(words), categories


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


def _dutch_forms(normalized: str) -> list:
    """
    Bentuk modern dari ejaan serapan Belanda yang lazim di dokumen pra-EYD:
    "legislatief" -> legislatif, "personeel" -> personel, "otonoom" -> otonom,
    "effektif" -> efektif, "propaedeuse" -> propedeuse, "tarief" -> tarif.
    Sengaja terbatas pada pola khas Belanda (akhiran, "ae", "ph", konsonan
    ganda di tengah kata selain "nn"), supaya salah ketik huruf ganda
    ("daari", "pembanngunan", "ssampai") tetap terdeteksi sebagai typo.
    """
    modern = re.sub(r"(?:ief|iil|eel|aal|oom|oog)$", lambda m: m.group(0)[0] + m.group(0)[2], normalized)
    modern = modern.replace("ae", "e").replace("ph", "f")
    modern = re.sub(r"(?<=\w)([bcdfgklmprst])\1", r"\1", modern)
    return [modern] if modern != normalized else []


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
    if historical_era:
        return next((modern for modern in _dutch_forms(normalized) if modern in dict_set), "")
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


def _edits1(word: str) -> set:
    """Semua string berjarak satu operasi (hapus, sisip, ganti, tukar bersebelahan) dari word."""
    letters = "abcdefghijklmnopqrstuvwxyz"
    splits = [(word[:i], word[i:]) for i in range(len(word) + 1)]
    return (
        {left + right[1:] for left, right in splits if right}
        | {left + right[1] + right[0] + right[2:] for left, right in splits if len(right) > 1}
        | {left + ch + right[1:] for left, right in splits if right for ch in letters}
        | {left + ch + right for left, right in splits for ch in letters}
    )


def _is_english_word(normalized: str, categories: dict) -> bool:
    """
    Kata (atau setiap bagian kata bertanda hubung, "cost-accounting") ada di
    wordlist Inggris, dan bukan salah ketik satu huruf dari kata Indonesia yang
    umum di korpus: "mobile" (mobil) atau "tangle" (tanggal?) tetap diperiksa
    sebagai typo, kecuali konteksnya asing (miring atau frasa Inggris).
    """
    english = categories["english"]
    return all(part in english for part in normalized.split("-")) and not _near_common_word(normalized, categories)


def _in_english_passage(words: Optional[list], index: int, categories: dict, dict_set: set, stemmer) -> bool:
    """
    Kata berada di kalimat berbahasa Inggris (naskah perjanjian, judul konvensi):
    >= ENGLISH_PASSAGE_MIN_WORDS tetangga dalam jendela ENGLISH_PASSAGE_WINDOW
    adalah kata fungsi Inggris atau kata wordlist Inggris yang bukan kata
    Indonesia. Istilah asing di tengah kalimat Indonesia tidak termasuk.
    """
    if words is None or not categories["english"]:
        return False
    start = max(0, index - ENGLISH_PASSAGE_WINDOW)
    count = 0
    for item in words[start:index + ENGLISH_PASSAGE_WINDOW + 1]:
        if item is words[index]:
            continue
        neighbour = normalize_word(item["text"])
        if neighbour in ENGLISH_FUNCTION_WORDS or (
            neighbour in categories["english"] and not _is_dictionary_valid(neighbour, dict_set, stemmer)
        ):
            count += 1
    return count >= ENGLISH_PASSAGE_MIN_WORDS


def _foreign_result(detail: str, words: Optional[list], index: int, categories: dict, dict_set: set, stemmer) -> dict:
    result = {"suggestion": "", "similarity": 100.0, "status": "INFO", "category": "FOREIGN_TERM", "detail": detail}
    if _in_english_passage(words, index, categories, dict_set, stemmer):
        result["detail"] = f"{detail}; di dalam kalimat berbahasa Inggris (hanya CSV)"
        result["highlight"] = False
    return result


def _is_capitalized(raw_word: str) -> bool:
    core = _STRIP_PATTERN.sub("", raw_word)
    return bool(core) and core[0].isupper()


def _near_common_word(normalized: str, categories: dict) -> bool:
    """
    Berjarak satu huruf dari kata Indonesia yang umum di korpus ("negera" ->
    negara), atau dua huruf untuk kata >= 8 huruf ("istimemewa" -> istimewa).
    """
    common = categories["common"]
    for part in normalized.split("-"):
        if len(part) >= 4 and not _edits1(part).isdisjoint(common):
            return True
        if len(part) >= 8 and process.extractOne(part, common, scorer=Levenshtein.distance, score_cutoff=2):
            return True
    return False


def _name_evidence(raw_word: str, normalized: str, words: Optional[list], word_index: int, categories: dict) -> tuple:
    """
    (alasan penanda geografis atau "", ada di gazetteer wilayah) untuk token
    berhuruf awal kapital: didahului kata penanda geografis, langsung atau
    lewat rantai kata berhuruf kapital ("Kabupaten Kutai Kartanegara").
    """
    if not _is_capitalized(raw_word):
        return "", False
    geo_reason = ""
    if words is not None:
        for step in range(1, GEO_CHAIN_MAX + 1):
            if word_index - step < 0:
                break
            previous_raw = words[word_index - step]["text"]
            previous = normalize_word(previous_raw)
            if previous in GEO_CLASS_WORDS:
                geo_reason = f"nama geografis (setelah '{_STRIP_PATTERN.sub('', previous_raw)}')"
                break
            if not _is_capitalized(previous_raw):
                break
    return geo_reason, all(part in categories["wilayah"] for part in normalized.split("-"))


def _proper_name_reason(
    raw_word: str, normalized: str, words: Optional[list], word_index: int, categories: dict
) -> str:
    """
    Alasan token berhuruf awal kapital dianggap nama diri, atau "":
    - nama penandatangan dokumen ini (metadata);
    - didahului kata penanda geografis (_name_evidence);
    - token nama wilayah administratif.
    Typo kata umum di dalam nama juga berhuruf kapital ("Kotamadya Daserah",
    "Wilayah Kccamatan", desa "Negera" vs typo "Lembaran Negera"), jadi token
    yang dekat dengan kata umum (_near_common_word) baru diterima kalau kedua
    bukti terakhir terpenuhi sekaligus: "Long Midang" (bidang/sidang).
    """
    if not _is_capitalized(raw_word):
        return ""
    if normalized in categories["document_names"]:
        return "nama penandatangan dokumen"
    geo_reason, in_gazetteer = _name_evidence(raw_word, normalized, words, word_index, categories)
    if geo_reason and in_gazetteer:
        return f"{geo_reason}, nama wilayah administratif"
    if _near_common_word(normalized, categories):
        return ""
    if geo_reason:
        return geo_reason
    return "nama wilayah administratif" if in_gazetteer else ""


def _common_word_suggestion(normalized: str, categories: dict) -> str:
    """Kata umum korpus berjarak satu huruf yang paling sering dipakai ("dnegan" -> dengan), atau ""."""
    nearby = _edits1(normalized) & categories["common"]
    return max(nearby, key=lambda word: (categories["common_df"].get(word, 0), word)) if nearby else ""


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
    that is in the English wordlist (English morphology such as "development"
    when no wordlist is loaded) or is printed in italics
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
        english = categories.get("english")
        looks_foreign = neighbour in english if english else _looks_like_foreign_word(neighbour)
        if (
            dict_set is not None
            and (item.get("italic") or looks_foreign)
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
    ocr_page: bool = False,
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
        "english": set(),
        "wilayah": set(),
        "common": set(),
        "common_df": {},
        "preposition_pairs": {},
        "document_names": set(),  # diisi analyze_pdf: token nama penandatangan dari metadata
        "document_token_counts": {},  # diisi analyze_pdf: jumlah kemunculan tiap token di dokumen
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
    # Potongan bertanda hubung ("masing-") bukan kata utuh. Dicek sebelum
    # transposisi dan pemecahan spasi supaya "drilling" tidak jadi "dril ling".
    if not _is_hyphen_fragment(raw_word):
        if categories["english"]:
            if _is_english_word(normalized, categories):
                return _foreign_result("kata bahasa Inggris", words, word_index, categories, dict_set, stemmer)
        # Tanpa wordlist Inggris: heuristik akhiran lama. Heuristik ini
        # menyembunyikan typo berakhiran sama ("banyal", "tangal" -> -al).
        elif _looks_like_foreign_word(normalized):
            return {
                "suggestion": "",
                "similarity": 100.0,
                "status": "INFO",
                "category": "FOREIGN_TERM",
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
        return _foreign_result(
            f"{foreign_reason}; mirip kata '{suggestion}'", words, word_index, categories, dict_set, stemmer
        )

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
    name_reason = _proper_name_reason(raw_word, normalized, words, word_index, categories)
    if name_reason:
        return {
            "suggestion": "",
            "similarity": similarity,
            "status": "INFO",
            "category": PROPER_NAME_CATEGORY,
            "detail": f"{name_reason}; mirip kata '{suggestion}'",
        }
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
        # Typo kata umum yang hanya sekali ditulis salah ("dnegan", "Thaun",
        # "Mahkamah Agang") tidak didukung kosakata dokumen, tetapi kata umum
        # korpus berjarak satu huruf adalah bukti yang cukup. Tidak berlaku di
        # dokumen ejaan lama ("effektif", "tarief"), halaman OCR, potongan
        # bertanda hubung, token yang berulang di dokumen (nama tempat
        # "Sangata" di tabel tanpa kata penanda), atau nama wilayah berhuruf
        # kapital ("Tayan", "Long Bawan"). Kata penanda geografis saja tidak
        # cukup: typo di dalam nama juga didahuluinya ("Kotamadya Daserah").
        repeated = categories["document_token_counts"].get(normalized, 0) > COMMON_TYPO_MAX_REPEATS
        promote = not (historical_era or ocr_page or repeated or _is_hyphen_fragment(raw_word))
        common_suggestion = _common_word_suggestion(normalized, categories) if promote else ""
        in_gazetteer = _name_evidence(raw_word, normalized, words, word_index, categories)[1]
        if common_suggestion and not in_gazetteer:
            result["alternatives"] = "|".join(alt for alt in [suggestion] + alternatives if alt != common_suggestion)
            result["suggestion"] = common_suggestion
            result["similarity"] = fuzz.ratio(normalized, common_suggestion)
            result["detail"] = "berjarak satu huruf dari kata umum korpus (tidak dipakai di tempat lain dalam dokumen)"
        else:
            result["status"] = "INFO"
            result["category"] = UNVERIFIED_CATEGORY
            result["detail"] = "saran tidak didukung kosakata dokumen (kemungkinan nama diri/istilah asing)"
    return result


# =============================================================================
# Dokumen berbahasa Inggris (terjemahan resmi UU)
# =============================================================================
def page_language(words: list, dict_set: set, stemmer, categories: dict) -> Optional[str]:
    """
    "en"/"id" untuk halaman dengan >= ENGLISH_PAGE_MIN_WORDS kata, None untuk
    halaman pendek (bahasanya mengikuti mayoritas dokumen).
    """
    tokens = [normalize_word(item["text"]) for item in words]
    tokens = [token for token in tokens if len(token) >= 3 and token.isalpha()]
    if len(tokens) < ENGLISH_PAGE_MIN_WORDS or not categories.get("english_full"):
        return None
    english = sum(token in categories["english_full"] for token in tokens) / len(tokens)
    indonesian = sum(_is_dictionary_valid(token, dict_set, stemmer) for token in tokens) / len(tokens)
    return "en" if english >= ENGLISH_PAGE_RATIO and english > indonesian else "id"


def _english_core(normalized: str) -> str:
    """Buang posesif dan jamak dalam kurung: "government’s" -> government, "arbitrator(s" -> arbitrator."""
    return _ENGLISH_SUFFIX_PATTERN.sub("", normalized)


def _is_english_valid(normalized: str, categories: dict) -> bool:
    """
    Setiap bagian kata gabungan ("state/local", "socio-economic", "sub-specialist")
    ada di kamus Inggris atau leksikon korpus terjemahan, atau berupa awalan
    Inggris yang lazim ditulis dengan tanda hubung.
    """
    english = categories["english_full"]
    corpus = categories["english_corpus"]
    core = _english_core(normalized)
    if core.replace("-", "") in english:  # "post-mortem" (postmortem)
        return True
    parts = [part for part in _ENGLISH_PART_SPLIT.split(core) if part]
    return bool(parts) and all(
        part in english or part in corpus or (part in ENGLISH_PREFIXES and index < len(parts) - 1)
        for index, part in enumerate(map(_english_core, parts))
    )


def classify_word_en(
    raw_word: str,
    dict_set: set,
    dict_list: list,
    stemmer,
    categories: dict,
    words: Optional[list] = None,
    word_index: int = 0,
    **_,
):
    """
    Cek satu kata di halaman berbahasa Inggris. dict_set/stemmer tetap dictionary
    Indonesia: kata Indonesia di terjemahan bisa nama/istilah yang sah
    ("Dewan Perwakilan Rakyat", "adat") atau sisa yang belum diterjemahkan
    ("berdasarkan", "dengan"). Saran koreksi diambil dari categories["english_list"]
    (SCOWL <= 50); dict_list tidak dipakai.
    """
    normalized = _english_core(normalize_word(raw_word))
    if not normalized or _is_english_valid(normalized, categories):
        return None
    if _is_noise(normalized) or _ROMAN_NUMERAL_PATTERN.fullmatch(normalized):
        return None
    if normalized in categories["foreign"] or normalized in categories["technical"]:
        return {"suggestion": "", "similarity": 100.0, "status": "INFO", "category": "FOREIGN_TERM",
                "detail": "istilah asing yang terdaftar"}

    capitalized = _is_capitalized(raw_word)
    indonesian = (
        _is_dictionary_valid(normalized, dict_set, stemmer)
        or normalized in categories["corpus"]
        or normalized in categories["wilayah"]
    )
    item = words[word_index] if words is not None else {}
    if indonesian:
        if capitalized:
            return {"suggestion": "", "similarity": 100.0, "status": "INFO", "category": PROPER_NAME_CATEGORY,
                    "detail": "nama/istilah bahasa Indonesia"}
        # Istilah yang sengaja dipertahankan biasanya dikutip/dimiringkan ("tanah",
        # "ulayat") atau istilah khusus yang jarang ("eigendom", "sukuk"). Sisa yang
        # belum diterjemahkan adalah kata Indonesia umum ("dengan", "pembangunan").
        quoted = raw_word[:1] in _QUOTE_CHARS or raw_word[-1:] in _QUOTE_CHARS
        if (
            quoted
            or item.get("italic")
            or normalized in categories["untranslated_ok"]
            or normalized not in categories["common"]
        ):
            return {"suggestion": "", "similarity": 100.0, "status": "INFO", "category": "FOREIGN_TERM",
                    "detail": "istilah bahasa Indonesia"}
        return {"suggestion": "", "similarity": 100.0, "status": "REVIEW", "category": UNTRANSLATED_CATEGORY,
                "detail": "kata bahasa Indonesia yang umum di teks berbahasa Inggris (belum diterjemahkan?)"}

    if item.get("italic"):
        return {"suggestion": "", "similarity": 100.0, "status": "INFO", "category": "FOREIGN_TERM",
                "detail": "ditulis miring (istilah asing)"}

    english = categories["english"]
    transposed = _transposition_suggestion(normalized, english)
    if transposed:
        return {"suggestion": transposed, "similarity": fuzz.ratio(normalized, transposed), "status": "HIGH",
                "category": "TYPO", "detail": "transposisi dua huruf bersebelahan"}

    vocabulary = categories["document_vocabulary"]
    if vocabulary is not None and not capitalized and normalized.isalpha():
        # Kata dua huruf ("is", "in") juga dihitung: "istransferred" -> "is transferred".
        split = _split_two_words(normalized, lambda part: part in vocabulary and part in english, min_part_length=2)
        if split:
            joined = " ".join(split)
            return {"suggestion": joined, "similarity": fuzz.ratio(normalized, joined), "status": "REVIEW",
                    "category": "SPACING", "detail": "spasi hilang"}

    matches = process.extract(normalized, categories["english_list"], scorer=fuzz.ratio, limit=SUGGESTION_ALTERNATIVES)
    if not matches or matches[0][1] < REVIEW_THRESHOLD:
        # Kata kapital yang tidak mirip kata apa pun: nama diri ("Bacharuddin").
        if capitalized:
            return {"suggestion": "", "similarity": matches[0][1] if matches else 0.0, "status": "INFO",
                    "category": PROPER_NAME_CATEGORY, "detail": "nama diri (tidak ada di kamus Inggris)"}
        return None
    suggestion, similarity, _ = matches[0]
    alternatives = [match[0] for match in matches[1:] if match[1] >= REVIEW_THRESHOLD]
    if similarity >= HIGH_THRESHOLD:
        return {"suggestion": suggestion, "similarity": similarity, "status": "HIGH", "category": "TYPO",
                "alternatives": "|".join(alternatives)}
    if _is_acronym(raw_word):
        return None
    result = {"suggestion": suggestion, "similarity": similarity, "status": "REVIEW", "category": "TYPO",
              "alternatives": "|".join(alternatives)}
    attested = _attested_suggestion(normalized, [suggestion] + alternatives, categories)
    # Kata kapital yang sarannya tidak dipakai di dokumen: nama diri ("Djohan").
    if capitalized and not attested:
        return {"suggestion": "", "similarity": similarity, "status": "INFO", "category": PROPER_NAME_CATEGORY,
                "detail": f"nama diri; mirip kata '{suggestion}'"}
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


def detect_repeated_words_en(words: list, page_number: int, filename: str) -> list:
    """Kata yang tertulis dua kali di halaman berbahasa Inggris ("the the"), satu baris tanpa tanda baca."""
    candidates = []
    normalized = [normalize_word(item["text"]) for item in words]
    for i in range(len(words) - 1):
        first, second = normalized[i], normalized[i + 1]
        raw_first, raw_second = words[i]["text"], words[i + 1]["text"]
        same_line = (words[i]["block"], words[i]["line"]) == (words[i + 1]["block"], words[i + 1]["line"])
        if (
            first == second
            and len(first) >= 2
            and first.isalpha()
            and first not in ENGLISH_LEGIT_REPEATS
            and same_line
            and raw_first[-1:].isalnum()
            and raw_second[:1].isalnum()
            and not _is_capitalized(raw_first)
        ):
            candidates.append(
                _pair_candidate(
                    words, i, page_number, filename, f"{raw_first} {raw_second}", first, "REVIEW", "TYPO",
                    "kata yang sama tertulis dua kali",
                )
            )
    return candidates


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
    language: str = "id",
) -> list:
    """
    Proses satu halaman dari daftar kata yang sudah diekstrak (native atau OCR),
    return list TypoCandidate. Kandidat dari halaman OCR masih berkategori
    TYPO/SPACING di sini - classify_ocr_candidates() memetakannya ke kategori
    OCR_* setelah seluruh dokumen selesai (butuh statistik per dokumen).
    """
    candidates = []
    for index, item in enumerate(words):
        # Di teks Inggris, tanda hubung di akhir baris pada kata majemuk ("long-" +
        # "term") memang bagian kata, jadi tidak dilaporkan sebagai pemenggalan.
        if item.get("hyphenation") and language == "en":
            continue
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
        classify = classify_word_en if language == "en" else classify_word
        result = classify(
            item["text"],
            dict_set,
            dict_list,
            stemmer,
            categories=categories,
            words=words,
            word_index=index,
            historical_era=historical_era,
            ocr_page=source in OCR_SOURCES,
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
                highlight=result.get("highlight", True),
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


def _ocr_candidates(candidates: list) -> list:
    """Kandidat halaman OCR yang belum dipetakan ke kategori OCR_*."""
    return [
        c
        for c in candidates
        if c.source in OCR_SOURCES
        and c.category in {"TYPO", "HISTORICAL_SPELLING", "SPACING", UNVERIFIED_CATEGORY}
    ]


def ocr_token_signatures(candidates: list) -> dict:
    """
    token OCR -> daftar operasi edit menuju saran dictionary, satu entri per
    token unik. Dasar pola salah baca yang dipelajari per dokumen; dokumen yang
    diperiksa per bagian (halaman web, file besar) menggabungkan hasil ini dari
    semua bagian supaya polanya tetap dihitung untuk seluruh dokumen.
    """
    signatures = {}
    for c in _ocr_candidates(candidates):
        token = normalize_word(c.original_word)
        if c.suggestion and token not in signatures:
            signatures[token] = sorted(set(_ocr_edit_signatures(token, c.suggestion.replace(" ", ""))))
    return signatures


def learned_ocr_confusions(token_signatures: dict) -> set:
    """Pola yang berulang di >= OCR_CONFUSION_MIN_TOKENS token unik."""
    counts = Counter(sig for sigs in token_signatures.values() for sig in set(map(tuple, sigs)))
    return {sig for sig, count in counts.items() if count >= OCR_CONFUSION_MIN_TOKENS}


def classify_ocr_candidates(candidates: list, extra_confusions: Optional[set] = None) -> None:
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
    extra_confusions: pola yang dipelajari dari seluruh dokumen ketika yang
    diperiksa hanya satu bagian (learned_ocr_confusions atas gabungan bagian).
    """
    ocr = _ocr_candidates(candidates)
    confusions = STATIC_OCR_CONFUSIONS | learned_ocr_confusions(ocr_token_signatures(ocr)) | set(extra_confusions or ())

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


def _pair_candidate(
    words: list, index: int, page_number: int, filename: str, original: str, suggestion: str, status: str,
    category: str, detail: str,
) -> TypoCandidate:
    """Kandidat yang mencakup words[index] dan words[index + 1] (highlight per kata)."""
    first, second = words[index], words[index + 1]
    same_line = (first["block"], first["line"]) == (second["block"], second["line"])
    bbox = tuple(fitz.Rect(first["bbox"]) | fitz.Rect(second["bbox"])) if same_line else first["bbox"]
    return TypoCandidate(
        file=filename,
        page=page_number,
        original_word=original,
        suggestion=suggestion,
        similarity=fuzz.ratio(normalize_word(original), suggestion),
        bbox=bbox,
        block=first["block"],
        line=first["line"],
        word=first["word"],
        status=status,
        source="native",
        category=category,
        context=_context_text(words, index),
        detail=detail,
        bboxes=(first["bbox"], second["bbox"]),
    )


def detect_context_spacing(
    words: list, page_number: int, filename: str, dict_set: set, stemmer, categories: dict
) -> list:
    """
    Kesalahan yang hanya terlihat dari dua kata bersebelahan, padahal tiap
    katanya valid (V0 section 22: "di ubah", "yang di maksud"). Statistik dari
    korpus (corpus_lexicon.csv dan corpus_bigrams.csv), khusus halaman native:

    - awalan di-/ke- ditulis terpisah: "di maksud" (dimaksud di 3.599 dokumen,
      "di maksud" di 15), "ke empat". Bentuk gabungan harus >=
      SPACING_PREFIX_RATIO kali lebih sering daripada bentuk terpisah, jadi
      "di situ"/"di sesuatu" (keduanya lazim) tidak ditandai;
    - kata depan di/ke ditulis serangkai: "didalam" (terpisah 1.206 dokumen,
      serangkai 294), "dibidang". Bentuk terpisah harus >= SPACING_PREPOSITION_RATIO
      kali lebih sering dan muncul di >= SPACING_PREPOSITION_MIN_DOCS dokumen,
      supaya kata kerja "didata" (vs "di data") tidak ikut;
    - kata ulang tanpa tanda hubung ("Bangsa Bangsa", "masing masing") atau
      kata yang tertulis dua kali ("dan dan", "untuk untuk"), hanya kalau
      keduanya satu baris tanpa tanda baca di antaranya ("Pemerintah,
      pemerintah daerah" dan "PASAL DEMI PASAL. Pasal 1" tidak ditandai).
    """
    pairs = categories["preposition_pairs"]
    corpus_df = categories["common_df"]
    if not corpus_df:
        return []
    candidates = []
    normalized = [normalize_word(item["text"]) for item in words]
    for i in range(len(words) - 1):
        first, second = normalized[i], normalized[i + 1]
        raw_first = words[i]["text"]
        raw_second = words[i + 1]["text"]
        core_second = _STRIP_PATTERN.sub("", raw_second)
        if first in ("di", "ke") and second.isalpha() and raw_first.isalpha():
            # "di Jakarta" (nama diri) tidak pernah digabung; judul kapital semua tetap diperiksa.
            if core_second[:1].isupper() and not (core_second.isupper() and raw_first.isupper()):
                continue
            joined = first + second
            joined_df, pair_df = corpus_df.get(joined, 0), pairs.get((first, second), 0)
            if joined_df >= SPACING_PREFIX_MIN_DOCS and joined_df >= SPACING_PREFIX_RATIO * max(pair_df, 1):
                candidates.append(
                    _pair_candidate(
                        words, i, page_number, filename, f"{raw_first} {raw_second}", joined, "HIGH", "SPACING",
                        f"awalan {first}- ditulis terpisah (korpus: '{joined}' di {joined_df} dokumen, "
                        f"'{first} {second}' di {pair_df})",
                    )
                )
            continue
        same_line = (words[i]["block"], words[i]["line"]) == (words[i + 1]["block"], words[i + 1]["line"])
        if (
            first == second
            and len(first) >= 2
            and first.isalpha()
            and same_line
            and raw_first[-1:].isalnum()
            and raw_second[:1].isalnum()
        ):
            reduplicated = f"{first}-{second}"
            # Nama berhuruf kapital cukup tercatat di korpus ("Fak Fak" -> Fak-Fak).
            min_docs = CORPUS_MIN_DOCS if _is_capitalized(raw_first) else SPACING_REDUPLICATION_MIN_DOCS
            original = f"{raw_first} {raw_second}"
            # Kata fungsi ("dalam dalam", "yang yang") selalu kata ganda, bukan kata ulang.
            if first not in FUNCTION_WORDS and (
                reduplicated in dict_set or corpus_df.get(reduplicated, 0) >= min_docs
            ):
                status = "HIGH" if reduplicated in dict_set else "REVIEW"
                candidates.append(
                    _pair_candidate(
                        words, i, page_number, filename, original, reduplicated, status, "SPACING",
                        "kata ulang tanpa tanda hubung",
                    )
                )
            # Nama diri yang kebetulan berulang ("Tojo Una Una") bukan kata ganda.
            elif not _is_capitalized(raw_first) or _is_dictionary_valid(first, dict_set, stemmer):
                candidates.append(
                    _pair_candidate(
                        words, i, page_number, filename, original, first, "REVIEW", "TYPO",
                        "kata yang sama tertulis dua kali",
                    )
                )
    for i, token in enumerate(normalized):
        prefix, rest = token[:2], token[2:]
        if prefix not in ("di", "ke") or len(rest) < 3 or not token.isalpha():
            continue
        # Token tak valid sudah diperiksa process_page (pemecahan spasi).
        if not _is_dictionary_valid(token, dict_set, stemmer):
            continue
        joined_df, pair_df = corpus_df.get(token, 0), pairs.get((prefix, rest), 0)
        if pair_df >= SPACING_PREPOSITION_MIN_DOCS and pair_df >= SPACING_PREPOSITION_RATIO * max(joined_df, 1):
            item = words[i]
            candidates.append(
                TypoCandidate(
                    file=filename,
                    page=page_number,
                    original_word=item.get("raw_text", item["text"]),
                    suggestion=f"{prefix} {rest}",
                    similarity=fuzz.ratio(token, f"{prefix} {rest}"),
                    bbox=item["bbox"],
                    block=item["block"],
                    line=item["line"],
                    word=item["word"],
                    status="REVIEW",
                    source="native",
                    category="SPACING",
                    context=_context_text(words, i),
                    detail=f"kata depan {prefix} ditulis serangkai (korpus: '{prefix} {rest}' di {pair_df} "
                    f"dokumen, '{token}' di {joined_df})",
                    bboxes=tuple(item.get("parts", ())),
                )
            )
    return candidates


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
    if not candidate.highlight:
        return False
    if candidate.category == UNVERIFIED_CATEGORY:
        return SHOW_UNVERIFIED
    if candidate.category == PROPER_NAME_CATEGORY:
        return False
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


def _truncate(text: str, limit: int = MARGIN_NOTE_MAX_CHARS, max_width: Optional[float] = None) -> str:
    """
    Potong teks label ke `limit` karakter, dan - kalau `max_width` diberikan -
    sampai muat selebar itu (pt, font label). Batas karakter saja tidak cukup
    untuk teks kapital ("MENTERI HUKUM DAN HAK ASASI MANUSIA REPUBLIK ...")
    yang jauh lebih lebar dan meluber ke baris ketiga label.
    """
    if len(text) > limit:
        text = text[: limit - 3] + "..."
    if max_width is None:
        return text
    while len(text) > 4 and fitz.get_text_length(text, fontname="helv", fontsize=MARGIN_NOTE_FONTSIZE) > max_width:
        text = text.rstrip(".")[:-1] + "..."
    return text


def _metadata_note_lines(candidate: TypoCandidate) -> tuple:
    """(judul, isi) label metadata: grup/kategori + nama field, lalu nilainya."""
    group = candidate.category[len("META_"):] if candidate.category.startswith("META_") else candidate.category
    header = f"{group}: {candidate.field_label}"
    if candidate.category == METADATA_MISSING:
        body = candidate.detail
    elif candidate.category == METADATA_MISMATCH and candidate.suggestion:
        body = f"{candidate.original_word} -> {candidate.suggestion}"
    else:
        body = candidate.original_word
    return header, body


def _note_lines(candidate: TypoCandidate) -> tuple:
    """(judul, isi) label: kategori/status, lalu kata asli -> saran."""
    if candidate.category in METADATA_CATEGORIES:
        return _metadata_note_lines(candidate)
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
    if candidate.category in METADATA_CATEGORIES:
        lines = [header, body]
        if candidate.suggestion and candidate.category != METADATA_MISMATCH:
            lines.append(f"nilai baku: {candidate.suggestion}")
        if candidate.detail and candidate.category != METADATA_MISSING:
            lines.append(candidate.detail)
        return "\n".join(lines)
    lines = [header, body, f"similarity: {candidate.similarity:.1f}"]
    if candidate.alternatives:
        lines.append("alternatif: " + candidate.alternatives.replace("|", ", "))
    if candidate.ocr_confidence is not None:
        lines.append(f"confidence OCR: {candidate.ocr_confidence:.0f}")
    if candidate.detail:
        lines.append(candidate.detail)
    return "\n".join(lines)


def _box_metadata(page: fitz.Page, candidate: TypoCandidate) -> None:
    """
    Metadata ditandai kotak garis, supaya kata di judul yang juga kena
    highlight typo/encoding ("UNDANGÄUNDANG") tetap terlihat dua lapis.
    Keterangannya dipasang di highlight pucat di bawah kotak, bukan di kotaknya:
    viewer (Edge, Acrobat) hanya menganggap garis tepi kotak tanpa isian
    sebagai area hover/klik, sehingga popup kotak praktis tidak bisa dibuka.
    METADATA_MISSING tidak punya lokasi - hanya label margin.

    Highlight selalu per baris: satu highlight setinggi blok judul digambar
    viewer sebagai oval besar (ujung highlight dibulatkan sebanding tingginya).
    Kotaknya juga per baris, kecuali blok judul yang memakai satu kotak
    gabungan (`candidate.bbox`, diisi metadata_candidates).
    """
    if candidate.category == METADATA_MISSING:
        return
    bboxes = candidate.bboxes or (candidate.bbox,)
    color = _candidate_color(candidate)
    highlight = page.add_highlight_annot([fitz.Rect(*bbox) for bbox in bboxes])
    highlight.set_colors(stroke=_lighten(color, 0.2))
    highlight.set_info(content=_popup_text(candidate))
    highlight.update()
    pad = METADATA_RECT_PADDING
    frames = (candidate.bbox,) if candidate.field_label == _METADATA_FIELD_INFO["judul"][0] else bboxes
    for bbox in frames:
        annot = page.add_rect_annot(fitz.Rect(*bbox) + (-pad, -pad, pad, pad))
        annot.set_colors(stroke=color)
        annot.set_border(width=0.8)
        annot.update()


def highlight_candidates(doc: fitz.Document, candidates: list, show_ocr_noise: bool = False) -> None:
    """Highlight candidates using category colors, with status as fallback."""
    for candidate in candidates:
        if not _is_highlighted(candidate, show_ocr_noise):
            continue
        page = doc[candidate.page - 1]
        if candidate.category in METADATA_CATEGORIES:
            _box_metadata(page, candidate)
            continue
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
                # Lebar dikurangi padding bawaan FreeText supaya teks tidak terlipat.
                f"{_truncate(header, max_width=rect.width - 6)}\n{_truncate(body, max_width=rect.width - 6)}",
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


def export_csv(candidates: list, output_path: Path, show_ocr_noise: bool = False) -> None:
    """Ekspor kandidat typo ke CSV dengan urutan kolom sesuai spec, plus kolom highlighted."""
    rows = []
    for c in candidates:
        d = asdict(c)
        d["highlighted"] = _is_highlighted(c, show_ocr_noise)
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
        "highlighted",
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


# =============================================================================
# Deteksi metadata peraturan
# =============================================================================
# Dokumen peraturan sangat berpola, tetapi teks metadata juga muncul di tempat
# yang salah untuk diambil: sitasi "Mengingat" ("(Lembaran Negara Republik
# Indonesia Tahun 2004 Nomor 53, ..."), LN di dalam judul uu4-1955 ("(LEMBARAN-
# NEGARA NO. 59 TAHUN 1952)"), atau "ditetapkan" di batang tubuh. Karena itu
# setiap field dicari di zonanya (blok judul hal. 1, blok tanda tangan, setelah
# blok tanda tangan / header hal. 1 untuk LN-TLN), bukan dengan regex global.

METADATA_MISMATCH = "METADATA_MISMATCH"
METADATA_MISSING = "METADATA_MISSING"
METADATA_GROUP_CATEGORIES = {
    "IDENTITAS": "META_IDENTITAS",
    "PENETAPAN": "META_PENETAPAN",
    "PENGUNDANGAN": "META_PENGUNDANGAN",
}
METADATA_CATEGORIES = set(METADATA_GROUP_CATEGORIES.values()) | {METADATA_MISMATCH, METADATA_MISSING}

# (key, label, grup, wajib). Field wajib yang tidak ditemukan dilaporkan
# METADATA_MISSING berstatus REVIEW (diberi label margin di hal. 1); field
# opsional hanya tercatat di CSV - salinan BPHN lama (uu18-1946) tidak memuat
# LN/TLN, dan pengundangan UU 1946-1955 tidak menyebut tempat.
METADATA_FIELDS = (
    ("judul", "Judul", "IDENTITAS", True),
    ("jenis", "Jenis peraturan", "IDENTITAS", True),
    ("nomor", "Nomor", "IDENTITAS", True),
    ("tahun", "Tahun", "IDENTITAS", True),
    ("tentang", "Tentang", "IDENTITAS", True),
    ("tempat_penetapan", "Tempat penetapan", "PENETAPAN", True),
    ("tanggal_penetapan", "Tanggal penetapan", "PENETAPAN", True),
    ("pejabat_penetapan", "Pejabat penetapan", "PENETAPAN", True),
    ("tempat_pengundangan", "Tempat pengundangan", "PENGUNDANGAN", False),
    ("tanggal_pengundangan", "Tanggal pengundangan", "PENGUNDANGAN", True),
    ("pejabat_pengundangan", "Pejabat pengundangan", "PENGUNDANGAN", True),
    ("tahun_pengundangan", "Tahun pengundangan", "PENGUNDANGAN", False),
    ("nomor_ln", "Nomor Lembaran/Berita Negara", "PENGUNDANGAN", False),
    ("nomor_tln", "Nomor Tambahan LN", "PENGUNDANGAN", False),
)
_METADATA_FIELD_INFO = {key: (label, group) for key, label, group, _ in METADATA_FIELDS}

# Jenis peraturan (awal baris judul, huruf kapital) -> kode singkat.
JENIS_PERATURAN = {
    "UNDANG-UNDANG DARURAT": "UUDRT",
    "UNDANG-UNDANG": "UU",
    "PERATURAN PEMERINTAH PENGGANTI UNDANG-UNDANG": "PERPU",
    "PERATURAN PEMERINTAH": "PP",
    "PERATURAN PRESIDEN": "PERPRES",
    "PENETAPAN PRESIDEN": "PENPRES",
    "KEPUTUSAN PRESIDEN": "KEPPRES",
    "INSTRUKSI PRESIDEN": "INPRES",
    "PERATURAN MENTERI": "PERMEN",
    "KEPUTUSAN MENTERI": "KEPMEN",
    "PERATURAN BADAN": "PERBAN",
    "PERATURAN LEMBAGA": "PERLEM",
    "PERATURAN MAHKAMAH AGUNG": "PERMA",
    "PERATURAN BANK INDONESIA": "PBI",
    "PERATURAN OTORITAS JASA KEUANGAN": "POJK",
    "PERATURAN DAERAH": "PERDA",
    "PERATURAN GUBERNUR": "PERGUB",
    "PERATURAN BUPATI": "PERBUP",
    "PERATURAN WALIKOTA": "PERWALI",
    "PERATURAN WALI KOTA": "PERWALI",
}
_JENIS_KEYS = sorted(JENIS_PERATURAN, key=len, reverse=True)


def _tolerant_jenis(key: str) -> str:
    """
    Regex jenis yang toleran spasi/tanda hubung hasil konversi atau OCR:
    "UNDANG -UNDANG" (UU 15/2012), "UNDANG.UNDANG" (UU 108/2024),
    "UNDANG-UNDANGREPUBLIK" (UU 21/2022), "PERATURANPRESIDENREPUBLIK..." (Perpres 175/2014).
    """
    words = [r"\s*[-.]?\s*".join(re.escape(part) for part in word.split("-")) for word in key.split()]
    return r"\s*".join(words)


_JENIS_ALT = "|".join(_tolerant_jenis(key) for key in _JENIS_KEYS)
_JENIS_ROW_PATTERN = re.compile(rf"^(?:{_JENIS_ALT})")
# Akhir nomor/tahun di judul: bukan huruf, angka, atau "/" - tanda baca nyasar
# sesudah tahun tetap diterima ("TAHUN 2025…" Permendag 35/2025, "TAHUN 2022`"
# Permenkumham 12/2022).
_NUMBER_END = r"(?![\w/])"
# Judul satu baris (jenis + nomor + tahun), dengan kode singkatan opsional:
# - tahun dulu: salinan BPHN "UNDANG-UNDANG (UU)  1946 No. 18 (18/1946)",
#   djpp.depkumham "UNDANG-UNDANG 1946 NOMOR 15" (uu15-1946);
# - nomor dulu: "UNDANG-UNDANG NOMOR 15 TAHUN 1946".
_INLINE_JENIS = rf"^(?P<jenis>(?:{_JENIS_ALT})(?:\s*REPUBLIK\s*INDONESIA)?)(?:\s*\((?P<kode>[A-Z]+)\))?"
_INLINE_TITLE_PATTERNS = (
    re.compile(
        _INLINE_JENIS
        + r"\s+(?P<tahun>(?:18|19|20)\d{2})\s+(?:NOMOR|No\.?)\s*:?\s*(?P<nomor>[\w./-]+?)\.?" + _NUMBER_END
    ),
    re.compile(
        _INLINE_JENIS
        + r"\s+(?:NOMOR|No\.?)\s*:?\s*(?P<nomor>[\w./-]+?)\.?"
        + r"(?:\s+TAHUN\s+(?P<tahun>(?:18|19|20)\d{2}))?"
        + _NUMBER_END
    ),
)
# Tahun opsional: Permen sering bernomor "12/PMK.010/2020" tanpa "TAHUN".
# Nomor boleh berawalan kode ("NOMOR PM 16 TAHUN 2024", Permenhub) dan spasi
# sebelum/sesudah "TAHUN" boleh hilang ("NOMOR 202TAHUN2024", hasil OCR).
_TITLE_NOMOR_PATTERN = re.compile(
    r"^NOMOR\s*:?\s*(?P<nomor>(?:[A-Z]{1,6}\s+)?[\w./-]+?)\.?(?:\s*TAHUN\s*(?P<tahun>(?:18|19|20)\d{2}))?"
    + _NUMBER_END
)
# Cadangan kalau baris jenis tidak dikenali (salah baca OCR "PERATURAN
# PEMERNTAH", PP 13/1996): baris "NOMOR x TAHUN y" (wajib ada TAHUN) di awal
# halaman pertama, atau jenis tak dikenal + nomor + tahun dalam satu baris
# ("PERATURAN PEMERINTAHAN NOMOR 16 TAHUN 1949").
_FALLBACK_INLINE_TITLE_PATTERN = re.compile(
    r"^(?P<jenis>[A-Z][A-Z .,-]{3,}?)\s+NOMOR\s*:?\s*(?P<nomor>[\w./-]+?)\.?\s*TAHUN\s*(?P<tahun>(?:18|19|20)\d{2})"
    + _NUMBER_END
)
METADATA_FALLBACK_TITLE_ROWS = 15
_TITLE_END_PATTERN = re.compile(
    r"^(?:DENGAN\s+RAHMAT|PRESIDEN\s+REPUBLIK\s+INDONESIA\s*,|Menimbang|MENIMBANG|MEMUTUSKAN|Memutuskan)"
)
# Anchor blok tanda tangan: D kapital di awal baris, supaya "ditetapkan"/
# "diundangkan" di batang tubuh tidak ikut. "di" bebas huruf besar/kecil
# ("Disahkan Di Jakarta," hukumonline), dan "pada tanggal ..." boleh berada di
# baris yang sama ("Diundangkan pada tanggal 8 Agustus 1950", UU 12/1950).
_ANCHOR_TAIL = r"[ .,]*(?=\s+(?i:pada\s+tanggal)|[ .,]*$)"
_PENETAPAN_ANCHOR = re.compile(
    r"^(?:Disahkan|Ditetapkan|DISAHKAN|DITETAPKAN)\s+(?i:di)\s+(?P<tempat>[^\n]+?)" + _ANCHOR_TAIL, re.M
)
_PENGUNDANGAN_ANCHOR = re.compile(
    r"^(?:Diundangkan|Diumumkan|DIUNDANGKAN|DIUMUMKAN)(?:\s+(?i:di)\s+(?P<tempat>[^\n]+?))?" + _ANCHOR_TAIL, re.M
)
# Spasi antara bulan dan tahun boleh hilang ("13 Januari2023", hasil OCR) atau
# berupa koma ("7 Maret,1978").
_TANGGAL_PATTERN = re.compile(r"pada\s+tanggal\s+(?P<tanggal>\d{1,2}\s*[^\W\d_]+[\s,]*(?:18|19|20)\d{2})", re.I)
# "pada tanggal" tanpa tanggal yang terbaca: sisa baris dipakai apa adanya,
# mis. placeholder tanda tangan elektronik "Д" (Permen 2024-2025) atau tahun
# hasil OCR "2O2S".
_TANGGAL_RAW_PATTERN = re.compile(r"pada\s+tanggal\b[ \t]*(?P<tanggal>[^\n]*)", re.I)
_TTD_PATTERN = re.compile(r"^\(?(?:ttd|signed)[.,]?\)?$", re.I)
# Lembaran Negara (UU, PP, Perpres) atau Berita Negara (Permen).
_LN_PATTERNS = (
    re.compile(
        r"^(?:LEMBARAN|BERITA)[\s-]+NEGARA(?:\s+REPUBLIK\s+INDONESIA)?\s+TAHUN\s+(?P<tahun>\d{4})\s+"
        r"(?:NOMOR|NO\.?)\s*(?P<nomor>\d+)",
        re.M,
    ),
    re.compile(
        r"^(?:LEMBARAN|BERITA)[\s-]+NEGARA(?:\s+REPUBLIK\s+INDONESIA)?\s+(?:NOMOR|NO\.?)\s*(?P<nomor>\d+)\s+"
        r"TAHUN\s+(?P<tahun>\d{4})",
        re.M,
    ),
)
# Dokumen Penjelasan saja (TLN, mis. uu3-2020pjl.pdf): header "TAMBAHAN /
# LEMBARAN NEGARA / No. 6525 / ... (Penjelasan atas Lembaran Negara Republik
# Indonesia Tahun 2020 Nomor 147)".
_HEADER_TLN_NO_PATTERN = re.compile(r"TAMBAHAN\s+LEMBARAN\s+NEGARA\b.*?\bNo\.\s*(?P<nomor>\d+)", re.S)
_HEADER_LN_REFERENCE_PATTERN = re.compile(
    r"Penjelasan\s+atas\s+Lembaran\s+Negara(?:\s+Republik\s+Indonesia)?\s+Tahun\s+(?P<tahun>\d{4})\s+"
    r"Nomor\s+(?P<nomor>\d+)",
    re.I,
)
# Alasan sah blok tanda tangan tidak ada: field-nya tidak dilaporkan sebagai masalah.
_UNSIGNED_UU_PATTERN = re.compile(r"dinyatakan\s+sah\s+berdasarkan\s+ketentuan\s+Pasal\s+20\s+ayat\s+\(5\)", re.I)
_NOT_PROMULGATED_PATTERN = re.compile(r"mulai\s+berlaku\s+pada\s+tanggal\s+ditetapkan", re.I)
_TLN_PATTERN = re.compile(
    r"^TAMBAHAN\s+(?:LEMBARAN|BERITA)[\s-]+NEGARA(?:\s+REPUBLIK\s+INDONESIA)?\s+(?:NOMOR|NO\.?)\s*(?P<nomor>\d+)", re.M
)
# Header hal. 1 format LN (UU 3/2022): "LEMBARAN NEGARA / REPUBLIK INDONESIA /
# No.41, 2022 / ... (Penjelasan dalam Tambahan Lembaran Negara Republik
# Indonesia Nomor 6766)". Hanya dicari sebelum blok judul.
_HEADER_LN_PATTERN = re.compile(r"\bNo\.\s*(?P<nomor>\d+)\s*,\s*(?P<tahun>(?:18|19|20)\d{2})\b")
_HEADER_TLN_PATTERN = re.compile(
    r"Tambahan\s+Lembaran\s+Negara(?:\s+Republik\s+Indonesia)?\s+Nomor\s+(?P<nomor>\d+)", re.I
)
# Header berjalan format LN: "2022, No.41".
_RUNNING_HEADER_PATTERN = re.compile(r"^(?P<tahun>(?:18|19|20)\d{2}),\s*No\.\s*(?P<nomor>\d+)\b", re.M)
_REFERENCE_TITLE_TAIL = (
    r"\s+(?P<jenis>[^\n]+?(?:\n[^\n]+?)?)\s+NOMOR\s+(?P<nomor>[\w./-]+?)\.?\s+TAHUN\s+(?P<tahun>(?:18|19|20)\d{2})"
)
_PENJELASAN_PATTERN = re.compile(r"^PENJELASAN\s+ATAS" + _REFERENCE_TITLE_TAIL, re.M)
_LAMPIRAN_PATTERN = re.compile(r"^LAMPIRAN(?:\s+[IVXLC]+)?" + _REFERENCE_TITLE_TAIL, re.M)

# Nama bulan, termasuk ejaan lama ("Nopember" UU 10/1994) dan Belanda ("Maart" uu2-1946).
_BULAN = {
    "januari": 1, "djanuari": 1, "pebruari": 2, "februari": 2, "maret": 3, "maart": 3, "april": 4, "mei": 5,
    "juni": 6, "djuni": 6, "juli": 7, "djuli": 7, "agustus": 8, "augustus": 8, "september": 9,
    "oktober": 10, "october": 10, "nopember": 11, "november": 11, "desember": 12, "december": 12,
}


@dataclass
class MetadataField:
    field: str
    label: str
    group: str  # "IDENTITAS" | "PENETAPAN" | "PENGUNDANGAN"
    value: str = ""
    normalized: str = ""  # bentuk baku (kode jenis, tanggal ISO) atau nilai pembanding untuk MISMATCH
    page: int = 0
    bboxes: tuple = ()  # satu rect per baris visual
    status: str = "INFO"
    category: str = ""
    detail: str = ""


def _visual_rows(words: list) -> list:
    """
    Kelompokkan kata jadi baris visual (overlap vertikal >= 50%, sama seperti
    _row_right_edge), urut kiri ke kanan, lalu pecah pada celah horizontal >=
    METADATA_COLUMN_GAP. Pada teks rata kiri-kanan PyMuPDF memecah satu baris
    jadi banyak "line" (tiap kata baris "Menimbang" uu4-1955 jadi line sendiri),
    jadi nomor block/line tidak bisa dipakai. Teks miring/vertikal (watermark)
    dibuang, lihat METADATA_ROTATED_HEIGHT_RATIO.
    """
    heights = sorted(w["bbox"][3] - w["bbox"][1] for w in words)
    median_height = heights[len(heights) // 2] if heights else 0
    words = [
        w
        for w in words
        if not (
            w["bbox"][3] - w["bbox"][1] > METADATA_ROTATED_HEIGHT_RATIO * median_height
            and w["bbox"][3] - w["bbox"][1] > 0.5 * (w["bbox"][2] - w["bbox"][0])
        )
    ]
    rows = []
    for item in sorted(words, key=lambda w: ((w["bbox"][1] + w["bbox"][3]) / 2, w["bbox"][0])):
        y0, y1 = item["bbox"][1], item["bbox"][3]
        if rows:
            row_y0, row_y1 = rows[-1][0]
            overlap = min(y1, row_y1) - max(y0, row_y0)
            if overlap >= 0.5 * max(min(y1 - y0, row_y1 - row_y0), 0.1):
                rows[-1][1].append(item)
                continue
        rows.append(((y0, y1), [item]))

    segments = []
    for _, row in rows:
        row.sort(key=lambda w: w["bbox"][0])
        current = [row[0]]
        for item in row[1:]:
            if item["bbox"][0] - current[-1]["bbox"][2] >= METADATA_COLUMN_GAP:
                segments.append(current)
                current = []
            current.append(item)
        segments.append(current)
    return segments


class _DocumentText:
    """
    Teks seluruh dokumen sebagai baris visual dipisah "\\n", plus pemetaan
    offset karakter -> kata (bbox), supaya hasil regex bisa ditandai tepat di
    PDF. Baris semua halaman disambung jadi satu aliran: blok tanda tangan
    uu18-1946 terpotong dari hal. 4 ke hal. 5.
    """

    def __init__(self, pages: list):
        parts = []
        self.spans = []  # (start, end, page, row, bbox)
        self.rows = []  # (start, end, page)
        self.row_spans = []  # (y0, y1) tiap baris
        self.ocr_pages = {page_number for page_number, _, source in pages if source in OCR_SOURCES}
        pos = 0
        for page_number, words, _ in pages:
            for row in _visual_rows(words):
                row_start = pos
                self.row_spans.append((min(w["bbox"][1] for w in row), max(w["bbox"][3] for w in row)))
                for k, item in enumerate(row):
                    if k:
                        parts.append(" ")
                        pos += 1
                    text = _normalize_dashes(item["text"])
                    parts.append(text)
                    self.spans.append((pos, pos + len(text), page_number, len(self.rows), item["bbox"]))
                    pos += len(text)
                self.rows.append((row_start, pos, page_number))
                parts.append("\n")
                pos += 1
        self.text = "".join(parts)
        self._span_starts = [span[0] for span in self.spans]
        self._row_starts = [row[0] for row in self.rows]

    def row_index(self, offset: int) -> int:
        return max(0, bisect.bisect_right(self._row_starts, offset) - 1)

    def row_text(self, index: int) -> str:
        start, end, _ = self.rows[index]
        return self.text[start:end]

    def is_ocr(self, offset: int) -> bool:
        """True kalau posisi karakter berada di halaman OCR (termasuk text layer OCR)."""
        return self.rows[self.row_index(offset)][2] in self.ocr_pages if self.rows else False

    def row_gap(self, upper: int, lower: int) -> Optional[float]:
        """Celah vertikal (pt) antara dua baris, atau None kalau beda halaman."""
        if self.rows[upper][2] != self.rows[lower][2]:
            return None
        return self.row_spans[lower][0] - self.row_spans[upper][1]

    def locate(self, start: int, end: int) -> tuple:
        """(halaman, rect per baris) untuk rentang karakter; baris di halaman lain dibuang."""
        rects = {}
        page = 0
        index = max(0, bisect.bisect_right(self._span_starts, start) - 1)
        while index < len(self.spans) and self.spans[index][0] < end:
            span_start, span_end, page_number, row, bbox = self.spans[index]
            index += 1
            if span_end <= start:
                continue
            if not page:
                page = page_number
            if page_number != page:
                continue
            rect = fitz.Rect(*bbox)
            rects[row] = rects[row] | rect if row in rects else rect
        return page, tuple(tuple(rect) for rect in rects.values())


def _clean_value(text: str) -> str:
    # Tanda hubung di ujung baris tetap menyambung ("LEMBARAN-" / "NEGARA" di judul uu4-1955).
    return re.sub(r"\s+", " ", re.sub(r"-[ ]*\n\s*", "-", text)).strip(" ,.;:")


def _jenis_code(text: str) -> str:
    """Kode jenis; spasi, tanda hubung, dan titik diabaikan ("UNDANG.UNDANG", "PERATURANPRESIDEN")."""
    squash = lambda value: re.sub(r"[\s.-]+", "", value).upper()  # noqa: E731
    text = squash(text)
    return next((JENIS_PERATURAN[key] for key in _JENIS_KEYS if text.startswith(squash(key))), "")


# Salah baca OCR yang umum pada angka: "2O23", "2Ol9", "lO September" (SALINAN 2019-2025).
_OCR_DIGIT_FOLD = str.maketrans({"O": "0", "o": "0", "l": "1", "I": "1", "i": "1", "L": "1"})


def _parse_tanggal(text: str, ocr: bool = False):
    """
    "9 Nopember 1994" -> date(1994, 11, 9), atau None kalau bulan/tanggal tidak
    valid. Dengan `ocr`, huruf yang mirip angka pada hari/tahun dibaca sebagai
    angka (_OCR_DIGIT_FOLD).
    """
    digit = r"[\dOolIiL]" if ocr else r"\d"
    match = re.fullmatch(rf"({digit}{{1,2}})\s*([^\W\d_]+?)[\s,]*({digit}{{4}})", re.sub(r"\s+", " ", text.strip(" ,.")))
    if not match or match.group(2).lower() not in _BULAN:
        return None
    day, year = (match.group(k).translate(_OCR_DIGIT_FOLD) for k in (1, 3))
    try:
        return date(int(year), _BULAN[match.group(2).lower()], int(day))
    except ValueError:
        return None


def _normalize_nomor(nomor: str, ocr: bool = False) -> str:
    nomor = nomor.strip(" .")
    if ocr:
        nomor = nomor.translate(_OCR_DIGIT_FOLD)
    return nomor.lstrip("0") or nomor


def _set_nomor_tahun(block: dict, base: int, match) -> None:
    """Isi posisi nomor dan tahun dari `match` (offset baris `base`); tahun dari akhir nomor "../2020" kalau perlu."""
    block["nomor"] = (base + match.start("nomor"), base + match.end("nomor"))
    if match.group("tahun"):
        block["tahun"] = (base + match.start("tahun"), base + match.end("tahun"))
    else:
        year = re.search(r"(?:18|19|20)\d{2}$", match.group("nomor"))
        if year:
            block["tahun"] = (block["nomor"][0] + year.start(), block["nomor"][1])


def _tentang_start(doc: _DocumentText, row: int, offset: int, word: str = "TENTANG") -> tuple:
    """
    (baris, offset) awal teks "tentang" setelah nomor/tahun yang berakhir di
    (row, offset): kata `word` ("TENTANG", "ON" di terjemahan Inggris) dilewati
    baik di sisa baris yang sama ("... NOMOR 4 TAHUN 1955 TENTANG X") maupun
    sebagai baris sendiri. Sisa baris lain ("(18/1946)" salinan BPHN) diabaikan;
    tanpa kata itu, baris berikutnya langsung dianggap subjek (uu18-1946).
    """
    text = doc.row_text(row)
    keyword = re.match(rf"\s*{word}\b\s*", text[offset:])
    if keyword:
        if offset + keyword.end() < len(text):
            return row, offset + keyword.end()
        return row + 1, 0
    row += 1
    if row < len(doc.rows):
        keyword = re.match(rf"{word}\b\s*", doc.row_text(row))
        if keyword:
            if keyword.end() < len(doc.row_text(row)):
                return row, keyword.end()
            return row + 1, 0
    return row, 0


def _finish_title_block(
    doc: _DocumentText, block: dict, first_row: int, tentang_row: int, tentang_offset: int, end_pattern=_TITLE_END_PATTERN
) -> dict:
    """Lengkapi blok judul: "tentang" sampai baris sebelum penanda akhir judul (DENGAN RAHMAT, Menimbang, ...)."""
    first_page = doc.rows[first_row][2]
    end_row = tentang_row
    while (
        end_row < len(doc.rows)
        and end_row - first_row < METADATA_TITLE_MAX_ROWS
        and doc.rows[end_row][2] == first_page
        and not end_pattern.match(doc.row_text(end_row))
    ):
        end_row += 1
    if end_row > tentang_row:
        block["tentang"] = (doc.rows[tentang_row][0] + tentang_offset, doc.rows[end_row - 1][1])
    block["end"] = doc.rows[max(end_row - 1, first_row)][1]
    return block


def _find_title_block(doc: _DocumentText) -> Optional[dict]:
    """
    Blok judul di halaman pertama: baris jenis peraturan yang memuat nomor
    sendiri (_INLINE_TITLE_PATTERNS) atau diikuti baris "NOMOR ..." dalam 3
    baris, sampai baris sebelum "DENGAN RAHMAT" / "PRESIDEN REPUBLIK
    INDONESIA," / "Menimbang". Kop "PRESIDEN / REPUBLIK INDONESIA" tanpa koma
    di atas judul (UU 10/1994) dan header LN (UU 3/2022) dilewati karena bukan
    baris jenis. Kalau jenis tidak dikenali sama sekali (salah baca OCR),
    dicoba cadangan _FALLBACK_INLINE_TITLE_PATTERN / baris "NOMOR x TAHUN y"
    dengan baris di atasnya sebagai jenis. Return posisi karakter tiap bagian.
    """
    if not doc.rows:
        return None
    first_page = doc.rows[0][2]
    page_rows = [i for i, row in enumerate(doc.rows) if row[2] == first_page]
    for i in page_rows:
        row_start = doc.rows[i][0]
        row = doc.row_text(i)
        block = {"start": row_start}
        inline = next((m for m in (p.match(row) for p in _INLINE_TITLE_PATTERNS) if m), None)
        if inline:
            block["jenis"] = (row_start + inline.start("jenis"), row_start + inline.end("jenis"))
            _set_nomor_tahun(block, row_start, inline)
            return _finish_title_block(doc, block, i, *_tentang_start(doc, i, inline.end()))
        if not _JENIS_ROW_PATTERN.match(row):
            continue
        nomor_row = next(
            (j for j in range(i + 1, min(i + 4, len(doc.rows))) if _TITLE_NOMOR_PATTERN.match(doc.row_text(j))),
            None,
        )
        if nomor_row is None:
            continue
        block["jenis"] = (row_start, doc.rows[nomor_row - 1][1])
        match = _TITLE_NOMOR_PATTERN.match(doc.row_text(nomor_row))
        _set_nomor_tahun(block, doc.rows[nomor_row][0], match)
        return _finish_title_block(doc, block, i, *_tentang_start(doc, nomor_row, match.end()))

    for i in page_rows[:METADATA_FALLBACK_TITLE_ROWS]:
        row_start = doc.rows[i][0]
        row = doc.row_text(i)
        inline = _FALLBACK_INLINE_TITLE_PATTERN.match(row)
        if inline:
            block = {"start": row_start, "jenis": (row_start + inline.start("jenis"), row_start + inline.end("jenis"))}
            _set_nomor_tahun(block, row_start, inline)
            return _finish_title_block(doc, block, i, *_tentang_start(doc, i, inline.end()))
        match = _TITLE_NOMOR_PATTERN.match(row)
        if match and match.group("tahun"):
            first = i - 1 if i > page_rows[0] else i
            block = {"start": doc.rows[first][0]}
            if first < i:
                block["jenis"] = (doc.rows[first][0], doc.rows[first][1])
            _set_nomor_tahun(block, row_start, match)
            return _finish_title_block(doc, block, first, *_tentang_start(doc, i, match.end()))
    return None


def _is_signature_mark(text: str) -> bool:
    """"ttd." atau placeholder tanda tangan elektronik satu glyph ("Д", "Ѽ" - Permen 2024-2025)."""
    return bool(_TTD_PATTERN.match(text)) or len(text) <= 2


def _looks_like_name(text: str) -> bool:
    letters = [ch for ch in text if ch.isalpha()]
    return len(letters) >= 2 and sum(ch.isupper() for ch in letters) / len(letters) >= 0.7


def _split_signer(doc: _DocumentText, rows: list, normal_gap: Optional[float]) -> tuple:
    """
    (baris jabatan, baris nama) dari baris setelah "pada tanggal". Kalau ada
    "ttd."/placeholder setelah baris jabatan, semua baris sebelum tanda itu
    adalah jabatan (hukumonline UU 10/1967: "PRESIDIUM KABINET AMPERA, /
    SEKRETARIS, / BRIG. JEN. T.N.I / Ttd. / SUDHARMONO S.H."). Tanpa tanda
    itu, jabatan berakhir di baris berakhiran "," / "." atau sebelum ruang
    tanda tangan (lihat METADATA_SIGNER_GAP_RATIO); baris dalam kurung
    "(PEMANGKU DJABATAN SEMENTARA)" (UU 12/1950) tetap bagian jabatan.
    """
    content_seen = False
    for k, (_, text) in enumerate(rows):
        if _is_signature_mark(text):
            if content_seen:
                jabatan = [j for j, t in rows[:k] if not _is_signature_mark(t)][-4:]
                name = next(((j, t) for j, t in rows[k + 1:] if not _is_signature_mark(t)), None)
                return jabatan, name[0] if name and _looks_like_name(name[1]) else None
        else:
            content_seen = True

    jabatan_rows, jabatan_done = [], False
    for j, text in rows:
        if _is_signature_mark(text):
            continue
        if jabatan_done and text.startswith("(") and text.endswith(")"):
            jabatan_rows.append(j)
            continue
        if not jabatan_done and jabatan_rows and normal_gap is not None:
            gap = doc.row_gap(jabatan_rows[-1], j)
            height = doc.row_spans[j][1] - doc.row_spans[j][0]
            jabatan_done = gap is not None and gap > normal_gap + METADATA_SIGNER_GAP_RATIO * height
        if not jabatan_done:
            jabatan_rows.append(j)
            jabatan_done = text.endswith((",", ".")) or len(jabatan_rows) == 3
            continue
        return jabatan_rows, j if _looks_like_name(text) else None
    return jabatan_rows, None


def _find_signature(
    doc: _DocumentText,
    anchor_pattern,
    start: int,
    end: Optional[int] = None,
    date_patterns: tuple = (_TANGGAL_PATTERN, _TANGGAL_RAW_PATTERN),
    stop_patterns: tuple = (_PENETAPAN_ANCHOR, _PENGUNDANGAN_ANCHOR),
) -> Optional[dict]:
    """
    Blok tanda tangan pertama setelah `start`: baris anchor ("Disahkan di
    Jakarta"), "pada tanggal ..." dalam 2 baris, lalu jabatan, "ttd."
    (opsional), dan nama (lihat _split_signer). Hanya penandatangan pertama
    yang diambil (uu4-1955 juga ditandatangani "Menteri Keuangan, ttd. ONG
    ENG DIE."). Kalau "pada tanggal" tidak diikuti tanggal yang terbaca,
    `block["tanggal"]` berisi sisa barisnya (bisa kosong). date_patterns dicoba
    berurutan; stop_patterns mengakhiri baris penandatangan.
    """
    for anchor in anchor_pattern.finditer(doc.text, start, end if end is not None else len(doc.text)):
        anchor_row = doc.row_index(anchor.start())
        window_end = doc.rows[min(anchor_row + 2, len(doc.rows) - 1)][1]
        tanggal = next(
            (m for m in (p.search(doc.text, anchor.start(), window_end) for p in date_patterns) if m), None
        )
        if not tanggal:
            continue
        block = {"start": anchor.start(), "tanggal": tanggal.span("tanggal")}
        if anchor.group("tempat"):
            block["tempat"] = anchor.span("tempat")

        row = doc.row_index(tanggal.end("tanggal"))
        # Jarak baris normal di blok ini: anchor -> "pada tanggal".
        normal_gap = doc.row_gap(anchor_row, row) if row != anchor_row else None
        rows = []
        for j in range(row + 1, min(row + 1 + METADATA_SIGNER_MAX_ROWS, len(doc.rows))):
            text = doc.row_text(j).strip()
            if any(pattern.match(text) for pattern in stop_patterns):
                break
            rows.append((j, text))
        jabatan_rows, name_row = _split_signer(doc, rows, normal_gap)
        if jabatan_rows:
            block["jabatan"] = (doc.rows[jabatan_rows[0]][0], doc.rows[jabatan_rows[-1]][1])
        if name_row is not None:
            block["nama"] = (doc.rows[name_row][0], doc.rows[name_row][1])
        block["end"] = doc.rows[name_row if name_row is not None else row][1]
        return block
    return None


class _MetadataCollector:
    """Kumpulan field dan temuan metadata satu dokumen, dipakai detektor bahasa Indonesia dan Inggris."""

    def __init__(self, doc: _DocumentText):
        self.doc = doc
        self.found = {}
        self.issues = []

    def put(self, key, span, value=None, normalized=""):
        label, group = _METADATA_FIELD_INFO[key]
        page, rects = self.doc.locate(*span)
        value = _clean_value(self.doc.text[span[0]:span[1]]) if value is None else value
        self.found[key] = MetadataField(
            key, label, group, value=value, normalized=normalized, page=page, bboxes=rects,
            category=METADATA_GROUP_CATEGORIES[group],
        )
        return self.found[key]

    def mismatch(self, group, label, span, value, expected, detail, status="HIGH"):
        # Di halaman OCR selisihnya lebih mungkin salah baca ("2O2S", "NOMOR 2S")
        # daripada kesalahan dokumen: tetap dilaporkan, tapi REVIEW.
        if self.doc.is_ocr(span[0]):
            status, detail = "REVIEW", f"{detail} (halaman OCR: mungkin salah baca)"
        page, rects = self.doc.locate(*span)
        self.issues.append(
            MetadataField(
                "mismatch", label, group, value=value, normalized=expected, page=page, bboxes=rects,
                status=status, category=METADATA_MISMATCH, detail=detail,
            )
        )

    def fields(self, missing_detail: dict) -> list:
        """Satu MetadataField per METADATA_FIELDS (yang tidak ditemukan: METADATA_MISSING), lalu temuan MISMATCH."""
        fields = []
        for key, label, group, required in METADATA_FIELDS:
            if key in self.found:
                fields.append(self.found[key])
            else:
                status, detail = missing_detail.get(key, ("REVIEW" if required else "INFO", "tidak ditemukan"))
                fields.append(MetadataField(key, label, group, status=status, category=METADATA_MISSING, detail=detail))
        return fields + self.issues


def detect_metadata(pages: list) -> list:
    """
    Ekstrak metadata peraturan dari `pages` ((page_number, words, source),
    setelah apply_encoding_fixes dan sebelum rejoin_split_words) lalu periksa
    konsistensinya. Return list MetadataField: satu per field di
    METADATA_FIELDS (yang tidak ditemukan berkategori METADATA_MISSING), diikuti
    temuan METADATA_MISMATCH.
    """
    doc = _DocumentText(pages)
    text = doc.text
    collector = _MetadataCollector(doc)
    found, put, mismatch = collector.found, collector.put, collector.mismatch

    title = _find_title_block(doc)
    search_from = 0
    if title:
        search_from = title["end"]
        put("judul", (title["start"], title["end"]))
        if "jenis" in title:
            jenis = put("jenis", title["jenis"])
            jenis.normalized = _jenis_code(jenis.value)
            if not jenis.normalized:
                jenis.detail = "jenis peraturan tidak dikenali (cek ejaan/hasil OCR)"
        title_ocr = doc.is_ocr(title["start"])
        put("nomor", title["nomor"], normalized=_normalize_nomor(text[slice(*title["nomor"])], title_ocr))
        if "tahun" in title:
            put("tahun", title["tahun"])
        if "tentang" in title:
            put("tentang", title["tentang"])

    # Penetapan tidak boleh berada setelah blok pengundangan dokumen utama: UU
    # 7/2023 (sah tanpa tanda tangan Presiden) memuat Perpu di Lampiran-nya,
    # dan "Ditetapkan di" pertama yang ditemukan adalah milik Perpu itu.
    first_pengundangan = _find_signature(doc, _PENGUNDANGAN_ANCHOR, search_from)
    penetapan = _find_signature(
        doc, _PENETAPAN_ANCHOR, search_from, first_pengundangan["end"] if first_pengundangan else None
    )
    pengundangan = _find_signature(doc, _PENGUNDANGAN_ANCHOR, penetapan["start"] if penetapan else search_from)
    dates = {}
    missing_detail = {}  # field -> (status, keterangan) kalau tidak ditemukan
    for prefix, block in (("penetapan", penetapan), ("pengundangan", pengundangan)):
        if not block:
            continue
        if "tempat" in block:
            put(f"tempat_{prefix}", block["tempat"])
        tanggal_text = _clean_value(text[slice(*block["tanggal"])])
        if not any(ch.isdigit() for ch in tanggal_text):
            # Placeholder tanda tangan elektronik ("Д") atau kosong: tanggal belum terisi.
            missing_detail[f"tanggal_{prefix}"] = (
                "REVIEW", f"'pada tanggal' tanpa tanggal{f' (terbaca {tanggal_text!r})' if tanggal_text else ''}"
            )
        else:
            parsed = _parse_tanggal(tanggal_text, ocr=doc.is_ocr(block["tanggal"][0]))
            field = put(f"tanggal_{prefix}", block["tanggal"], normalized=parsed.isoformat() if parsed else "")
            if parsed:
                dates[prefix] = (parsed, block["tanggal"])
            else:
                mismatch(
                    field.group, field.label, block["tanggal"], tanggal_text, "", "tanggal atau nama bulan tidak valid"
                )
        if "jabatan" in block or "nama" in block:
            parts = [_clean_value(text[slice(*block[part])]) for part in ("jabatan", "nama") if part in block]
            span = (block.get("jabatan", block.get("nama"))[0], block.get("nama", block.get("jabatan"))[1])
            field = put(f"pejabat_{prefix}", span, value=" / ".join(parts))
            # Kotak jabatan dan nama saja, tanpa baris "ttd." di antaranya.
            field.bboxes = tuple(
                rect for part in ("jabatan", "nama") if part in block for rect in doc.locate(*block[part])[1]
            )

    # LN/TLN: setelah blok tanda tangan (huruf kapital di awal baris), atau di
    # header hal. 1 sebelum blok judul (format LN). Tanpa blok tanda tangan
    # tidak ada zona aman untuk baris LN, jadi hanya header yang dicari.
    signatures = [block["end"] for block in (penetapan, pengundangan) if block]
    after_signature = max(signatures) if signatures else len(text)
    header_end = title["start"] if title else 0
    ln = next((m for m in (p.search(text, after_signature) for p in _LN_PATTERNS) if m), None)
    header_ln = _HEADER_LN_PATTERN.search(text, 0, header_end) if re.search(
        r"LEMBARAN\s+NEGARA", text[:header_end]
    ) else None
    if ln and header_ln and (_normalize_nomor(ln.group("nomor")), ln.group("tahun")) != (
        _normalize_nomor(header_ln.group("nomor")), header_ln.group("tahun")
    ):
        mismatch(
            "PENGUNDANGAN", "Nomor LN (header hal. 1)", header_ln.span(), header_ln.group(0),
            f"No.{ln.group('nomor')}, {ln.group('tahun')}", "header hal. 1 berbeda dengan baris Lembaran Negara",
        )
    ln = ln or header_ln
    if ln:
        put("nomor_ln", ln.span("nomor"), normalized=_normalize_nomor(ln.group("nomor")))
        put("tahun_pengundangan", ln.span("tahun"))
    elif "pengundangan" in dates:
        parsed, span = dates["pengundangan"]
        put("tahun_pengundangan", span, value=str(parsed.year))
    tln = _TLN_PATTERN.search(text, after_signature) or _HEADER_TLN_PATTERN.search(text, 0, header_end)
    # Dokumen Penjelasan saja (TLN): nomor TLN dan rujukan LN ada di header hal. 1.
    header = text[:header_end]
    is_penjelasan_only = bool(re.search(r"^PENJELASAN\b", header, re.M))
    is_lampiran_only = bool(re.search(r"^LAMPIRAN\b", header, re.M))
    if is_penjelasan_only:
        tln = tln or _HEADER_TLN_NO_PATTERN.search(text, 0, header_end)
        reference = _HEADER_LN_REFERENCE_PATTERN.search(text, 0, header_end)
        if reference and not ln:
            ln = reference
            put("nomor_ln", ln.span("nomor"), normalized=_normalize_nomor(ln.group("nomor")))
            put("tahun_pengundangan", ln.span("tahun"))
    if tln:
        put("nomor_tln", tln.span("nomor"), normalized=_normalize_nomor(tln.group("nomor")))

    # Alasan sah blok tanda tangan tidak ada: field-nya opsional (INFO), bukan masalah.
    signature_fields = {
        "penetapan": ("tempat_penetapan", "tanggal_penetapan", "pejabat_penetapan"),
        "pengundangan": ("tanggal_pengundangan", "pejabat_pengundangan"),
    }
    reasons = {}
    if is_penjelasan_only or is_lampiran_only:
        kind = "Penjelasan" if is_penjelasan_only else "Lampiran"
        reasons = {part: f"dokumen {kind} saja, tanpa blok tanda tangan" for part in signature_fields}
    else:
        if not penetapan and _UNSIGNED_UU_PATTERN.search(text):
            reasons["penetapan"] = "sah tanpa tanda tangan Presiden (Pasal 20 ayat (5) UUD 1945)"
        if not pengundangan and _NOT_PROMULGATED_PATTERN.search(text):
            reasons["pengundangan"] = "tidak diundangkan: mulai berlaku pada tanggal ditetapkan"
    for part, reason in reasons.items():
        if (part == "penetapan" and penetapan) or (part == "pengundangan" and pengundangan):
            continue
        for key in signature_fields[part]:
            missing_detail.setdefault(key, ("INFO", reason))

    # --- Cek konsistensi ---
    if title:
        expected = {
            "jenis": found["jenis"].normalized if "jenis" in found else "",
            "nomor": found["nomor"].normalized,
            "tahun": found["tahun"].value if "tahun" in found else "",
        }
        # Peraturan yang dirujuk di "tentang" (mis. Perpu yang ditetapkan menjadi UU,
        # uu2-2015 / UU 7/2023) boleh punya Penjelasan/Lampiran sendiri di dokumen ini.
        tentang_text = found["tentang"].value if "tentang" in found else ""
        referenced = {
            (_normalize_nomor(m.group(1)), m.group(2))
            for m in re.finditer(r"NOMOR\s+([\w./-]+?)\.?\s+TAHUN\s+(\d{4})", tentang_text, re.I)
        }
        for pattern, where in ((_PENJELASAN_PATTERN, "Penjelasan"), (_LAMPIRAN_PATTERN, "Lampiran")):
            for match in pattern.finditer(text, search_from):
                ocr = title_ocr or doc.is_ocr(match.start())
                row = doc.row_index(match.start())
                # Contoh format di Lampiran UU 12/2011 ("Contoh:" / "PENJELASAN ATAS ... NOMOR 3 TAHUN 2011").
                if row and "contoh" in doc.row_text(row - 1).lower():
                    continue
                actual = {
                    "jenis": _jenis_code(match.group("jenis")),
                    "nomor": _normalize_nomor(match.group("nomor"), ocr),
                    "tahun": match.group("tahun"),
                }
                if (actual["nomor"], actual["tahun"]) in referenced:
                    continue
                expected_nomor = _normalize_nomor(found["nomor"].value, ocr)
                for part, label in (("jenis", "Jenis"), ("nomor", "Nomor"), ("tahun", "Tahun")):
                    wanted = expected_nomor if part == "nomor" else expected[part]
                    if actual[part] and wanted and actual[part] != wanted:
                        mismatch(
                            "IDENTITAS", f"{label} ({where})", match.span(part), _clean_value(match.group(part)),
                            expected[part], f"judul {where} berbeda dengan judul peraturan ({expected[part]})",
                        )
    if "tahun" in found and "penetapan" in dates:
        parsed, span = dates["penetapan"]
        if str(parsed.year) != found["tahun"].value:
            mismatch(
                "PENETAPAN", "Tahun penetapan", span, _clean_value(text[slice(*span)]), found["tahun"].value,
                f"tahun penetapan {parsed.year} berbeda dengan tahun di judul ({found['tahun'].value})",
            )
    if "penetapan" in dates and "pengundangan" in dates and dates["pengundangan"][0] < dates["penetapan"][0]:
        parsed, span = dates["pengundangan"]
        mismatch(
            "PENGUNDANGAN", "Tanggal pengundangan", span, _clean_value(text[slice(*span)]),
            dates["penetapan"][0].isoformat(), "tanggal pengundangan sebelum tanggal penetapan",
        )
    if ln and "pengundangan" in dates and str(dates["pengundangan"][0].year) != ln.group("tahun"):
        mismatch(
            "PENGUNDANGAN", "Tahun Lembaran Negara", ln.span("tahun"), ln.group("tahun"),
            str(dates["pengundangan"][0].year), "tahun LN berbeda dengan tahun tanggal pengundangan",
        )
    if ln:
        for match in _RUNNING_HEADER_PATTERN.finditer(text):
            if (_normalize_nomor(match.group("nomor")), match.group("tahun")) != (
                found["nomor_ln"].normalized, found["tahun_pengundangan"].value
            ):
                mismatch(
                    "PENGUNDANGAN", "Header halaman", match.span(), match.group(0),
                    f"{found['tahun_pengundangan'].value}, No.{found['nomor_ln'].normalized}",
                    "header halaman berbeda dengan nomor/tahun Lembaran Negara",
                )

    return collector.fields(missing_detail)


# --- Metadata terjemahan resmi berbahasa Inggris (Peraturan_0911/TERJEMAHAN) ---
# Judul: "LAW OF THE REPUBLIC OF INDONESIA / NUMBER 1 OF 1979 / ON / EXTRADITION".
# Tanda tangan: "Enacted in Jakarta / on 18 January 1979 / PRESIDENT ... / signed /
# SOEHARTO", lalu "Promulgated in Jakarta / ...". Baris LN: "STATE GAZETTE OF THE
# REPUBLIC OF INDONESIA OF 2011 NUMBER 49" (juga "YEAR 2025 NUMBER 162" dan "NUMBER
# 5 OF 2004"). TLN: "SUPPLEMENT TO THE STATE GAZETTE ... NUMBER 5248". Halaman
# tanda tangan umumnya stempel hasil scan, jadi teksnya bisa rusak ("2OA4",
# "Jaka-rta"). Sitasi di batang tubuh memakai huruf campuran ("State Gazette"),
# sehingga pola huruf kapital di awal baris tidak mengenainya.
JENIS_PERATURAN_EN = {
    "GOVERNMENT REGULATION IN LIEU OF LAW": "PERPU",
    "GOVERNMENT REGULATION": "PP",
    "PRESIDENTIAL REGULATION": "PERPRES",
    "PRESIDENTIAL DECREE": "KEPPRES",
    "PRESIDENTIAL INSTRUCTION": "INPRES",
    "MINISTERIAL REGULATION": "PERMEN",
    "REGIONAL REGULATION": "PERDA",
    "EMERGENCY LAW": "UUDRT",
    "LAW": "UU",
}
_JENIS_EN_ALT = "|".join(sorted((re.escape(key).replace(r"\ ", r"\s+") for key in JENIS_PERATURAN_EN), key=len, reverse=True))
_EN_OF_INDONESIA = r"(?:\s+OF\s+THE\s+REPUBLIC(?:\s+OF)?\s+INDONESIA)?"
_EN_NUMBER_YEAR = r"NUMBER\s*:?\s*(?P<nomor>[\w./-]+?)\.?\s+(?:OF|YEAR)\s+(?P<tahun>(?:18|19|20)\d{2})(?![\w/])"
_EN_TITLE_PATTERN = re.compile(
    rf"^(?:THE\s+)?(?P<jenis>(?:{_JENIS_EN_ALT}){_EN_OF_INDONESIA})\s+{_EN_NUMBER_YEAR}", re.M
)
_EN_TITLE_END_PATTERN = re.compile(
    r"^(?:(?:BY|WITH)\s+THE\s+(?:BLESSINGS?|GRACE)|(?:THE\s+)?PRESIDENT\s+OF\s+THE\s+REPUBLIC|"
    r"Considering|CONSIDERING|Having\s+considered|HAVING\s+CONSIDERED)"
)
_EN_ANCHOR_TAIL = r"[\s.]*(?P<tempat>[^\n]*?)(?=\s+(?i:on)\s+\S|[ .,]*$)"
# "Issued in Jakarta" (UU 16/2011); huruf awal bisa rusak di stempel hasil scan ("trnacted", UU 4/2011).
_EN_ENACTED_ANCHOR = re.compile(
    rf"^(?:\S{{0,2}}nacted|ENACTED|Ratified|RATIFIED|Issued|ISSUED)\s*(?i:in|at)\b{_EN_ANCHOR_TAIL}", re.M
)
_EN_PROMULGATED_ANCHOR = re.compile(
    rf"^(?:Promulgated|PROMULGATED)(?:\s*(?i:in|at)\b{_EN_ANCHOR_TAIL})?(?=\s+(?i:on|ort)\s+\S|[ .,]*$)", re.M
)
# Huruf yang sering terbaca menggantikan angka pada stempel hasil scan. Contoh format
# di Lampiran UU 13/2022 ("on ...") tidak cocok, sehingga blok contoh itu dilewati.
_EN_DIGIT = r"[\dOolIiLAg]"
_EN_DIGIT_FOLD = str.maketrans({"O": "0", "o": "0", "l": "1", "I": "1", "i": "1", "L": "1", "A": "0", "g": "9"})
_EN_DATE_PATTERN = re.compile(
    rf"(?:^|\s)(?i:on|an|ort|0n)\s+(?P<tanggal>{_EN_DIGIT}{{1,2}}\s*[^\W\d_]+[\s,]*[12]{_EN_DIGIT}{{3}})(?!\w)", re.M
)
# Cadangan: tanggal yang terlalu rusak ("on 2 i. April 2Ol7") dilaporkan apa adanya, asal memuat angka.
_EN_DATE_RAW_PATTERN = re.compile(r"(?:^|\s)(?i:on|an|ort|0n)\s+(?P<tanggal>[^\n]*\d[^\n]*)", re.M)
_EN_LN_START = r"^STATE\s+GAZ[\s\S]{0,70}?"
_EN_LN_PATTERNS = (
    re.compile(rf"{_EN_LN_START}\b(?:OF|YEAR)\s+(?P<tahun>[12]{_EN_DIGIT}{{3}})\s+NUMBER\s+(?P<nomor>{_EN_DIGIT}+)\b", re.M),
    re.compile(rf"{_EN_LN_START}\bNUMBER\s+(?P<nomor>{_EN_DIGIT}+)\s+(?:OF|YEAR)\s+(?P<tahun>[12]{_EN_DIGIT}{{3}})\b", re.M),
)
_EN_LN_ROW = re.compile(r"^STATE\s+GAZ")
_EN_TLN_PATTERN = re.compile(
    r"^SUPPLEMENT\s+(?:TO|OF)\s+(?:THE\s+)?STATE\s+GAZ\S*(?:\s+OF\s+THE\s+REPUBLIC\s+OF\s+INDONESIA)?"
    r"(?:\s+OF\s+\d{4})?\s+NUMBER\s+(?P<nomor>\d+)",
    re.M,
)
_EN_REFERENCE_TAIL = rf"(?P<jenis>[^\n]+?(?:\n[^\n]+?)?)\s+{_EN_NUMBER_YEAR}"
_EN_ELUCIDATION_PATTERN = re.compile(rf"^ELUCIDATION\s+(?:OF|ON|TO)\s+(?:THE\s+)?{_EN_REFERENCE_TAIL}", re.M)
_EN_ANNEX_PATTERN = re.compile(rf"^ANNEX(?:\s+[IVXLC]+)?(?:\s+(?:OF|TO))?\s+(?:THE\s+)?{_EN_REFERENCE_TAIL}", re.M)
_EN_FILENAME_PATTERN = re.compile(r"uu-no-(\d+)-tahun-(\d{4})", re.I)
_MONTHS_EN = {
    **_BULAN, "january": 1, "february": 2, "march": 3, "may": 5, "june": 6, "july": 7, "august": 8,
}


def _parse_date_en(text: str):
    """"14 January 2OA4" -> date(2004, 1, 14), atau None; angka yang terbaca sebagai huruf dipulihkan."""
    match = re.fullmatch(rf"({_EN_DIGIT}{{1,2}})\s*([^\W\d_]+?)[\s,]*({_EN_DIGIT}{{4}})", re.sub(r"\s+", " ", text.strip(" ,.")))
    if not match or match.group(2).lower() not in _MONTHS_EN:
        return None
    day, year = (match.group(k).translate(_EN_DIGIT_FOLD) for k in (1, 3))
    try:
        return date(int(year), _MONTHS_EN[match.group(2).lower()], int(day))
    except ValueError:
        return None


def _jenis_code_en(text: str) -> str:
    text = re.sub(r"\s+", " ", text.upper()).removeprefix("THE ")
    return next((JENIS_PERATURAN_EN[key] for key in sorted(JENIS_PERATURAN_EN, key=len, reverse=True) if text.startswith(key)), "")


def _find_title_block_en(doc: _DocumentText) -> Optional[dict]:
    """Blok judul di halaman pertama; baris nomor halaman di atasnya ("- 1 -") dilewati oleh pola awal baris."""
    if not doc.rows:
        return None
    first_page = doc.rows[0][2]
    page_end = next((row[0] for row in doc.rows if row[2] != first_page), len(doc.text))
    match = _EN_TITLE_PATTERN.search(doc.text, 0, page_end)
    if not match:
        return None
    block = {"start": match.start(), "jenis": match.span("jenis")}
    _set_nomor_tahun(block, 0, match)
    row = doc.row_index(match.end())
    tentang_row, tentang_offset = _tentang_start(doc, row, match.end() - doc.rows[row][0], word="ON")
    return _finish_title_block(doc, block, doc.row_index(match.start()), tentang_row, tentang_offset, _EN_TITLE_END_PATTERN)


def detect_metadata_en(pages: list, filename: str = "") -> list:
    """
    detect_metadata untuk dokumen dominan berbahasa Inggris. Field dan kategorinya
    sama, sehingga penandaan PDF dan laporan tidak perlu dibedakan. Tahun nama file
    "uu-no-15-tahun-2011" juga dicek terhadap judul (terjemahan UU 15/2019 tersimpan
    dengan nama itu di korpus).
    """
    doc = _DocumentText(pages)
    text = doc.text
    collector = _MetadataCollector(doc)
    found, put, mismatch = collector.found, collector.put, collector.mismatch

    title = _find_title_block_en(doc)
    search_from = 0
    if title:
        search_from = title["end"]
        put("judul", (title["start"], title["end"]))
        put("jenis", title["jenis"], normalized=_jenis_code_en(text[slice(*title["jenis"])]))
        put("nomor", title["nomor"], normalized=_normalize_nomor(text[slice(*title["nomor"])]))
        put("tahun", title["tahun"])
        if "tentang" in title:
            put("tentang", title["tentang"])

    stop = (_EN_ENACTED_ANCHOR, _EN_PROMULGATED_ANCHOR, _EN_LN_ROW)
    find = lambda anchor, start: _find_signature(  # noqa: E731
        doc, anchor, start, date_patterns=(_EN_DATE_PATTERN, _EN_DATE_RAW_PATTERN), stop_patterns=stop
    )
    enacted = find(_EN_ENACTED_ANCHOR, search_from)
    promulgated = find(_EN_PROMULGATED_ANCHOR, enacted["start"] if enacted else search_from)
    dates = {}
    for prefix, block in (("penetapan", enacted), ("pengundangan", promulgated)):
        if not block:
            continue
        if block.get("tempat") and block["tempat"][0] < block["tempat"][1]:
            field = put(f"tempat_{prefix}", block["tempat"])
            # Stempel hasil scan: "Jaka-rta", "..Iakarta", "Ia,karta".
            if field.value != "Jakarta" and fuzz.ratio(field.value.lower(), "jakarta") >= 70:
                field.normalized = "Jakarta"
        parsed = _parse_date_en(text[slice(*block["tanggal"])])
        field = put(f"tanggal_{prefix}", block["tanggal"], normalized=parsed.isoformat() if parsed else "")
        if parsed:
            dates[prefix] = (parsed, block["tanggal"])
        else:
            mismatch(field.group, field.label, block["tanggal"], field.value, "", "tanggal atau nama bulan tidak valid")
        if "jabatan" in block or "nama" in block:
            parts = [_clean_value(text[slice(*block[part])]) for part in ("jabatan", "nama") if part in block]
            span = (block.get("jabatan", block.get("nama"))[0], block.get("nama", block.get("jabatan"))[1])
            field = put(f"pejabat_{prefix}", span, value=" / ".join(parts))
            field.bboxes = tuple(
                rect for part in ("jabatan", "nama") if part in block for rect in doc.locate(*block[part])[1]
            )

    signature_end = max((block["end"] for block in (enacted, promulgated) if block), default=search_from)
    ln = next((m for m in (p.search(text, signature_end) for p in _EN_LN_PATTERNS) if m), None)
    if ln:
        ln_year = ln.group("tahun").translate(_EN_DIGIT_FOLD)
        put("nomor_ln", ln.span("nomor"), normalized=_normalize_nomor(ln.group("nomor").translate(_EN_DIGIT_FOLD)))
        put("tahun_pengundangan", ln.span("tahun"), normalized=ln_year)
    elif "pengundangan" in dates:
        parsed, span = dates["pengundangan"]
        put("tahun_pengundangan", span, value=str(parsed.year))
    # TLN ditulis di akhir Penjelasan; contoh format di Lampiran tidak memuat angka.
    tln = None
    for tln in _EN_TLN_PATTERN.finditer(text, search_from):
        pass
    if tln:
        put("nomor_tln", tln.span("nomor"), normalized=_normalize_nomor(tln.group("nomor")))

    # --- Cek konsistensi ---
    if title:
        title_key = (found["nomor"].normalized, found["tahun"].value)
        # Lampiran UU 13/2022 memuat contoh judul peraturan lain ("Example 2: ... NUMBER 5
        # OF 2014"), jadi cukup satu judul Penjelasan/Lampiran yang cocok dengan judul.
        for pattern, where in ((_EN_ELUCIDATION_PATTERN, "Penjelasan"), (_EN_ANNEX_PATTERN, "Lampiran")):
            headings = list(pattern.finditer(text, search_from))
            keys = [(_normalize_nomor(m.group("nomor")), m.group("tahun")) for m in headings]
            if not headings or title_key in keys:
                for match, key in zip(headings, keys):
                    code = _jenis_code_en(match.group("jenis"))
                    if key == title_key and code and found["jenis"].normalized and code != found["jenis"].normalized:
                        mismatch(
                            "IDENTITAS", f"Jenis ({where})", match.span("jenis"), _clean_value(match.group("jenis")),
                            found["jenis"].normalized, f"judul {where} berbeda dengan judul peraturan",
                        )
                continue
            match = headings[0]
            for part, label, actual, wanted in (
                ("nomor", "Nomor", keys[0][0], title_key[0]),
                ("tahun", "Tahun", keys[0][1], title_key[1]),
            ):
                if actual != wanted:
                    mismatch(
                        "IDENTITAS", f"{label} ({where})", match.span(part), match.group(part), wanted,
                        f"judul {where} berbeda dengan judul peraturan ({wanted})",
                    )
        name = _EN_FILENAME_PATTERN.search(filename)
        if name and (_normalize_nomor(name.group(1)), name.group(2)) != title_key:
            mismatch(
                "IDENTITAS", "Nama file", title["nomor"], f"nomor {name.group(1)} tahun {name.group(2)}",
                f"nomor {title_key[0]} tahun {title_key[1]}", "nama file berbeda dengan nomor/tahun di judul dokumen",
                status="REVIEW",
            )
    if "tahun" in found and "penetapan" in dates:
        parsed, span = dates["penetapan"]
        if str(parsed.year) != found["tahun"].value:
            mismatch(
                "PENETAPAN", "Tahun penetapan", span, _clean_value(text[slice(*span)]), found["tahun"].value,
                f"tahun penetapan {parsed.year} berbeda dengan tahun di judul ({found['tahun'].value})",
            )
    if "penetapan" in dates and "pengundangan" in dates and dates["pengundangan"][0] < dates["penetapan"][0]:
        parsed, span = dates["pengundangan"]
        mismatch(
            "PENGUNDANGAN", "Tanggal pengundangan", span, _clean_value(text[slice(*span)]),
            dates["penetapan"][0].isoformat(), "tanggal pengundangan sebelum tanggal penetapan",
        )
    if ln and "pengundangan" in dates and str(dates["pengundangan"][0].year) != ln_year:
        mismatch(
            "PENGUNDANGAN", "Tahun Lembaran Negara", ln.span("tahun"), ln.group("tahun"),
            str(dates["pengundangan"][0].year), "tahun LN berbeda dengan tahun tanggal pengundangan",
        )

    # Blok tanda tangan terjemahan sering berupa stempel gambar tanpa teks (kadang hanya
    # nomor halaman); tanpa OCR halamannya terlewat, jadi alasannya disebutkan.
    last_page = max((page_number for page_number, _, _ in pages), default=0)
    with_text = {
        page_number
        for page_number, words, _ in pages
        if sum(len(item["text"]) for item in words) >= NATIVE_TEXT_THRESHOLD
    }
    image_pages = sorted(set(range(1, last_page + 1)) - with_text)
    missing_detail = {}
    if image_pages:
        listed = ", ".join(str(number) for number in image_pages[:5])
        detail = f"tidak ditemukan; mungkin ada di halaman gambar tanpa teks yang belum di-OCR (hal. {listed})"
        for key, _, _, required in METADATA_FIELDS:
            if key not in found:
                missing_detail[key] = ("REVIEW" if required else "INFO", detail)
    return collector.fields(missing_detail)


def metadata_candidates(fields: list, filename: str, first_page: int = 1) -> list:
    """
    TypoCandidate untuk penandaan PDF (kotak + label margin) dari hasil
    detect_metadata(). METADATA_MISSING wajib (REVIEW) diberi label margin di
    hal. pertama sejajar blok judul (atau di atas halaman kalau judul pun tidak
    ditemukan); MISSING opsional hanya tercatat di CSV.
    """
    judul = next((f for f in fields if f.field == "judul" and f.bboxes), None)
    anchor_page, anchor = (judul.page, judul.bboxes[0]) if judul else (first_page, (0, 0, 0, 0))
    candidates = []
    for field in fields:
        if field.category == METADATA_MISSING:
            if field.status != "REVIEW":
                continue
            page, bboxes = anchor_page, ()
            bbox = anchor
        elif field.bboxes:
            page, bboxes, bbox = field.page, field.bboxes, field.bboxes[0]
            if field.field == "judul":
                # Blok judul diberi satu kotak gabungan (lihat _box_metadata);
                # bagian-bagiannya (jenis, nomor, tentang) punya kotak sendiri.
                union = fitz.Rect(bbox)
                for rect in bboxes[1:]:
                    union |= fitz.Rect(rect)
                bbox = tuple(union)
        else:
            continue
        suggestion = field.normalized if field.normalized != field.value else ""
        candidates.append(
            TypoCandidate(
                file=filename,
                page=page,
                original_word=field.value,
                suggestion=suggestion,
                similarity=100.0,
                bbox=bbox,
                block=0,
                line=0,
                word=0,
                status=field.status,
                source="metadata",
                category=field.category,
                detail=field.detail,
                bboxes=bboxes,
                field_label=field.label,
            )
        )
    return candidates


def export_metadata_csv(fields: list, output_path: Path) -> None:
    """Satu baris per field metadata (termasuk MISSING) plus temuan MISMATCH."""
    rows = []
    for field in fields:
        row = asdict(field)
        bboxes = row.pop("bboxes")
        if bboxes:
            union = fitz.Rect(bboxes[0])
            for rect in bboxes[1:]:
                union |= fitz.Rect(rect)
            row["x0"], row["y0"], row["x1"], row["y1"] = tuple(union)
        rows.append(row)
    columns = ["field", "label", "group", "value", "normalized", "page", "x0", "y0", "x1", "y1", "status", "category", "detail"]
    pd.DataFrame(rows, columns=columns).to_csv(output_path, index=False, encoding="utf-8-sig")


def historical_spelling_density(pages: list, dict_set: set, stemmer) -> tuple:
    """
    (kata berejaan lama per 1.000 kata, jumlah kata) di halaman dokumen: kata
    tak dikenal dictionary bermarker oe/dj/tj/nj/sj atau "jang" yang bentuk
    modernnya valid.
    """
    tokens = [normalize_word(item["text"]) for _, words, _ in pages for item in words]
    tokens = [token for token in tokens if len(token) >= 3 and token.isalpha()]
    hits = sum(
        1
        for token in tokens
        if (token == "jang" or any(marker in token for marker in _HISTORICAL_MARKERS))
        and not _is_dictionary_valid(token, dict_set, stemmer)
        and any(_is_dictionary_valid(modern, dict_set, stemmer) for modern in _historical_forms(token))
    )
    return (1000 * hits / len(tokens) if tokens else 0.0), len(tokens)


def _unknown_word_ratio(words: list, dict_set: set, stemmer, categories: dict) -> float:
    """
    Rasio kata (>= 3 huruf) yang tidak dikenal dictionary, korpus, maupun kamus
    Inggris: ukuran kualitas teks OCR. Kamus Inggris ikut dihitung supaya halaman
    terjemahan tidak dinilai dari kosakata Indonesia saja.
    """
    tokens = [normalize_word(item["text"]) for item in words]
    tokens = [token for token in tokens if len(token) >= 3 and token.isalpha()]
    if not tokens:
        return 1.0
    known = categories["common_df"]
    english = categories.get("english_full") or ()
    unknown = sum(
        1
        for token in tokens
        if token not in known and token not in english and not _is_dictionary_valid(token, dict_set, stemmer)
    )
    return unknown / len(tokens)


def _better_ocr_text(
    page: fitz.Page, layer_words: list, dict_set: set, stemmer, categories: dict, verbose: bool, filename: str
) -> tuple:
    """
    Halaman scan dengan text layer OCR tak terlihat (ocr_layer): OCR ulang
    dengan Tesseract, lalu pakai teks yang kata tak dikenalnya lebih sedikit.
    Pada 6 PDF JDIH 2023-2025 (24 halaman), text layer bawaan memuat 2,41%
    kata rusak ("fresioen", "kmbaran"), OCR ulang 300 dpi 1,03% - sisanya
    sebagian besar nama tempat. Return (words, source).
    """
    try:
        ocr_words = extract_words_ocr(page, OCR_DPI / 72, OCR_LANG)
    except Exception as exc:
        if verbose:
            print(f"[OCR ERROR] {filename} hal.{page.number + 1}: {exc}")
        return layer_words, "ocr_layer"
    layer_ratio = _unknown_word_ratio(layer_words, dict_set, stemmer, categories)
    ocr_ratio = _unknown_word_ratio(ocr_words, dict_set, stemmer, categories)
    if verbose:
        print(f"[REOCR] {filename} hal.{page.number + 1}: kata tak dikenal layer {layer_ratio:.1%}, OCR {ocr_ratio:.1%}")
    return (ocr_words, "ocr") if ocr_ratio < layer_ratio else (layer_words, "ocr_layer")


def _signer_name_tokens(fields: list) -> set:
    """Token nama penandatangan ("jabatan / NAMA") dari metadata, untuk PROPER_NAME."""
    tokens = set()
    for field in fields:
        if field.field.startswith("pejabat_") and " / " in field.value:
            tokens.update(normalize_word(part) for part in field.value.rsplit(" / ", 1)[1].split())
    tokens.discard("")
    return tokens


def _report(progress: Optional[Callable], stage: str, done: int, total: int, note: str = "") -> None:
    """
    Laporkan kemajuan ke pemanggil (halaman web): stage "extract" (baca teks /
    OCR per halaman, note="ocr" sebelum halaman di-OCR), "classify" (per
    halaman), "output" (highlight, catatan margin, simpan PDF dan CSV).
    """
    if progress is not None:
        progress(stage, done, total, note)


@dataclass
class DocumentAnalysis:
    """Hasil analyze_pdf: semua yang dibutuhkan untuk menandai dan melaporkan satu PDF."""

    candidates: list
    metadata_fields: list
    meta_candidates: list
    pages: list  # (page_number, words setelah rejoin, source)
    pages_skipped: int
    year: Optional[int]
    historical_era: bool
    encoding_fixes: dict
    historical_density: float = 0.0  # kata berejaan lama per 1.000 kata
    historical_document: bool = False  # ditulis dalam ejaan lama (bukan salinan EYD)
    ocr_signatures: dict = None  # ocr_token_signatures sebelum pemetaan OCR_*
    language: str = "id"  # "id", "en", atau "campuran" (halaman Inggris dan Indonesia)
    english_pages: int = 0


def analyze_pdf(
    doc: fitz.Document,
    pdf_path: Path,
    dict_set,
    dict_list,
    stemmer,
    categories,
    verbose: bool = False,
    ocr_enabled: bool = True,
    progress: Optional[Callable] = None,
    ocr_confusions: Optional[set] = None,
) -> DocumentAnalysis:
    """
    Extract (native, fallback OCR per halaman) -> perbaikan encoding per
    dokumen -> metadata -> classify, tanpa mengubah `doc`. Dipisah dari
    process_pdf supaya evaluasi korpus (eval/) tidak perlu menulis PDF.
    `progress(stage, done, total, note)` dipanggil per halaman (lihat _report).
    """
    year = detect_document_year(pdf_path, doc)
    page_total = len(doc)

    # Pass 1: ekstraksi seluruh halaman dulu, karena perbaikan encoding
    # dipelajari dari statistik satu dokumen penuh.
    pages = []
    pages_skipped = 0
    for page_number, page in enumerate(doc, start=1):
        _report(progress, "extract", page_number - 1, page_total)
        native_text = page.get_text().strip()

        if len(native_text) >= NATIVE_TEXT_THRESHOLD:
            words = extract_words(page)
            source = "ocr_layer" if is_ocr_text_layer(page) else "native"
            if source == "native":
                mark_italic_words(page, words)
            elif ocr_enabled and REOCR_TEXT_LAYER:
                _report(progress, "extract", page_number - 1, page_total, "ocr")
                words, source = _better_ocr_text(page, words, dict_set, stemmer, categories, verbose, pdf_path.name)
        elif ocr_enabled:
            _report(progress, "extract", page_number - 1, page_total, "ocr")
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
    _report(progress, "extract", page_total, page_total)

    encoding_fixes = learn_encoding_fixes(pages, dict_set, stemmer)
    all_candidates = apply_encoding_fixes(pages, encoding_fixes, pdf_path.name, dict_set, stemmer)
    if verbose and encoding_fixes:
        print(f"[ENCODING] {pdf_path.name}: " + ", ".join(f"'{ch}' -> '{r}'" for ch, r in encoding_fixes.items()))
    # Bahasa per halaman: terjemahan resmi UU berbahasa Inggris, atau lampiran
    # naskah perjanjian. Halaman pendek mengikuti mayoritas dokumen.
    languages = {page_number: page_language(words, dict_set, stemmer, categories) for page_number, words, _ in pages}
    decided = [language for language in languages.values() if language]
    majority = "en" if decided.count("en") * 2 > len(decided) else "id"
    languages = {page_number: language or majority for page_number, language in languages.items()}
    english_pages = sum(language == "en" for language in languages.values())
    language = "id" if not english_pages else "en" if english_pages == len(languages) else "campuran"
    english_dominant = english_pages * 2 > len(languages)
    indonesian_pages = [page for page in pages if languages[page[0]] == "id"]

    density, token_count = historical_spelling_density(indonesian_pages, dict_set, stemmer)
    historical_document = token_count >= HISTORICAL_DENSITY_MIN_TOKENS and density >= HISTORICAL_DENSITY_MIN
    historical_era = historical_document or (year is not None and year < HISTORICAL_ERA_END_YEAR)

    # Metadata dibaca dari kata yang encoding-nya sudah diperbaiki ("UNDANG-UNDANG")
    # tapi belum di-rejoin (bbox masih per kata). Kandidatnya sengaja terpisah dari
    # all_candidates: tidak ikut frequency downgrade maupun _typos.csv/_summary.csv.
    if not DETECT_METADATA:
        metadata_fields = []
    elif english_dominant:
        metadata_fields = detect_metadata_en(pages, pdf_path.name)
    else:
        metadata_fields = detect_metadata(pages)
    meta_candidates = metadata_candidates(metadata_fields, pdf_path.name, pages[0][0] if pages else 1)

    # Pass 2: rejoin + klasifikasi per halaman. Halaman Inggris digabung memakai
    # kamus Inggris ("deter-" + "mination").
    english_full = categories.get("english_full") or set()
    pages = [
        (
            page_number,
            rejoin_split_words(
                words,
                english_full if languages[page_number] == "en" else dict_set,
                NO_STEMMER if languages[page_number] == "en" else stemmer,
                filename=pdf_path.name,
                page_number=page_number,
                verbose=verbose,
            ),
            source,
        )
        for page_number, words, source in pages
    ]
    document_token_counts = Counter(normalize_word(item["text"]) for _, words, _ in pages for item in words)
    document_vocabulary = set(document_token_counts)
    document_categories = {
        **categories,
        "document_names": _signer_name_tokens(metadata_fields),
        "document_token_counts": document_token_counts,
        "document_vocabulary": document_vocabulary,
        # Kata dictionary (exact) yang dipakai di dokumen ini: dasar konfirmasi
        # saran kandidat REVIEW di _attested_suggestion.
        "document_dictionary_words": sorted(document_vocabulary & dict_set),
    }
    english_categories = {
        **document_categories,
        "document_dictionary_words": sorted(document_vocabulary & (categories.get("english") or set())),
    }
    for done, (page_number, words, source) in enumerate(pages):
        _report(progress, "classify", done, len(pages))
        english = languages[page_number] == "en"
        all_candidates.extend(
            process_page(
                doc[page_number - 1],
                page_number,
                pdf_path.name,
                dict_set,
                dict_list,
                stemmer,
                words=words,
                categories=english_categories if english else document_categories,
                source=source,
                historical_era=historical_era,
                language=languages[page_number],
            )
        )
        if source == "native":
            all_candidates.extend(
                detect_repeated_words_en(words, page_number, pdf_path.name)
                if english
                else detect_context_spacing(words, page_number, pdf_path.name, dict_set, stemmer, document_categories)
            )

    _report(progress, "classify", len(pages), len(pages))

    ocr_signatures = ocr_token_signatures(all_candidates)
    classify_ocr_candidates(all_candidates, ocr_confusions)
    apply_frequency_downgrade(all_candidates, FREQUENCY_THRESHOLD)
    if historical_document:
        for c in all_candidates:
            if c.category == "HISTORICAL_SPELLING":
                c.highlight = False
                c.detail = f"dokumen berejaan lama ({density:.0f} per 1.000 kata); hanya CSV"
    # Istilah asing cukup ditandai sekali per dokumen: lampiran daftar produk PP
    # 28/2021 mengulang "quick response code" dan "printed circuit board" di
    # ratusan halaman (942 highlight biru -> 387).
    seen_foreign = set()
    for c in all_candidates:
        if c.category == "FOREIGN_TERM" and c.highlight:
            token = normalize_word(c.original_word)
            if token in seen_foreign:
                c.highlight = False
                c.detail = f"{c.detail}; kemunculan berikutnya (hanya CSV)" if c.detail else "kemunculan berikutnya (hanya CSV)"
            seen_foreign.add(token)
    return DocumentAnalysis(
        all_candidates, metadata_fields, meta_candidates, pages, pages_skipped, year, historical_era, encoding_fixes,
        density, historical_document, ocr_signatures, language, english_pages,
    )


def process_pdf(
    pdf_path: Path,
    output_dir: Path,
    dict_set,
    dict_list,
    stemmer,
    categories,
    verbose: bool = False,
    ocr_enabled: bool = True,
    progress: Optional[Callable] = None,
    ocr_confusions: Optional[set] = None,
) -> dict:
    """
    Proses satu PDF end-to-end: analyze_pdf -> highlight -> save.
    Return ringkasan {"status": "ok", "candidates": int, ...}.
    """
    doc = fitz.open(pdf_path)
    analysis = analyze_pdf(
        doc, pdf_path, dict_set, dict_list, stemmer, categories, verbose, ocr_enabled, progress, ocr_confusions
    )
    _report(progress, "output", 0, 1)
    all_candidates = analysis.candidates
    metadata_fields = analysis.metadata_fields
    meta_candidates = analysis.meta_candidates
    pages = analysis.pages
    pages_skipped = analysis.pages_skipped
    year = analysis.year
    historical_era = analysis.historical_era

    highlight_candidates(doc, all_candidates + meta_candidates, SHOW_OCR_NOISE)
    if MARGIN_NOTES:
        page_words = {page_number: words for page_number, words, _ in pages}
        # Satu pemanggilan untuk semua kandidat: add_margin_notes memperlebar
        # halaman tiap kali dipanggil.
        add_margin_notes(doc, all_candidates + meta_candidates, SHOW_OCR_NOISE, page_words)

    stem = pdf_path.stem
    checked_pdf_path = output_dir / f"{stem}_checked.pdf"
    csv_path = output_dir / f"{stem}_typos.csv"
    summary_path = output_dir / f"{stem}_summary.csv"
    metadata_path = output_dir / f"{stem}_metadata.csv"

    doc.save(checked_pdf_path)
    doc.close()

    export_csv(all_candidates, csv_path, SHOW_OCR_NOISE)
    export_summary_csv(all_candidates, summary_path, SHOW_OCR_NOISE)
    if DETECT_METADATA:
        export_metadata_csv(metadata_fields, metadata_path)
    _report(progress, "output", 1, 1)
    metadata = {f.field: f.value for f in metadata_fields if f.category in METADATA_GROUP_CATEGORIES.values()}
    metadata_issues = sum(
        1
        for f in metadata_fields
        if f.category == METADATA_MISMATCH or (f.category == METADATA_MISSING and f.status == "REVIEW")
    )

    high_count = sum(1 for c in all_candidates if c.status == "HIGH")
    review_count = sum(1 for c in all_candidates if c.status == "REVIEW")
    category_counts = Counter(c.category for c in all_candidates)
    highlighted_count = sum(1 for c in all_candidates if _is_highlighted(c, SHOW_OCR_NOISE))

    if verbose:
        skip_note = f", {pages_skipped} halaman dilewati" if pages_skipped else ""
        era_note = f", tahun {year}" if year else ""
        if analysis.language != "id":
            era_note += f", bahasa {analysis.language} ({analysis.english_pages} halaman Inggris)"
        if analysis.historical_document:
            era_note += f", ejaan lama {analysis.historical_density:.0f}/1000 kata (HISTORICAL hanya CSV)"
        elif historical_era:
            era_note += " (era pra-EYD)"
        category_note = ", ".join(f"{category}={count}" for category, count in sorted(category_counts.items()))
        print(
            f"[OK] {pdf_path.name}: {len(all_candidates)} kandidat, {highlighted_count} di-highlight "
            f"(HIGH={high_count}, REVIEW={review_count}"
            f"{', ' + category_note if category_note else ''})"
            f"{era_note}{skip_note} -> {checked_pdf_path.name}, {csv_path.name}, {summary_path.name}"
        )
        if DETECT_METADATA:
            values = [
                f"{label}={metadata[key]}"
                for key, label in (
                    ("nomor", "nomor"), ("tahun", "tahun"), ("tanggal_penetapan", "ditetapkan"),
                    ("tanggal_pengundangan", "diundangkan"), ("nomor_ln", "LN"), ("nomor_tln", "TLN"),
                )
                if key in metadata
            ]
            print(f"[META] {pdf_path.name}: {', '.join(values)}; {metadata_issues} masalah -> {metadata_path.name}")

    return {
        "status": "ok",
        "candidates": len(all_candidates),
        "high": high_count,
        "review": review_count,
        "categories": dict(category_counts),
        "pages_skipped": pages_skipped,
        "metadata": metadata,
        "metadata_issues": metadata_issues,
        "language": analysis.language,
        "english_pages": analysis.english_pages,
    }


def select_corpus_terms(
    doc_freq: dict,
    year_counts: Optional[dict],
    dict_set,
    dict_list,
    stemmer,
    categories: dict,
    min_docs: int = CORPUS_MIN_DOCS,
    min_years: int = CORPUS_MIN_YEARS,
) -> list:
    """
    Token korpus yang layak jadi kosakata valid: doc_freq >= min_docs (dan
    muncul di >= min_years tahun berbeda kalau year_counts diberikan), ASCII,
    dan tanpa leksikon akan menjadi kandidat REVIEW berkategori TYPO/SPACING.
    Urut dari doc_freq terbesar. Lihat build_corpus_lexicon untuk alasan
    setiap pengaman.

    Token yang berjarak satu huruf (dua huruf untuk token >= 8 huruf) dari kata
    umum korpus dibuang: typo yang ter-copy-paste lintas dokumen dan tahun
    ("pelaksanaanya" di 18 dokumen, "negera", "tangal", "intemasional")
    selalu berdekatan dengan kata yang benar, sedangkan istilah sah
    ("habibie", "royong", "satyalancana") tidak.
    """
    base_categories = {**categories, "corpus": set()}
    terms = []
    for token, count in sorted(doc_freq.items(), key=lambda item: (-item[1], item[0])):
        if count < min_docs:
            break
        if not token.isascii() or (year_counts is not None and year_counts.get(token, 0) < min_years):
            continue
        if _near_common_word(token, base_categories):
            continue
        result = classify_word(token, dict_set, dict_list, stemmer, base_categories, historical_era=True)
        if result and result["status"] == "REVIEW" and result["category"] in {"TYPO", "SPACING"}:
            terms.append(token)
    return terms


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

    terms = [
        (term, doc_freq[term])
        for term in select_corpus_terms(doc_freq, None, dict_set, dict_list, stemmer, categories, min_docs)
    ]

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
    global MARGIN_NOTES, SHOW_UNVERIFIED, DETECT_METADATA, REOCR_TEXT_LAYER

    # PDF (terutama hasil OCR/simbol asing) bisa berisi karakter yang tidak ada
    # di codepage default console Windows (mis. minus unicode '−', huruf Sirilik).
    # Tanpa ini, print() pada kata semacam itu akan crash (UnicodeEncodeError)
    # dan menggagalkan seluruh file yang sedang diproses.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    script_dir = Path(__file__).resolve().parent

    parser = argparse.ArgumentParser(description="Typo Detector V2 untuk PDF berbahasa Indonesia")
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
        "--keep-ocr-layer",
        action="store_true",
        help="Jangan OCR ulang halaman scan yang sudah punya text layer OCR (lebih cepat, teks OCR bawaan dipakai)",
    )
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
        "--no-metadata",
        action="store_true",
        help="Jangan deteksi metadata peraturan (judul, penetapan, pengundangan, LN/TLN) dan <stem>_metadata.csv",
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
    DETECT_METADATA = not args.no_metadata
    REOCR_TEXT_LAYER = not args.keep_ocr_layer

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
