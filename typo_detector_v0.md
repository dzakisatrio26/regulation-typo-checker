# Typo Detector V0

## 1. Tujuan

Typo Detector V0 adalah prototype awal untuk mendeteksi typo yang
bersifat obvious pada dokumen PDF berbahasa Indonesia.

Fokus utama versi ini:

-   Mendeteksi typo seperti `Indonsia` → `Indonesia`.
-   Mendeteksi typo seperti `Pemrintah` → `Pemerintah`.
-   Menggunakan dictionary bahasa Indonesia dari dataset KBBI yang
    tersedia di GitHub.
-   Menggunakan fuzzy matching untuk mencari kandidat kata yang paling
    mirip.
-   Mempertahankan posisi kata melalui bounding box (`bbox`).
-   Memberikan highlight pada bagian typo secara langsung pada PDF.
-   Menghasilkan laporan hasil deteksi dalam format CSV.

Versi ini **belum menggunakan LLM, OCR, embedding, atau model NLP
berat**.

------------------------------------------------------------------------

## 2. Scope V0

### Input

``` text
PDF berbasis text
```

V0 diprioritaskan untuk PDF yang sudah memiliki text layer.

### Output

Dua output utama:

1.  PDF hasil pemeriksaan dengan typo diberi highlight.
2.  CSV berisi daftar typo dan informasi lokasinya.

Contoh:

``` text
input/
└── dokumen.pdf

output/
├── dokumen_checked.pdf
└── dokumen_typos.csv
```

------------------------------------------------------------------------

## 3. Alur Kerja Utama

``` text
                    ┌──────────────────┐
                    │    Input PDF     │
                    └────────┬─────────┘
                             │
                             ▼
                    ┌──────────────────┐
                    │  PyMuPDF / PDF   │
                    │ Text Extraction  │
                    └────────┬─────────┘
                             │
                             ▼
                    ┌──────────────────┐
                    │ Word-level Text  │
                    │     + BBox       │
                    └────────┬─────────┘
                             │
                             ▼
                    ┌──────────────────┐
                    │ Text Normalizing │
                    └────────┬─────────┘
                             │
                             ▼
                    ┌──────────────────┐
                    │ KBBI Dictionary  │
                    │  + Legal Terms   │
                    └────────┬─────────┘
                             │
                             ▼
                    ┌──────────────────┐
                    │ Exact Dictionary │
                    │      Check       │
                    └────────┬─────────┘
                             │
                   ┌─────────┴─────────┐
                   │                   │
                 VALID              NOT FOUND
                   │                   │
                   ▼                   ▼
                 Ignore        ┌────────────────┐
                               │ Fuzzy Matching │
                               │   RapidFuzz    │
                               └───────┬────────┘
                                       │
                                       ▼
                               ┌────────────────┐
                               │ Similarity /   │
                               │ Confidence     │
                               └───────┬────────┘
                                       │
                         ┌─────────────┼─────────────┐
                         │             │             │
                         ▼             ▼             ▼
                       HIGH         REVIEW        IGNORE
                         │             │             │
                         └─────────────┼─────────────┘
                                       │
                                       ▼
                               ┌────────────────┐
                               │ Store Typo +   │
                               │ BBox + Result  │
                               └───────┬────────┘
                                       │
                        ┌──────────────┴──────────────┐
                        ▼                             ▼
                ┌────────────────┐            ┌───────────────┐
                │ Annotated PDF  │            │  CSV Report   │
                │ BBox Highlight │            │ Typo Details  │
                └────────────────┘            └───────────────┘
```

------------------------------------------------------------------------

## 4. Tahap 1 --- Input PDF

Program menerima satu atau beberapa PDF.

Contoh:

``` text
input/
├── UU_01.pdf
├── PP_02.pdf
└── PERPRES_03.pdf
```

Untuk tahap awal, pengujian dapat dilakukan menggunakan 1--10 PDF
terlebih dahulu.

Tidak disarankan langsung memproses 150.000 halaman sebelum pipeline
tervalidasi.

------------------------------------------------------------------------

## 5. Tahap 2 --- PDF Text Extraction

Gunakan PyMuPDF untuk membaca PDF.

Contoh:

``` python
import fitz

doc = fitz.open("input.pdf")

for page in doc:
    words = page.get_text("words")
```

`get_text("words")` dipilih karena informasi yang dibutuhkan bukan hanya
teks, tetapi juga posisi setiap kata.

Secara umum setiap item memiliki struktur:

``` text
(x0, y0, x1, y1, word, block_no, line_no, word_no)
```

Contoh:

``` text
(
    99.1,
    357.9,
    150.2,
    371.8,
    "Indonsia",
    3,
    5,
    2
)
```

------------------------------------------------------------------------

## 6. Tahap 3 --- Word + BBox

Setiap kata disimpan bersama metadata lokasinya.

Contoh struktur internal:

``` json
{
    "page": 1,
    "text": "Indonsia",
    "bbox": [99.1, 357.9, 150.2, 371.8],
    "block": 3,
    "line": 5,
    "word": 2
}
```

BBox menggunakan format:

``` text
(x0, y0, x1, y1)
```

Dengan:

``` text
width  = x1 - x0
height = y1 - y0
```

Informasi bbox harus dipertahankan karena akan digunakan untuk highlight
typo pada PDF.

------------------------------------------------------------------------

## 7. Tahap 4 --- Text Normalization

Sebelum pengecekan dictionary, teks perlu dinormalisasi.

Contoh:

``` text
"Indonesia"
"INDONESIA"
"indonesia"
```

dapat dibandingkan menggunakan lowercase:

``` text
indonesia
```

Normalisasi minimal:

-   lowercase untuk proses pencocokan.
-   membersihkan karakter tertentu yang tidak diperlukan.
-   mempertahankan teks asli untuk output.
-   tidak mengubah dokumen asli.

Contoh:

``` text
Original:
Indonsia

Normalized:
indonsia
```

Output tetap menggunakan:

``` text
Indonsia
```

bukan:

``` text
indonsia
```

------------------------------------------------------------------------

## 8. Tahap 5 --- Dictionary

Dictionary utama V0 menggunakan dataset KBBI yang tersedia di GitHub.

Struktur yang disarankan:

``` text
dictionary/
├── kbbi.csv
└── legal_terms.txt
```

### KBBI Dictionary

Digunakan untuk kata bahasa Indonesia umum.

Contoh:

``` text
indonesia
pemerintah
peraturan
masyarakat
ketenagakerjaan
penyelenggaraan
...
```

### Legal Dictionary

Karena target dokumen adalah regulasi, tambahkan vocabulary khusus hukum
dan pemerintahan.

Contoh:

``` text
perpres
perppu
permendagri
permenkeu
permenaker
jdiih
bumn
dpr
dprd
bpk
...
```

Legal dictionary diperlukan untuk mengurangi false positive.

------------------------------------------------------------------------

## 9. Tahap 6 --- Exact Dictionary Check

Setiap kata diperiksa terlebih dahulu menggunakan exact dictionary
matching.

Contoh:

``` text
Pemerintah
    ↓
lowercase
    ↓
pemerintah
    ↓
ada di dictionary?
    ↓
YES
    ↓
VALID
```

Jika kata valid, tidak perlu dilakukan fuzzy matching.

Contoh:

``` text
Indonesia  → VALID
Pemerintah → VALID
Peraturan  → VALID
```

Ini mengurangi beban komputasi.

------------------------------------------------------------------------

## 10. Tahap 7 --- Candidate Typo Detection

Jika kata tidak ditemukan dalam dictionary:

``` text
Indonsia
    ↓
tidak ditemukan
    ↓
candidate typo
```

Kata tersebut kemudian diteruskan ke fuzzy matching.

------------------------------------------------------------------------

## 11. Tahap 8 --- Fuzzy Matching

Gunakan RapidFuzz untuk mencari kata dictionary yang paling mirip.

Contoh:

``` text
Input:
Indonsia

Dictionary candidates:
Indonesia
Industri
Indonesian
...

Best match:
Indonesia
```

Contoh lainnya:

``` text
Input:
Pemrintah

Best match:
Pemerintah
```

Metode similarity yang dapat digunakan pada V0:

``` python
from rapidfuzz import process, fuzz

result = process.extractOne(
    word,
    dictionary,
    scorer=fuzz.ratio
)
```

------------------------------------------------------------------------

## 12. Tahap 9 --- Confidence / Similarity Threshold

Hasil fuzzy matching harus memiliki threshold agar tidak semua kata
asing dianggap typo.

Contoh awal:

``` text
score >= 95
    → HIGH CONFIDENCE

85 <= score < 95
    → REVIEW

score < 85
    → IGNORE
```

Threshold tersebut hanya merupakan nilai awal.

Setelah dilakukan pengujian pada dataset nyata, threshold harus
disesuaikan berdasarkan precision dan recall.

Contoh:

``` text
Indonsia
    ↓
Indonesia
    ↓
score = 95.2
    ↓
HIGH
```

Sedangkan:

``` text
Permenkeu
    ↓
tidak ditemukan di KBBI
    ↓
ada di legal dictionary
    ↓
VALID
```

------------------------------------------------------------------------

## 13. Tahap 10 --- Penyimpanan Candidate Typo

Jika suatu kata dianggap typo, simpan informasi berikut:

``` text
file
page
original_word
suggestion
similarity
bbox
block
line
word
```

Contoh:

``` json
{
    "file": "UU_01.pdf",
    "page": 13,
    "original_word": "Indonsia",
    "suggestion": "Indonesia",
    "similarity": 95.2,
    "bbox": [120.3, 350.1, 165.2, 362.8]
}
```

------------------------------------------------------------------------

## 14. Tahap 11 --- Highlight BBox

BBox candidate typo digunakan untuk membuat highlight pada PDF.

Contoh:

``` python
rect = fitz.Rect(x0, y0, x1, y1)

annot = page.add_highlight_annot(rect)
annot.set_colors(stroke=(1, 0, 0))
annot.update()
```

Target visual:

``` text
Peraturan Pemerintah Republik [Indonsia]
                              ^^^^^^^^^
                              HIGHLIGHT
```

Teks asli tidak diubah.

Hanya ditambahkan annotation/highlight.

------------------------------------------------------------------------

## 15. Warna Highlight

Untuk V0 dapat digunakan satu warna terlebih dahulu:

``` text
RED = typo
```

Pada versi berikutnya warna dapat dibedakan berdasarkan confidence:

``` text
HIGH CONFIDENCE → merah
REVIEW           → kuning
```

Contoh:

``` text
Indonsia   → merah
Pemrintah  → merah
kata_asing → kuning
```

Namun V0 cukup menggunakan satu warna agar implementasi sederhana.

------------------------------------------------------------------------

## 16. Tahap 12 --- CSV Report

Selain annotated PDF, sistem menghasilkan CSV.

Contoh:

``` csv
file,page,original,suggestion,similarity,x0,y0,x1,y1,status
UU_01.pdf,13,Indonsia,Indonesia,95.2,120.3,350.1,165.2,362.8,HIGH
UU_01.pdf,27,Pemrintah,Pemerintah,94.1,200.4,120.1,255.3,133.2,REVIEW
```

CSV ini dapat dibuka menggunakan Excel.

------------------------------------------------------------------------

## 17. Struktur Folder Prototype

Struktur awal yang disarankan:

``` text
typo-detector/
│
├── input/
│   └── sample.pdf
│
├── output/
│   ├── sample_checked.pdf
│   └── sample_typos.csv
│
├── dictionary/
│   ├── kbbi.csv
│   └── legal_terms.txt
│
├── scripts/
│   └── typo_detector.py
│
└── README.md
```

------------------------------------------------------------------------

## 18. Komponen Software

V0 menggunakan komponen berikut:

  Komponen                  Fungsi
  ------------------------- -----------------------------------------
  Python                    Bahasa pemrograman
  PyMuPDF                   Membaca PDF dan mendapatkan text + bbox
  RapidFuzz                 Fuzzy matching
  KBBI Dataset              Dictionary bahasa Indonesia
  Custom Legal Dictionary   Vocabulary hukum/pemerintahan
  Pandas                    Membuat laporan CSV

Belum diperlukan:

``` text
LLM
Transformer
Embedding
Vector Database
GPU
OCR
```

------------------------------------------------------------------------

## 19. Contoh End-to-End

Input PDF:

``` text
Peraturan Pemerintah Republik Indonsia
tentang Penyelenggaraan Pemerintahan.
```

### Extraction

``` text
Peraturan     bbox=(...)
Pemerintah    bbox=(...)
Republik      bbox=(...)
Indonsia      bbox=(...)
tentang       bbox=(...)
Penyelenggaraan bbox=(...)
Pemerintahan  bbox=(...)
```

### Dictionary Check

``` text
Peraturan       → VALID
Pemerintah      → VALID
Republik        → VALID
Indonsia        → NOT FOUND
tentang         → VALID
Penyelenggaraan → VALID
Pemerintahan    → VALID
```

### Fuzzy Matching

``` text
Indonsia
    ↓
Indonesia
    ↓
similarity = 95.2
```

### Detection

``` text
TYPO:
Indonsia

SUGGESTION:
Indonesia

CONFIDENCE:
HIGH
```

### PDF Annotation

``` text
Peraturan Pemerintah Republik [Indonsia]
                              ^^^^^^^^^
```

### CSV

``` text
sample.pdf | 1 | Indonsia | Indonesia | 95.2 | bbox | HIGH
```

------------------------------------------------------------------------

## 20. Evaluasi V0

Sebelum diterapkan pada dataset besar, lakukan pengujian pada dataset
kecil.

Disarankan:

``` text
10–100 PDF
```

atau setidaknya:

``` text
1.000–5.000 halaman
```

Buat ground truth dengan memeriksa hasil secara manual.

Metrik yang perlu diukur:

### Precision

Berapa banyak hasil yang ditandai sebagai typo yang benar-benar typo.

``` text
Precision =
True Positive / (True Positive + False Positive)
```

### Recall

Berapa banyak typo yang berhasil ditemukan.

``` text
Recall =
True Positive / (True Positive + False Negative)
```

### F1 Score

Keseimbangan precision dan recall.

``` text
F1 =
2 × Precision × Recall /
(Precision + Recall)
```

Selain akurasi, ukur juga:

``` text
processing time per page
processing time per PDF
memory usage
jumlah candidate typo
jumlah false positive
```

------------------------------------------------------------------------

## 21. Target V0

V0 dianggap berhasil apabila:

1.  PDF text-based dapat diproses.
2.  Kata dapat diekstraksi pada level word.
3.  BBox setiap kata dapat diperoleh.
4.  Kata yang tidak terdapat dalam dictionary dapat diidentifikasi.
5.  Typo obvious seperti `Indonsia` dan `Pemrintah` dapat ditemukan.
6.  Kandidat koreksi dapat diberikan menggunakan fuzzy matching.
7.  BBox typo dapat diberi highlight pada PDF.
8.  Hasil deteksi dapat diekspor ke CSV.
9.  False positive dapat diukur.
10. Pipeline dapat diproses secara batch untuk beberapa PDF.

------------------------------------------------------------------------

## 22. Batasan V0

V0 belum menangani secara khusus:

-   PDF hasil scan/image.
-   OCR error.
-   Typo yang membutuhkan pemahaman konteks.
-   Kesalahan tata bahasa.
-   Kesalahan struktur kalimat.
-   Kesalahan istilah hukum.
-   Kata yang sengaja ditulis berbeda karena konteks hukum.
-   Typo yang tidak memiliki kandidat dictionary yang dekat.
-   Validasi berdasarkan konteks paragraf.

Contoh:

``` text
di ubah
```

atau:

``` text
yang di maksud
```

belum menjadi target utama V0 karena setiap kata secara individual dapat
dianggap valid.

------------------------------------------------------------------------

## 23. Pengembangan Setelah V0

Jika V0 sudah stabil, pengembangan dapat dilakukan bertahap:

``` text
V0
│
├── KBBI + RapidFuzz
├── BBox highlighting
└── CSV report
     │
     ▼
V1
│
├── Legal dictionary yang lebih lengkap
├── Frequency analysis
├── Context checking
└── Better confidence scoring
     │
     ▼
V2
│
├── OCR support
├── Sentence-level NLP
└── OCR artifact detection
     │
     ▼
V3
│
├── LLM validation
├── Human review interface
└── Automated feedback loop
     │
     ▼
Production
│
├── 7,000+ PDF
├── ~150,000 pages
├── Parallel processing
├── Database
└── Verification dashboard
```

------------------------------------------------------------------------

## 24. Prinsip Utama

Prinsip utama Typo Detector V0:

> **Detect cheaply, locate precisely, review visually.**

Sistem tidak bertujuan mengubah isi dokumen secara otomatis.

Sistem hanya:

``` text
1. menemukan kandidat typo
2. memberikan kemungkinan koreksi
3. menunjukkan lokasi tepat melalui BBox
4. membantu verifikator manusia mengambil keputusan
```

Dengan demikian, V0 berfungsi sebagai **assistive typo detection
system**, bukan automatic document correction system.
