# Typo Detector V2

Prototype deteksi typo "obvious" (mis. `Indonsia` → `Indonesia`) pada dokumen PDF
berbahasa Indonesia — baik yang sudah punya text layer maupun hasil scan/image (lewat
OCR fallback). Lihat [`typo_detector_v0.md`](typo_detector_v0.md) untuk spesifikasi
dasar V0, dan [Perubahan V2](#perubahan-v2) untuk apa yang berubah dari V1.

Tidak menggunakan LLM/embedding — hanya exact dictionary matching + fuzzy matching
(RapidFuzz) + stemming ringan (Sastrawi) untuk kata berimbuhan + OCR (Tesseract) sebagai
fallback ekstraksi teks untuk halaman tanpa text layer.

Selain typo, script juga mendeteksi **metadata peraturan**: judul, jenis, nomor, tahun,
dan tentang; tempat, tanggal, dan pejabat penetapan; tanggal dan pejabat pengundangan;
nomor/tahun LN; serta nomor TLN. Metadata juga diperiksa konsistensinya. Lihat
[Deteksi metadata peraturan](#deteksi-metadata-peraturan).

## Struktur folder

```
typo_detector/
├── input/                  # PDF yang akan diperiksa
├── output/                 # <stem>_checked.pdf + <stem>_typos.csv + <stem>_summary.csv + <stem>_metadata.csv
├── dictionary/
│   ├── kbbi.csv             # wordlist KBBI (kata dasar)
│   ├── legal_terms.txt      # istilah hukum/pemerintahan tambahan
│   ├── foreign_terms.txt    # istilah asing yang diterima
│   ├── historical_terms.txt # ejaan historis untuk review manual
│   ├── historical_replacements.txt # saran ejaan modern (old<TAB>modern)
│   ├── technical_terms.txt  # istilah teknis/domain yang diterima
│   ├── old_spelling_variants.txt # ejaan lama tidak baku ("fihak"): hanya dicatat di CSV
│   ├── kbbi_keep.txt        # kata sah yang langka di korpus, tidak ditandai aturan typo lemah
│   ├── corpus_sample.txt    # daftar PDF sampel untuk --build-corpus-lexicon (V1)
│   ├── corpus_lexicon.csv   # statistik token korpus (build_corpus_lexicon.py)
│   ├── corpus_bigrams.csv   # frekuensi "di X"/"ke X" di korpus (build_corpus_lexicon.py)
│   ├── corpus_terms.txt     # kosakata korpus yang dianggap valid (build_corpus_lexicon.py)
│   ├── english_words.txt    # wordlist Inggris SCOWL (build_english_words.py)
│   ├── wilayah.txt          # token nama wilayah administratif (build_wilayah.py)
│   ├── realword_ngrams.npz, realword_confusion.json  # model typo kata sah (eval/realword/build_ngrams.py --export)
│   ├── realword_exclude.txt # pasangan yang tidak diperiksa sebagai typo kata sah
│   └── LICENSE-SCOWL.txt, LICENSE-WILAYAH.txt
├── eval/                   # sampel evaluasi tetap, scanner korpus, pembanding run, gold set
├── build_corpus_lexicon.py, build_english_words.py, build_wilayah.py
├── tmp/                    # file sementara (scan, unduhan); tidak dikomit
├── img_sample_test/        # capture false detection (sumber regression test)
├── tests/                  # regression test (unittest)
├── api/check.py            # endpoint web (Vercel Python Function) + server uji lokal
├── public/                 # web gabungan: index.html (pilih alat), typo.html, tabel.html
├── vercel.json, .vercelignore
├── .venv/                  # virtual environment (lokal, tidak perlu dikomit)
├── requirements.txt
├── typoDetectorV0.0.py
├── contextCheck.py         # pemeriksa konteks lewat Gemini API (V3, opsional)
├── PERBANDINGAN_VERSI.md   # V2.7.2 vs V2.8 vs V3.0
└── typo_detector_v0.md     # spesifikasi dasar (V0)
```

`tessdata/` (data bahasa Tesseract) **tidak** ada di dalam folder ini — dipakai bersama
dari `scripts/tessdata/` (satu level di atas `typo_detector/`).

## Setup

```powershell
cd "d:\STEALIEN\project verificator\scripts\typo_detector"
D:\Python\python -m venv .venv
.\.venv\Scripts\python -m pip install --upgrade pip
.\.venv\Scripts\pip install -r requirements.txt
```

OCR butuh binary Tesseract terpasang di sistem (di luar pip): script ini mengasumsikan
`C:\Program Files\Tesseract-OCR\tesseract.exe` sudah ada (dicek lewat
`pytesseract.get_tesseract_version()`). Jika dipindah ke mesin lain tanpa Tesseract,
jalankan dengan `--no-ocr`.

## Menjalankan

```powershell
.\.venv\Scripts\python typoDetectorV0.0.py --verbose
```

Secara default, script membaca semua `*.pdf` di `input/` dan menulis hasil ke `output/`.

Path yang diperiksa bisa diatur lewat 3 cara (urutan prioritas dari tertinggi):

1. Flag CLI `--input <path>` — berlaku sekali untuk run itu saja, bisa file PDF tunggal
   atau folder.
2. Variabel `TARGET_PATH` di bagian atas `typoDetectorV0.0.py` — edit langsung di source
   kalau ingin path default berubah tanpa perlu mengetik flag tiap kali. Isi dengan path
   file PDF tunggal atau folder, mis. `TARGET_PATH = r"D:\path\ke\dokumen.pdf"`.
3. Kosongkan keduanya → fallback ke folder `input/` di sebelah script.

Opsi lain:

```
--input PATH                 file PDF tunggal / folder (default: TARGET_PATH, lalu input/)
--output DIR                 default: output/
--dictionary DIR             default: dictionary/
--kbbi FILE                  default: dictionary/kbbi.csv
--legal-terms FILE           default: dictionary/legal_terms.txt
--high-threshold N           default: 94
--review-threshold N         default: 88
--min-word-len N             default: 5
--ocr-lang STR                default: ind
--ocr-dpi N                   default: 300
--ocr-uncertain-threshold N  default: 75 (confidence OCR di bawah nilai ini -> OCR_UNCERTAIN)
--native-text-threshold N     default: 20   (panjang native text minimal sebelum fallback OCR)
--no-ocr                      matikan OCR fallback sama sekali
--ocr-workers N               default: 3    (proses Tesseract bersamaan; env TYPO_OCR_WORKERS)
--keep-ocr-layer              jangan OCR ulang halaman scan yang sudah punya text layer OCR (lebih cepat)
--frequency-threshold N       default: 2    (kata HIGH berulang identik >=N kali/dokumen -> REVIEW; 0 = matikan)
--show-ocr-noise              highlight juga OCR_ARTIFACT/OCR_UNCERTAIN di PDF (default: hanya di CSV)
--show-unverified             highlight juga kandidat UNVERIFIED (default: hanya di CSV)
--no-margin-notes             jangan tambahkan kolom keterangan di kanan halaman
--no-metadata                 jangan deteksi metadata peraturan (dan tidak menulis <stem>_metadata.csv)
--no-real-word                jangan deteksi typo yang berupa kata sah (REAL_WORD)
--real-word-threshold N       default: 3.48 (setelan ketat; 2.34 = sedang)
--build-corpus-lexicon        bangun dictionary/corpus_terms.txt dari PDF di --input lalu keluar
--corpus-min-docs N           default: 3    (minimal jumlah dokumen berbeda untuk masuk leksikon korpus)
--verbose
```

Menjalankan regression test (dari folder `typo_detector`):

```powershell
.\.venv\Scripts\python -m unittest discover -s tests -v
```

## Halaman web (upload PDF) dan deploy ke Vercel

```
typo_detector/
├── api/check.py     # endpoint POST /api/check (Vercel Python Function) + server uji lokal
├── public/index.html  # halaman awal: pilih alat (Typo Checker / Perapih Tabel)
├── public/typo.html   # Typo Checker: upload, preview PDF hasil pemeriksaan, sidebar temuan, unduh PDF/CSV
├── public/tabel.html  # Perapih Tabel PDF (lihat ../table_detector/README.md); berjalan penuh di browser
├── public/release-notes.md  # catatan rilis V0 s.d. terbaru, ditampilkan di halaman web
├── vercel.json      # konfigurasi function (maxDuration, file yang ikut di-bundle)
└── .vercelignore    # .venv, input/, output/, tmp/, eval/, dst tidak ikut di-upload
```

`api/check.py` menerima isi PDF mentah (`Content-Type: application/pdf`, nama file di header
`X-Filename`), menjalankan `process_pdf` di folder sementara, lalu mengembalikan JSON berisi
ringkasan, baris CSV, dan PDF bertanda (base64). Tidak ada file yang disimpan.

**Web gabungan.** Folder `public/` adalah satu web untuk dua alat:

- `/` (`index.html`) adalah halaman awal untuk memilih alat.
- **Typo Checker** ada di `typo.html`, memakai `/api/check`.
- **Perapih Tabel** ada di `tabel.html`. Alat ini statis: tidak memakai server, dan PDF tidak diunggah.
- Bilah **Alat Verifikator** di atas setiap halaman dipakai untuk berpindah alat.
- Sumber, uji, dan catatan rilis Perapih Tabel ada di `../table_detector/`.
- **Mode terang/gelap.** Tombol bulan/matahari di bilah atas mengganti mode untuk semua halaman.
  - Pilihan disimpan di browser (`localStorage` `alatVerifikator.theme`); tanpa pilihan, mode mengikuti pengaturan sistem.
  - Warna diatur lewat token CSS di `:root` (terang) dan `:root[data-theme="dark"]` (gelap).
  - Skrip kecil di `<head>` setiap halaman memasang `data-theme` sebelum halaman tampil.

Alur halaman Typo Checker (V2):

1. Unggah PDF lalu klik **Periksa**. Begitu file dipilih, browser memeriksa jenis dokumen
   dengan PDF.js (sampel maksimal 30 halaman). Ada dua jenis halaman hasil scan yang dicari:
   halaman gambar tanpa teks, dan halaman dengan teks OCR tak terlihat (pola JDIH, sama
   dengan `is_ocr_text_layer`). Kalau ≥20% halaman hasil scan, muncul **konfirmasi**. Isinya:
   hasil OCR jauh kurang akurat sehingga banyak temuan bisa salah, perkiraan waktu
   pemeriksaan, dan pemberitahuan bahwa server tanpa OCR (Vercel) akan melewati halaman
   gambar.
   Selama pemeriksaan, **progress bar** menampilkan tahapnya: upload (persentase byte), lalu
   per halaman dari server ("Membaca halaman 12 dari 40", "OCR halaman 3 dari 8", "Memeriksa
   kata", "Menyusun PDF hasil"). Progress itu dikirim sebagai NDJSON (header `X-Progress: 1`,
   lihat docstring `api/check.py`). Kalau platform menahan response sampai selesai, bar
   memakai perkiraan dari jumlah halaman teks (±0,08 dtk) dan scan (±3,5 dtk).
2. PDF hasil pemeriksaan langsung tampil sebagai **preview** (PDF.js 3.11.174 dari cdnjs),
   lengkap dengan highlight, kotak metadata, dan catatan margin. Halaman dirender saat
   di-scroll, jadi dokumen ratusan halaman tetap ringan. Toolbar berisi zoom (−, +, Lebar),
   ringkasan HIGH/REVIEW/isu metadata, **Unduh PDF**, menu **CSV**, dan **File lain**.
3. **Sidebar** di kiri (tombol *Temuan* untuk menyembunyikan/menampilkan; pilihan disimpan
   di browser) memuat dua tab:
   - **Temuan**: dikelompokkan per halaman, dengan pencarian, filter kategori, dan opsi
     "tampilkan juga yang tidak di-highlight";
   - **Metadata**: isu (tidak konsisten / tidak ditemukan) ditampilkan paling atas.

   Klik temuan untuk melompat ke halamannya; kotak di posisi kata akan berkedip. Arah
   sebaliknya juga bisa: klik kotak di preview akan memilih temuan di sidebar, dan hover
   menampilkan keterangannya.
4. Kalau PDF.js gagal dimuat (mis. tanpa internet), preview memakai viewer PDF bawaan
   browser, dan klik temuan membuka halamannya.
5. **Catatan rilis.** Tombol *Catatan rilis* ada di halaman unggah dan di toolbar. Tombol ini
   membuka riwayat pengembangan dari V0 sampai versi terbaru, yang bisa diurutkan dari terbaru
   atau terlama dan dilompati per versi. Tombol diberi titik merah kalau ada versi yang belum
   dibaca sejak kunjungan terakhir; status ini disimpan di browser. Versi terbaru juga
   ditampilkan di samping judul halaman.

**Menambah catatan rilis:** tulis bagian baru di **paling atas** `public/release-notes.md`
dengan format berikut. Halaman web membaca file itu apa adanya, tanpa build.

```markdown
## V2.5 | 10 November 2026 | Judul singkat

Satu paragraf ringkasan.

### Baru
- poin (sub-poin diindentasi 2 spasi; **tebal** dan `kode` didukung)
### Perbaikan
- poin
```

**File di atas batas server** (3 MB di Vercel, atau `TYPO_MAX_UPLOAD_MB`). Dari 6.046 PDF
UU/PP/Perpres di korpus, 269 (4,5%) melewati batas ini, dan hampir semuanya berupa scan
(satu gambar per halaman plus teks OCR tersembunyi). Browser menanganinya dengan pdf-lib
1.17.1 dari cdnjs:

1. **Popup informasi** muncul sebelum apa pun dikirim. Isinya:
   - file akan dikompres: gambar, logo, tanda tangan hasil scan, peta, dan aset visual lain
     dihapus dari salinan yang dikirim ke server (disertai perkiraan ukurannya);
   - teks di dalam gambar tidak diperiksa;
   - halaman scan diperiksa dari teks OCR bawaannya (tanpa OCR ulang);
   - preview dan unduhan tetap memakai dokumen asli.

   Ada pilihan **Batal** / **Lanjutkan**, dan peringatan dokumen hasil scan digabung ke
   dialog yang sama.
2. **Salinan ringan.** Setiap stream gambar diganti placeholder 1×1, sementara teks (termasuk
   OCR tak terlihat), struktur, dan ukuran halaman tidak berubah. Median ukurannya 0,6 MB, dan
   86% dari file itu menjadi ≤2,5 MB. Tanpa OCR, gambar memang tidak dipakai detektor, sehingga
   hasilnya **identik** dengan memeriksa file asli. Ini sudah diverifikasi pada PP 55/2022
   (12 MB), UU 21/1997 (10 MB), dan Perpres 25/2021 (8,3 MB): temuan, metadata, jumlah
   anotasi per halaman, dan ukuran halaman sama persis dengan CLI.
3. **Anotasi dipindahkan ke PDF asli.** Highlight, kotak metadata, catatan margin, dan
   pelebaran halaman dari PDF hasil server disalin kembali ke dokumen asli
   (`PDFObjectCopier`). Preview dan **Unduh PDF** menampilkan gambar asli lengkap dengan
   tandanya.
4. **Split untuk dokumen raksasa.** Kalau salinan ringan masih melebihi ±83% batas server
   (respons memuat PDF hasil dalam base64), atau lebih dari 300 halaman (batas durasi 60 dtk),
   dokumen dibagi per rentang halaman. Hasilnya digabung dengan aturan berikut:
   - nomor halaman diberi offset;
   - nilai metadata diambil dari bagian pertama yang menemukannya, dan `MISSING` hanya kalau
     field itu hilang di semua bagian;
   - semua `MISMATCH` dipertahankan.

   Dokumen hasil scan yang dibagi diperiksa **dua tahap**. Tahap 1 (`X-Mode: ocr-signatures`)
   mengumpulkan pola salah baca OCR dari semua bagian, lalu tahap 2 memeriksa tiap bagian
   dengan pola gabungan itu (`X-OCR-Confusions`). Hasil uji UU 6/2023 (81 MB, 1.127 halaman,
   salinan ringan 9,2 MB, 6 bagian):
   - selesai dalam 113 detik;
   - highlight `OCR_REVIEW` 48, dibanding 406 tanpa tahap 1 dan 53 kalau dokumen diperiksa
     utuh.

Posisi kotak memakai koordinat yang sama dengan CSV (`x0..y1`, titik asal kiri-atas, satuan
point). Pelebaran halaman untuk catatan margin hanya menggeser tepi kanan, sehingga
koordinat tidak perlu dikonversi.

### Uji lokal

```powershell
.\.venv\Scripts\python api\check.py          # buka http://localhost:8000 (OCR aktif jika Tesseract ada)
$env:TYPO_DISABLE_OCR="1"; .\.venv\Scripts\python api\check.py   # simulasi Vercel (tanpa OCR)
$env:TYPO_MAX_UPLOAD_MB="50"                 # batas upload lokal bisa dinaikkan
```

### Deploy dengan Vercel CLI (tanpa git)

1. Pasang Node.js LTS, lalu `npm i -g vercel`.
2. `cd "d:\STEALIEN\project verificator\scripts\typo_detector"` lalu `vercel login`.
3. `vercel` untuk deploy preview. Jawab: *Set up and deploy* → `Y`; *Link to existing project* → `N`;
   nama proyek bebas; *directory* → `./`; framework terdeteksi **Other**; *modify settings* → `N`.
4. Buka URL preview, unggah PDF kecil untuk uji coba.
5. `vercel --prod` untuk deploy ke URL produksi.

Alternatif lewat GitHub: push repo (pastikan `.venv/`, `input/`, `output/` tidak ikut), lalu
*Add New → Project* di dashboard Vercel. Set **Root Directory** ke folder `typo_detector` dan
**Framework Preset** ke `Other`, tanpa build command.

### Batasan di Vercel

- **Tanpa OCR.** Binary Tesseract tidak tersedia, jadi halaman scan tanpa text layer dilewati
  (halaman web menampilkan peringatan dan jumlahnya). PDF scan yang sudah punya lapisan OCR tak
  terlihat (`ocr_layer`) tetap diperiksa.
- **Maks 3 MB per request.** Vercel membatasi body request/response sekitar 4,5 MB, dan
  response memuat PDF hasil dalam base64. Rata-rata PDF di `Peraturan_0911/UU` sekitar
  0,74 MB. File yang lebih besar (sampai 100 MB, batas memori browser) dikirim sebagai salinan
  ringan, dan kalau perlu dibagi (lihat di atas). Batasan mode ini:
  - teks di dalam gambar tidak diperiksa;
  - pada dokumen yang dibagi, cek konsistensi metadata lintas bagian tidak berjalan (mis. TLN
    di halaman terakhir terpisah dari blok pengundangan di bagian lain);
  - istilah asing ditandai sekali per bagian, bukan sekali per dokumen;
  - dukungan kosakata dokumen (`UNVERIFIED`) dihitung per bagian.
- **Durasi.** `maxDuration` diset 60 detik di `vercel.json`. Uji lokal tanpa OCR: UU 10/1994
  (133 halaman) selesai dalam ±4 detik, ditambah cold start beberapa detik untuk memuat
  dictionary. Naikkan nilainya jika paket Vercel Anda mengizinkan.
- **Ukuran bundle.** Dependency sekitar 200 MB (pandas + numpy ±120 MB), mendekati batas bundle
  function Python. Data V2 di `dictionary/` menambah ±1,7 MB, dan cold start memuat dictionary
  ±1 detik. Jika build gagal karena ukuran, ganti pemakaian pandas dengan modul `csv`
  bawaan Python.
- **Akses.** Endpoint publik tanpa login. Untuk pemakaian internal, aktifkan *Deployment
  Protection* di Settings proyek Vercel.
- Batas-batas di atas mengikuti dokumentasi Vercel saat proyek ini dibuat; cek ulang sebelum
  deploy. Jika butuh OCR atau file besar, jalankan `api/check.py` di platform berbasis container
  (Cloud Run, Render, Railway) dengan paket `tesseract-ocr` + `tesseract-ocr-ind`.

## Dictionary

- `kbbi.csv` diambil dari wordlist publik
  [`damzaky/kumpulan-kata-bahasa-indonesia-KBBI`](https://github.com/damzaky/kumpulan-kata-bahasa-indonesia-KBBI)
  (`list_1.0.0.txt`, hasil reverse-engineering database aplikasi KBBI resmi), diunduh 2026-10-08.
  Dibersihkan: hanya entri satu-token alfabetik (termasuk kata ulang berhubung tanda
  minus, mis. `kupu-kupu`), lowercase, dedup → 74.536 kata.
- `legal_terms.txt` berisi istilah hukum/pemerintahan yang diterima tanpa tanda: seed list
  ~50 singkatan dan struktur peraturan, ditambah istilah hukum serapan yang sah tetapi tidak
  ada di wordlist KBBI (`minuta`, `ajudikasi`, `subrogasi`, `konsideran`, `pledoi`, …). Istilah
  Latin/Belanda/Inggris (`petita`, `specialis`, `waarmerking`, `addendum`, …) ada di
  `foreign_terms.txt` dan tampil sebagai `FOREIGN_TERM`. Kurasi ini berasal dari pengujian
  ~300 istilah per bidang (notariat, pertanahan, hukum acara, pidana, kepailitan, pajak,
  keuangan, pengadaan, ketatanegaraan, Latin) dan penambangan 150 PDF UU acak. Ejaan tidak
  baku dari kata KBBI (mis. `jurisprudensi`) sengaja tidak dimasukkan. Untuk menambah istilah,
  cukup tulis satu per baris (baris `#` = komentar).
- Karena KBBI hanya berisi kata dasar, kata berimbuhan (`di-`, `me-`, `ber-`, `ke-...-an`,
  dst) dicek lewat stemmer **Sastrawi** terhadap dictionary sebelum masuk fuzzy matching,
  supaya kata seperti `dipasang`/`diberikan` tidak salah terflag sebagai typo. Dipakai dua
  stemmer sekaligus (`KbbiStemmer`): Sastrawi default dan Sastrawi berkamus dictionary
  proyek — lihat bagian "Perbaikan dari sampel false detection".
- Lightweight context classification menambahkan dictionary berlabel untuk istilah asing,
  teknis, dan ejaan historis. Istilah asing/teknis yang terdaftar tidak ditandai sebagai
  typo, tetapi tetap diberi highlight informatif dengan kategori `FOREIGN_TERM` atau
  `TECHNICAL_TERM`. Ejaan historis ditandai `INFO` dengan kategori
  `HISTORICAL_SPELLING` dan saran modern jika tersedia. Selain daftar eksplisit,
  aturan ejaan Van Ophuijsen/Soewandi juga dikenali: `oe`→`u`, `tj`→`c`,
  `dj`→`j`, `j`→`y`, `nj`→`ny`, `sj`→`sy`, `ch`→`kh`, serta apostrof
  dihilangkan atau diganti `k`. Hasil yang cocok dengan dictionary modern diberi
  status `INFO`, bukan `REVIEW` atau `HIGH`.
- Token yang tidak dikenal juga diperiksa dengan heuristik morfologi/konteks lokal:
  imbuhan tetap divalidasi lewat stemming, istilah asing yang konsisten di sekitar token
  tidak dipaksa menjadi kandidat fuzzy, dan CSV menyimpan `category` serta `context`.
- **V2:** `english_words.txt` (wordlist Inggris SCOWL), `wilayah.txt` (gazetteer wilayah
  administratif), dan leksikon korpus (`corpus_*.csv`, `corpus_terms.txt`). Lihat
  [Perubahan V2](#perubahan-v2) untuk sumber, lisensi, dan cara membangun ulang.
- Untuk halaman image-based, kandidat yang berasal dari OCR tidak diklaim sebagai typo
  dokumen. Kandidat tersebut diberi kategori `OCR_ARTIFACT` atau `OCR_UNCERTAIN`,
  status `INFO`, dan confidence OCR disimpan di kolom `ocr_confidence`. Dengan demikian
  hasil seperti `REPUBLEIK` → `republik` dapat ditinjau sebagai kemungkinan salah baca
  OCR, bukan sebagai typo `HIGH`.

### Warna highlight berdasarkan kategori

- Merah: `TYPO` berstatus `HIGH`
- Kuning: `TYPO` berstatus `REVIEW`
- Oranye: `HISTORICAL_SPELLING` (status `INFO`)
- Biru: `FOREIGN_TERM`
- Hijau: `TECHNICAL_TERM`
- Merah muda: `SPACING` (spasi/tanda hubung hilang)
- Cyan: `ENCODING_ARTIFACT` (satu highlight per dokumen, keterangan di popup)
- Ungu: `OCR_REVIEW`
- (tidak di-highlight): `UNVERIFIED`, kecuali dengan `--show-unverified`
- (tidak di-highlight, V2): `PROPER_NAME` (nama tempat/orang), `FOREIGN_TERM` di dalam
  kalimat berbahasa Inggris, dan `HISTORICAL_SPELLING` di dokumen berejaan lama. Semuanya
  tetap tercatat di CSV.
- Biru keunguan (V2.7): `REAL_WORD`, kata sah yang kemungkinan salah ketik dari kata lain
  (`kepala` untuk *kepada*), status `REVIEW`
- Ungu muda: `OCR_ARTIFACT` (hanya dengan `--show-ocr-noise`)
- Abu-abu: `OCR_UNCERTAIN` (hanya dengan `--show-ocr-noise`)

Metadata peraturan ditandai dengan **kotak garis** ditambah highlight yang sangat pucat
(lihat [Deteksi metadata peraturan](#deteksi-metadata-peraturan)). Keterangan popup
dipasang di highlight, bukan di kotak, karena viewer PDF (Edge, Acrobat) hanya
menganggap garis tepi kotak tanpa isian sebagai area hover/klik. Warnanya:

- Hijau zaitun: `META_IDENTITAS` (judul, jenis, nomor, tahun, tentang)
- Cokelat: `META_PENETAPAN` (tempat, tanggal, pejabat penetapan)
- Biru navy: `META_PENGUNDANGAN` (tempat, tanggal, pejabat pengundangan, LN, TLN)
- Merah: `METADATA_MISMATCH` (metadata tidak konsisten)
- Abu-abu gelap: `METADATA_MISSING` (hanya label margin; field wajib tidak ditemukan)

Warna dikonfigurasi melalui `CATEGORY_COLORS` di script. Kategori tambahan dapat
ditambahkan ke dictionary kategori dan mapping warna tersebut tanpa mengubah fungsi
highlight.

## Sample di `input/`

`input/test_scanned_typo.pdf` adalah PDF sintetis (gambar hasil render teks, tanpa text
layer sama sekali) berisi typo sengaja `Indonsia`, dibuat khusus untuk membuktikan jalur
OCR bekerja end-to-end. File lain di `input/` (`1608. PP 18-1993.pdf`, `uu1-1945.pdf`)
adalah dokumen regulasi nyata — `1608. PP 18-1993.pdf` kebetulan juga mengandung typo
asli (`INDONSIA`) yang terdeteksi HIGH, jadi berguna sebagai validasi tambahan.

## OCR (fallback untuk halaman hasil scan) — baru di V1

Keputusan native vs OCR dilakukan **per halaman**, bukan per dokumen: jika
`len(page.get_text().strip()) < NATIVE_TEXT_THRESHOLD` (default 20 karakter), halaman
dianggap tidak punya text layer yang memadai dan di-render jadi gambar (`page.get_pixmap`,
default 300 DPI) lalu di-OCR lewat `pytesseract.image_to_data` (bahasa default `ind`).
Bbox hasil OCR (dalam pixel) dikonversi balik ke satuan point PDF dengan membagi faktor
zoom render, supaya sebanding dan bisa langsung dipakai untuk highlight seperti bbox
native. Setiap kandidat typo di CSV punya kolom `source` (`native` atau `ocr`) supaya
saat review manual bisa dibedakan mana yang berasal dari OCR (lebih rawan noise karena
tergantung kualitas gambar) dan mana dari text layer asli.

Konfigurasi Tesseract (`TESSERACT_CMD`, `TESSDATA_PREFIX`) di-set lewat environment
variable, bukan lewat `config="--tessdata-dir ..."` di pytesseract — karena pytesseract
memecah config string pakai `shlex` mode POSIX di Windows, yang rusak oleh spasi pada
path project ini (`"project verificator"`). Pola ini diadaptasi langsung dari
`scripts/ocrPeraturan.py` yang sudah lebih dulu menyelesaikan masalah yang sama.

Jika satu halaman gagal menghasilkan teks baik lewat native maupun OCR, halaman itu saja
yang dilewati (dicatat di log `--verbose`) — **bukan** seluruh file seperti di V0.

Keterbatasan OCR: hasil sangat bergantung kualitas gambar/scan; tidak ada info font asli
(semua dianggap OCR, tidak memengaruhi deteksi typo tapi relevan jika nanti dipakai untuk
keperluan lain). Confidence OCR dan pola salah baca dipakai untuk memisahkan
`OCR_ARTIFACT`/`OCR_UNCERTAIN` (tidak di-highlight secara default) dari `OCR_REVIEW` —
lihat "Perbaikan dari sampel false detection".

## Pewarnaan highlight — baru di V1

Sesuai `typo_detector_v0.md` section 15:

- **Merah** `(1,0,0)` — status `HIGH`, confidence tinggi, kemungkinan besar typo nyata.
- **Kuning** `(1,1,0)` — status `REVIEW`, confidence lebih rendah (sering berupa istilah
  teknis, nama orang, atau singkatan yang kebetulan mirip kata dictionary) — tetap perlu
  dicek manual, tapi tidak langsung dianggap typo seperti warna merah.

## Kalibrasi threshold (V1)

Threshold V0 (`HIGH=95`, `REVIEW=85`, `MIN_WORD_LENGTH=3`) diubah ke `HIGH=94`,
`REVIEW=88`, `MIN_WORD_LENGTH=5` berdasarkan analisis data nyata, bukan tebakan:

- `rapidfuzz.fuzz.ratio` berbasis **indel distance** (1 substitusi dihitung sebagai 2
  operasi: hapus + sisip), bukan edit-distance sederhana. Akibatnya typo asli pada kata
  ≥8 huruf (mis. `Indonsia`/`INDONSIA` → `indonesia`) selalu mendarat di sekitar **94.1%**
  — sedikit di bawah threshold HIGH lama (95). Ini dikonfirmasi dari dua kasus nyata:
  PDF uji buatan sendiri dan `1608. PP 18-1993.pdf` yang ternyata memang mengandung typo
  asli `INDONSIA` dengan skor persis sama.
- Kata pendek/nama/akronim yang kebetulan mirip kata dictionary (mis. `Control`→`kontrol`,
  `MULYANA`→`maulana`, `SLO`→`slot`) secara konsisten mentok di **85.7–88.9%** pada
  pengujian — jauh di bawah 94%, membentuk jarak (gap) yang jelas dari typo asli.
- Berdasarkan gap ini: `HIGH_THRESHOLD` diturunkan ke 94 (menangkap typo asli sebagai HIGH
  tanpa mengikutsertakan noise di atas), `REVIEW_THRESHOLD` dinaikkan ke 88 dan
  `MIN_WORD_LENGTH` ke 5 (membuang mayoritas noise kata pendek/akronim). Pada dokumen
  modern yang diuji, perubahan ini memangkas kandidat dari 26 menjadi ~4 tanpa kehilangan
  typo asli manapun.
- Catatan: kalibrasi ini berdasarkan sampel kecil (beberapa dokumen), bukan dataset
  ground-truth berlabel skala besar seperti yang disarankan section 20 spec — nilai-nilai
  ini tetap bisa di-override lewat `--high-threshold`/`--review-threshold`/`--min-word-len`
  dan sebaiknya ditinjau ulang lagi setelah pengujian pada volume dokumen yang lebih besar.

## Downgrade berbasis frekuensi (V1 lanjutan)

Kata (dinormalisasi) yang berstatus HIGH dan muncul **identik ≥2 kali** dalam satu
dokumen otomatis diturunkan ke REVIEW (`FREQUENCY_THRESHOLD`, default 2, atur lewat
`--frequency-threshold`, isi 0 untuk matikan). Rasional, dikonfirmasi dari batch nyata
14 PDF PERMENDAG: typo asli jarang terulang persis sama berkali-kali, sedangkan
pengulangan identik jauh lebih sering menandakan istilah yang disengaja — contoh nyata
`Inventory`→`inventor`, `Regulatory`→`regulator`, `Management`→`managemen` (masing-masing
muncul 2x dengan skor 94%+, istilah bisnis bahasa Inggris yang dipakai konsisten, bukan
typo). Hanya menurunkan status (bukan menghapus) — tetap terlihat di CSV/PDF sebagai
REVIEW (kuning), jadi typo asli yang kebetulan ter-copy-paste berulang pun tetap
kelihatan, hanya confidence visualnya diturunkan. Perhitungan **per-dokumen saja**, tidak
lintas file dalam satu batch run.

## Penggabungan kata terpotong line-wrap (V1 lanjutan)

Pada kolom tabel sempit, satu kata kadang terpotong word-wrap tanpa tanda hubung/spasi
(mis. sel `(BUMN/BUMD/PERUSAHAAN SWASTA)` terpecah jadi `(BUMN/BUMD/PE` di satu baris dan
`RUSAHAAN` di baris berikutnya) — `page.get_text("words")` mengembalikan keduanya sebagai
token terpisah, sehingga fragmen keduanya ikut dievaluasi sendiri-sendiri sebagai kata
tak dikenal dan salah terflag sebagai typo (ditemukan nyata: 70 kejadian `RUSAHAAN`→
`perusahaan` di 2 dokumen PERMENDAG).

Fungsi `rejoin_split_words` mendeteksi pasangan kata bersebelahan dalam **block PDF yang
sama** dengan baris persis `+1`, lalu menggabungkannya **hanya jika**:
1. Fragmen pertama (atau runtun huruf di ujungnya, untuk kasus klaster bertanda `/`
   seperti `(BUMN/BUMD/PE`) **belum valid sendiri** di dictionary — syarat ini penting
   untuk membedakan "kata yang benar-benar terpotong" dari dua kata sah yang kebetulan
   bersebelahan di batas wrap paragraf biasa (mis. `di`+`bidang`, `sumber`+`daya` —
   keduanya sudah valid sendiri, TIDAK digabung).
2. Hasil gabungan, setelah dinormalisasi, valid di dictionary (exact match atau lolos
   stemmer) — gate ini sengaja ketat/deterministik (bukan fuzzy), karena merge adalah
   perubahan teks senyap sebelum sempat direview manusia.

Berjalan untuk jalur native maupun OCR. Log `--verbose` mencatat setiap merge yang
berhasil (`[MERGE] file hal.N: 'frag1'+'frag2' -> 'gabungan'`) untuk audit.

**Batasan yang diketahui**: hanya menangani pasangan 2 fragmen dalam **block PDF yang
sama** — pada pengujian nyata (14 dokumen PERMENDAG, ~70 kejadian pola serupa), satu
kejadian residual tidak tertangkap karena fragmen keduanya kebetulan jatuh di **block
berbeda** (batas baris tabel memicu block baru di PyMuPDF), di luar cakupan heuristik
ini. Rantai 3+ baris juga belum ditangani. Kedua kasus ini jarang terjadi dan belum
diperbaiki di V1 — kandidat palsu yang lolos tetap terlihat sebagai REVIEW (kuning) untuk
direview manual, bukan hilang diam-diam.

## Perbaikan dari sampel false detection

Setiap perbaikan di bawah punya regression test di `tests/test_typo_detector.py`, diambil
dari capture di `img_sample_test/`.

| Kasus | Penyebab | Perbaikan |
|---|---|---|
| `dipertanggungjawabkan`, `ditandatangani` (kuning) | Sastrawi default memakai kamus root bawaannya, bukan kbbi.csv | `KbbiStemmer`: Sastrawi default + Sastrawi berkamus dictionary proyek; valid jika salah satu stem ada di dictionary |
| `setinggi-tingginya` (kuning) | kata ulang berimbuhan tidak dikenali | kata bertanda hubung valid jika tiap bagian (≥3 huruf) valid setelah distem |
| `masing-` + `masing` (biru) | merge gagal karena token diakhiri `-`; potongan `masing` kena heuristik akhiran `-ing` | `rejoin_split_words` menangani tanda hubung di ujung token (ganti baris maupun baris yang sama); heuristik istilah asing tidak berlaku untuk potongan bertanda hubung |
| `masing--masing`, `Undang–Undang` | varian tanda hubung | en/em dash, minus, soft hyphen, dan `--` diseragamkan jadi `-` |
| `Indoneisa` (kuning, padahal typo asli) | `fuzz.ratio` menghitung transposisi sebagai 2 operasi | transposisi huruf bersebelahan yang menghasilkan tepat satu entri dictionary → `HIGH` (kata ≥7 huruf) |
| `UndangÄundang` (16 baris kuning) | text layer memetakan glyph tanda hubung ke `Ä` | `learn_encoding_fixes`: karakter non-ASCII di tengah kata yang jika diganti `-` membuat mayoritas token valid → diperbaiki di seluruh dokumen. Ditambah `_direct_encoding_repair` per kata untuk dokumen yang kemunculannya sedikit. **Setiap** kata yang terdampak ditandai `ENCODING_ARTIFACT` (uu4-1955: 66 kata, termasuk `tuntutanÄtuntutan`, `buktiÄbukti`, `BadanÄbadan`) |
| `LATARBELAKANG`, `FPemindahan`, `stretegis` (ungu/abu) | salah baca OCR | lihat "OCR" di bawah |
| `perobahan` → `perobatan` | saran fuzzy salah untuk ejaan lama | entri `robah`/`perobahan`/`merobah`/`dirobah` di `historical_replacements.txt` |

Tambahan lain:

- **Istilah asing yang mirip kata Indonesia.** Kandidat fuzzy, baik HIGH maupun REVIEW, dilaporkan
  sebagai `FOREIGN_TERM` jika katanya ditulis miring, atau berada di frasa asing. Frasa asing
  dikenali dari tetangga yang berupa kata fungsi Inggris, istilah di daftar asing/teknis, atau
  kata non-KBBI yang miring atau bermorfologi Inggris. Contoh: `[Indonesian Crude Price` →
  `Indonesian` dan `Crude` biru, bukan merah `indonesia`/`cude`.
- **Pemenggalan kata di akhir baris.** `sebagai-` + `mana` (atau `sebagai- mana` dalam satu baris)
  tetap ditandai **TYPO REVIEW** dengan saran `sebagaimana`, karena saat PDF dikonversi ke teks
  hasilnya menjadi `sebagai-mana`. Kata ulang (`masing-` + `masing`) dan kata majemuk bertanda
  hubung tidak ditandai, karena tanda hubungnya memang bagian dari kata. Highlight dibuat per
  potongan baris.
- **Penyaringan TYPO REVIEW.** Aturan ini dikalibrasi pada 184 kandidat REVIEW dari 35 PDF UU
  (`input/` + `dictionary/corpus_sample.txt`). Sebelumnya kandidat itu didominasi istilah
  asing (`small`, `interest`, `Crude`), nama diri (`Kartanegara`, `Mantikei`, `HABIBIE`), dan
  akronim (`PIPPA`). Kandidat REVIEW kini:
  1. menjadi `FOREIGN_TERM` jika kata ditulis **miring** (PUEBI: istilah asing dicetak miring;
     tidak ada typo asli yang italic di data evaluasi);
  2. menjadi `FOREIGN_TERM` jika berada dalam **konteks bahasa asing** (lihat poin sebelumnya).
     Kata Indonesia yang sah seperti `tanggal` tidak dihitung sebagai penanda;
  3. diabaikan jika berupa **akronim** (huruf kapital semua, ≤6 huruf);
  4. harus **didukung kosakata dokumen**: saran fuzzy, atau kata dictionary yang mirip ≥88,
     harus muncul di dokumen yang sama. Kata dokumen itu sekaligus dipakai sebagai saran
     (`renana` → `rencana`, bukan `renjana`). Jika tidak didukung, kandidat menjadi
     `UNVERIFIED` (status INFO): tetap di CSV, tetapi tidak di-highlight (`--show-unverified`).
     Typo asli hampir selalu salah ketik dari kata yang dipakai penulis di tempat lain dalam
     dokumen (`dengann`, `angaran`, `Repubik`); nama diri dan istilah asing tidak.

  Hasil pada 35 PDF: TYPO REVIEW turun dari 184 menjadi 26, dan seluruh 26 sisanya
  kesalahan penulisan sungguhan. Konsekuensinya, sekitar 5 kemunculan typo asli yang kata
  benarnya tidak dipakai di tempat lain dalam dokumen (`deagan`, `regestrasi`, `Paril`) ikut
  menjadi UNVERIFIED. Aturan ini tidak memengaruhi status HIGH.
- **Huruf beraksen.** Kata yang valid setelah diakritiknya dibuang (`bagìan`, `Pajaknýa`)
  ditandai REVIEW dengan saran tanpa aksen.
- **Kata gabungan.** Unsur terikat yang ditulis serangkai (`antarjenis`, `pascapanen`) dan
  gabungan kata berkonfiks (`dilipatgandakan`) dianggap valid. Token yang sebenarnya kata
  ulang tanpa tanda hubung (`Undangundang` → `undang-undang`) atau dua kata tanpa spasi
  (`dikeluarkanatau`) diberi kategori `SPACING`. Pemecahan spasi hanya dilakukan kalau kedua
  bagian juga muncul sebagai kata di dokumen yang sama; KBBI memuat banyak kata langka,
  sehingga tanpa syarat ini `amortasi` akan dipecah jadi `amor tasi`.
- **OCR.** Kandidat dari halaman OCR dipetakan setelah satu dokumen selesai diproses:
  `OCR_ARTIFACT` jika selisihnya dijelaskan pola salah baca OCR (daftar statis + pola yang
  berulang di ≥3 token unik dokumen itu, mis. huruf `f` ekstra pada `FPemindahan`/`PFembangunan`)
  atau kata tergabung; `OCR_UNCERTAIN` jika confidence rendah; selebihnya `OCR_REVIEW`.
  Secara default hanya `OCR_REVIEW` yang di-highlight (`--show-ocr-noise` untuk semuanya);
  semua kategori tetap ada di CSV.
- **Era dokumen.** Tahun diambil dari nama file atau pola `TAHUN 19xx` di halaman pertama.
  Untuk dokumen pra-EYD (<1972), aturan `j` → `y` berlaku umum, tetapi hanya menerima
  entri dictionary utuh (supaya typo `mejadi` tidak dianggap ejaan lama `meyadi`).
- **Saran alternatif.** Kolom `alternatives` di CSV berisi kandidat saran lain (≥ review
  threshold), dan kolom `detail` berisi alasan klasifikasi. Kolom `highlighted` (V2)
  menunjukkan apakah kandidat ditandai di PDF atau hanya dicatat di CSV.
- **Ringkasan per pola.** `<stem>_summary.csv` menggabungkan token identik (kategori, status,
  dan saran yang sama) menjadi satu baris berisi jumlah dan daftar halaman.
- **Catatan margin.** Halaman yang punya highlight diperlebar 190 pt ke kanan. Setiap highlight
  mendapat label singkat (kategori/status, kata asli → saran) di kolom itu. Garis callout
  dimulai dari **ujung baris** tempat mark berada (bukan dari kata yang ditandai), berjalan
  horizontal sampai tepi halaman asli, lalu berbelok ke label, sehingga tidak menutupi kata di
  paragraf. Mark dalam satu baris berbagi garis yang sama; pasangan mark–label dikenali dari
  warna. Keterangan lengkap (similarity, alternatif, confidence OCR, alasan) ada di popup
  highlight. Semuanya berupa anotasi; isi halaman asli tidak diubah. Halaman berotasi dilewati.
  Matikan dengan `--no-margin-notes`.
- **Warna highlight pastel.** Highlight memakai versi pastel dari warna kategori (lihat
  `_highlight_color`), karena viewer menimpakan warna highlight ke teks dan menebalkannya saat
  hover; warna pekat seperti biru `FOREIGN_TERM` membuat teks hitam sulit dibaca.
- **Text layer OCR tak terlihat (`ocr_layer`).** Banyak PDF UU terbaru di JDIH (semua sampel
  2023–2025) adalah hasil scan dengan lapisan teks OCR tak terlihat (render mode 3). Teksnya
  terbaca seperti native, tetapi isinya hasil OCR (`tndonesia`, `fresiden`). Halaman yang ≥50%
  karakternya tak terlihat diberi `source=ocr_layer` dan diperlakukan seperti halaman OCR
  (kategori OCR_*), bukan typo dokumen.
- **Leksikon korpus.** `--build-corpus-lexicon --input <folder atau daftar .txt>` memindai
  halaman ber-text layer ketikan (halaman OCR dan `ocr_layer` dilewati) dan menulis
  `dictionary/corpus_terms.txt`. Isinya token yang muncul di ≥ `--corpus-min-docs` dokumen
  berbeda dan tanpa leksikon akan menjadi kandidat REVIEW (TYPO/SPACING). Kandidat HIGH, ejaan
  lama, istilah asing/teknis, dan token non-ASCII tidak dimasukkan. Term korpus dianggap valid
  tetapi tidak pernah dipakai sebagai saran.

  Di V1, sampel `dictionary/corpus_sample.txt` (30 PDF acak, seed 20261027, dari
  `Peraturan_0911/UU` yang ber-text layer ketikan; PDF di `input/` tidak diikutkan) menghasilkan
  **0 term**: seluruh 1.141 token yang muncul di ≥3 dokumen sudah dikenali valid oleh pipeline.
  Di V2, `corpus_terms.txt` dibangun dari seluruh korpus oleh `build_corpus_lexicon.py` (lihat
  [Perubahan V2](#perubahan-v2)); `--build-corpus-lexicon` tetap ada untuk sampel kecil.
  Kandidat REVIEW yang tersisa bersifat unik per dokumen, dan banyak di antaranya typo asli
  (`angaran`, `dimakud`, `deagan`). Pada sampel pertama, sebelum `ocr_layer` dideteksi, tiga
  term yang lolos (`tndonesia`, `fresiden`, `ihdonesia`) semuanya salah baca OCR. Karena itu
  ambang df jangan diturunkan tanpa memeriksa hasilnya; contohnya, typo `pengetahuam` muncul di
  2 dokumen.
- CSV ditulis dengan `utf-8-sig` supaya karakter non-ASCII tampil benar di Excel.

## Deteksi metadata peraturan

Metadata dibaca dari kata yang encoding-nya sudah diperbaiki (`UNDANGÄUNDANG` →
`UNDANG-UNDANG`), sebelum penggabungan kata terpotong. Kata-kata itu disusun menjadi
*baris visual*: kata yang bertumpuk vertikal ≥50% dianggap satu baris, dan baris dipecah
pada celah horizontal ≥ `METADATA_COLUMN_GAP`. Cara ini dipakai karena PyMuPDF memecah
baris teks rata kiri-kanan menjadi banyak "line". Pendekatan ini berlaku sama untuk
halaman native maupun OCR.

Teks metadata juga muncul di tempat yang bukan sumbernya, misalnya sitasi
`(Lembaran Negara Republik Indonesia Tahun 2004 Nomor 53, ...` di "Mengingat",
`(LEMBARAN-NEGARA NO. 59 TAHUN 1952)` di dalam judul uu4-1955, atau kata "ditetapkan" di
batang tubuh. Karena itu setiap field hanya dicari di **zonanya**:

| Field | Zona |
|---|---|
| Judul, jenis, nomor, tahun, tentang | Halaman pertama, mulai dari baris jenis (`UNDANG-UNDANG ...`, `PERATURAN PEMERINTAH ...`, lihat `JENIS_PERATURAN`) yang diikuti `NOMOR ...`, sampai `DENGAN RAHMAT` / `PRESIDEN REPUBLIK INDONESIA,` / `Menimbang`. Format salinan BPHN lama `UNDANG-UNDANG (UU) 1946 No. 18` juga dikenali. |
| Tempat, tanggal, pejabat penetapan | Baris yang **diawali** `Disahkan di` / `Ditetapkan di`, lalu `pada tanggal ...` (dalam 2 baris), jabatan (sampai baris berakhiran `,`/`.`), `ttd.` (opsional), dan nama. Hanya penandatangan pertama yang diambil. |
| Tempat, tanggal, pejabat pengundangan | Sama, dengan anchor `Diundangkan [di ...]` / `Diumumkan`. Blok boleh terpotong ke halaman berikutnya (uu18-1946). |
| Nomor & tahun LN | Baris kapital `LEMBARAN NEGARA [REPUBLIK INDONESIA] TAHUN y NOMOR n` (atau `NOMOR n TAHUN y`) **setelah** blok tanda tangan, atau header halaman 1 format LN (`No.41, 2022`). Tahun pengundangan diambil dari tahun LN; kalau LN tidak ada, dari tanggal pengundangan. |
| Nomor TLN | `TAMBAHAN LEMBARAN NEGARA ... NOMOR n` setelah blok tanda tangan, atau `(Penjelasan dalam Tambahan Lembaran Negara ... Nomor n)` di header halaman 1. |

Tanggal dinormalisasi ke ISO. Ejaan bulan lama dan Belanda juga dikenali (`Pebruari`,
`Nopember`, `Djuli`, `Maart`, ...). Kode jenis (`UU`, `PP`, `PERPRES`, ...) diambil dari
`JENIS_PERATURAN`.

Varian yang ditangani (hasil pemindaian sampel 430 dokumen `Peraturan_0911`):

- **Judul**
  - Judul satu baris: `UNDANG-UNDANG 1946 NOMOR 15` (djpp), `UNDANG-UNDANG (UU) 1946 No. 18`
    (BPHN), dan `... NOMOR 15 TAHUN 1946 TENTANG ...`.
  - Spasi/tanda hubung rusak: `UNDANG -UNDANG`, `UNDANG.UNDANG`, `PERATURANPRESIDENREPUBLIKINDONESIA`,
    `NOMOR 202TAHUN2024`, dan tanda baca nyasar setelah tahun (`TAHUN 2025…`).
  - Nomor berkode `NOMOR PM 16 TAHUN 2024`.
  - Jenis salah baca OCR (`PERATURAN PEMERNTAH`): nomor/tahun tetap diambil dari baris
    `NOMOR`, jenis diberi keterangan "tidak dikenali".
- **Blok tanda tangan**
  - `Disahkan Di Jakarta,`, dan anchor + tanggal dalam satu baris (`Diundangkan pada tanggal ...`).
  - Jabatan tanpa koma/`ttd.` (dibatasi ruang tanda tangan), jabatan dalam kurung
    `(PEMANGKU DJABATAN SEMENTARA)`, dan jabatan beberapa baris sebelum `Ttd.`.
  - Placeholder tanda tangan elektronik (`Д`, `Ѽ`) pada Permen 2024-2025. Tanggal yang
    kosong dilaporkan `MISSING` (REVIEW) dengan keterangan `'pada tanggal' tanpa tanggal`.
  - Watermark diagonal (`ditjen Peraturan Perundang-undangan`) diabaikan.
  - Penetapan tidak diambil setelah blok pengundangan dokumen utama: Perpu di Lampiran
    UU 7/2023 punya blok `Ditetapkan` sendiri.
- **Bukan masalah** (MISSING berstatus `INFO` beserta alasannya)
  - Dokumen Penjelasan saja (`...pjl.pdf`; TLN dan rujukan LN diambil dari header).
  - Dokumen Lampiran saja.
  - UU yang `dinyatakan sah berdasarkan ketentuan Pasal 20 ayat (5)`.
  - Perpres lama yang `mulai berlaku pada tanggal ditetapkan` (tidak diundangkan).
- **Berita Negara** (Permen) diperlakukan sama dengan Lembaran Negara.
- **Halaman OCR**
  - Huruf yang mirip angka pada tanggal dan nomor dibaca sebagai angka (`2O23`, `2Ol9`, `lO`).
  - Ketidakkonsistenan yang tersisa di halaman OCR berstatus `REVIEW`, bukan `HIGH`.

**Cek konsistensi** menghasilkan `METADATA_MISMATCH` (status `HIGH`), yang ditandai
kotak merah tepat di nilai yang bermasalah:

- jenis/nomor/tahun di judul Penjelasan (`PENJELASAN ATAS ...`) atau header Lampiran
  berbeda dengan judul peraturan. Contoh nyata: uu4-1955 hal. 6 menulis
  `NOMOR 4 TAHUN 1995`. Pengecualian: peraturan yang disebut di "tentang" (mis. Perpu
  yang ditetapkan menjadi UU) dan contoh format yang diawali `Contoh:` (Lampiran UU 12/2011);
- tahun penetapan berbeda dengan tahun di judul;
- tanggal pengundangan lebih awal dari tanggal penetapan;
- tahun LN berbeda dengan tahun tanggal pengundangan;
- header berjalan (`2022, No.41`) atau header halaman 1 berbeda dengan nomor/tahun LN;
- tanggal atau nama bulan tidak valid.

Field wajib yang tidak ditemukan dilaporkan sebagai `METADATA_MISSING` berstatus `REVIEW`,
dengan label margin di halaman judul. Field opsional (tempat pengundangan, tahun
pengundangan, LN, TLN) yang tidak ditemukan berstatus `INFO` dan hanya tercatat di CSV,
karena salinan lama memang sering tidak memuatnya (uu18-1946 tanpa LN/TLN; pengundangan
uu4-1955 tidak menyebut tempat).

Output `<stem>_metadata.csv` berisi satu baris per field, termasuk yang `MISSING`, lalu
temuan `MISMATCH`. Kolomnya: `field, label, group, value, normalized, page, x0, y0, x1,
y1, status, category, detail`. Kolom `normalized` berisi bentuk baku (tanggal ISO, kode
jenis), atau nilai pembanding untuk `MISMATCH`. Endpoint web mengembalikan isi CSV ini
di field `metadata`, dan halaman web menampilkannya sebagai tabel.

Batasan:

- Pada sampel 430 dokumen `Peraturan_0911` (3 UU per tahun 1945-2026, 60 PP, 60
  Perpres, 70 Permen), metadata wajib lengkap pada 225/240 UU, 57/60 PP, dan 53/60
  Perpres. Sisanya kebanyakan memang tidak memuat blok tanda tangan/pengundangan dalam
  teksnya, atau teks OCR-nya terlalu rusak.
- Pada Permen 2024-2025, tanggal pengundangan hampir selalu berupa placeholder tanda
  tangan elektronik, sehingga dilaporkan `MISSING` (REVIEW). Perda belum diuji.
- Kalau blok tanda tangan tidak ditemukan, LN hanya dicari di header halaman 1. Tidak
  ada zona lain yang aman dari sitasi LN di batang tubuh.
- Halaman OCR dengan salah baca pada kata anchor (`Disahkan`, `NOMOR`, `pada tanggal`)
  menyebabkan field terkait dilaporkan `MISSING`. Di V2, halaman `ocr_layer` di-OCR ulang
  (lihat [Perubahan V2](#perubahan-v2)), sehingga kasus ini berkurang kalau Tesseract tersedia.
- **Halaman gambar tanpa teks tanpa OCR** (Vercel, atau `--no-ocr`): field yang hilang diberi
  keterangan "mungkin ada di halaman gambar tanpa teks yang belum di-OCR (hal. …)", untuk
  dokumen Indonesia maupun Inggris (V2.7.1). Kalau **seluruh** halaman berupa gambar (scan
  murni, mis. UU 6/1997), semua field wajib diberi keterangan `IMAGE_ONLY_DETAIL`.
  Keterangan itu menyarankan OCR, misalnya Acrobat: Scan & OCR > Recognize Text, lalu simpan.
  Di PDF hasil hanya ada **satu** label margin ("hasil scan tanpa teks; perlu OCR"), bukan
  satu label per field, dan dokumen dihitung satu isu metadata. Di web, peringatannya
  menyarankan menjalankan OCR lalu mengunggah ulang.

## Perubahan V2

V2 menjawab lima batasan V1: konteks kalimat, ejaan lama, istilah/nama di luar KBBI, OCR,
dan kosakata bahasa Inggris. Pendekatannya tetap tanpa LLM. Korpus `Peraturan_0911`
(UU 1.638, PP 3.005, Perpres 1.403 PDF) dipakai sebagai acuan bahasa hukum, ditambah dua
wordlist terbuka. Fokus V2 adalah UU, PP, dan Perpres. Permen belum menjadi sasaran.

### Evaluasi

Setiap perubahan diukur pada sampel tetap yang sama (`eval/sample_v2.txt`, 142 PDF: 1 UU
per tahun 1945-2026, 30 PP, 30 Perpres, seed 20261028). Sampel ini dikecualikan dari
pembangunan leksikon korpus (hold-out).

```powershell
.\.venv\Scripts\python eval\scan_typo.py --sample eval\sample_v2.txt --out tmp\runs\NAMA [--ocr]
.\.venv\Scripts\python eval\compare_runs.py tmp\runs\SEBELUM tmp\runs\SESUDAH
.\.venv\Scripts\python eval\evaluate.py --gold eval\gold.csv --run tmp\runs\NAMA
```

Recall typo non-word diukur terpisah dengan benchmark sintetis (lihat
[9. Typo satu huruf yang terlewat](#9-typo-satu-huruf-yang-terlewat-v26)):

```powershell
.\.venv\Scripts\python eval\nonword\make_benchmark.py --sample eval\sample_v2.txt   # ±1,5 menit, sekali
.\.venv\Scripts\python eval\nonword\run.py --name NAMA [--compare SEBELUM]          # ±1,5 menit
```

`scan_typo.py` menjalankan `analyze_pdf` (tanpa menulis PDF), lalu menulis `candidates.csv`
dan `documents.csv`. `compare_runs.py` menampilkan jumlah per kategori/status dan token yang
berpindah kategori. `eval/gold.csv` berisi 841 kandidat baseline V1 dari 30 dokumen dengan
kolom `label` **yang masih kosong**. Setelah diisi (`typo`, `fp`, `ocr`), `evaluate.py`
menghitung precision dan recall. Sampai label tersedia, angka di bawah berupa jumlah kandidat
ditambah pemeriksaan manual atas token yang berpindah kategori.

Hasil pada 142 PDF (tanpa OCR ulang):

| | V1 | V2 |
|---|---|---|
| Total highlight | 1.854 | 926 |
| `FOREIGN_TERM` di-highlight | 754 | 235 |
| `HISTORICAL_SPELLING` di-highlight | 572 | 43 |
| `TYPO` HIGH | 85 | 85 |
| `TYPO` REVIEW | 200 | 155 |
| `SPACING` | 40 | 203 |
| `UNVERIFIED` (tidak di-highlight) | 875 | 386 |

Highlight berkurang 50%, padahal deteksi justru bertambah: kesalahan spasi kontekstual dan
typo yang di V1 tersembunyi sebagai `FOREIGN_TERM` atau `UNVERIFIED`.

### 1. Leksikon korpus (`build_corpus_lexicon.py`)

Script ini memindai halaman native seluruh PDF UU/PP/Perpres. Halaman OCR dan `ocr_layer`
dilewati. Pemindaian dilakukan setelah perbaikan encoding dan penggabungan kata terpotong,
lalu menulis:

- `corpus_lexicon.csv`: token dengan doc_freq ≥3, beserta total frekuensi, rentang tahun,
  jumlah tahun, dan kolom `valid` (dikenali dictionary + stemmer). Saat ini isinya 20.278
  token dari 4.844 PDF native. Kata valid yang muncul di ≥100 dokumen menjadi **kata umum**
  (`COMMON_WORD_MIN_DOCS`, 2.492 kata) yang dipakai aturan-aturan di bawah;
- `corpus_bigrams.csv`: frekuensi dokumen pasangan `di X`/`ke X`;
- `corpus_terms.txt` (297 term): token tak dikenal yang muncul di ≥3 dokumen dan ≥3 tahun
  berbeda, misalnya `royong`, `habibie`, `satyalancana`, `bolaang`, `kartanegara`. Token
  yang berjarak satu huruf (dua huruf untuk token ≥8 huruf) dari kata umum dibuang. Alasannya,
  typo yang ter-copy-paste lintas dokumen selalu dekat dengan kata yang benar:
  `pelaksanaanya` (18 dokumen), `negera`, `tangal`, `lndonesia`, `fresiden`, `intemasional`.

```powershell
.\.venv\Scripts\python build_corpus_lexicon.py --exclude eval\sample_v2.txt   # ±6 menit, 8 proses
.\.venv\Scripts\python build_corpus_lexicon.py --reselect   # hitung ulang corpus_terms.txt tanpa memindai
```

### 2. Wordlist bahasa Inggris

`english_words.txt` dibangun dari **SCOWL** (Spell Checker Oriented Word Lists, Kevin Atkinson,
http://wordlist.aspell.net/), level ≤50, varian US dan GB: 63.417 kata. Lisensinya permisif:
boleh dipakai, diubah, didistribusikan, dan dijual asalkan notice copyright disertakan
(`LICENSE-SCOWL.txt`). SCOWL juga menjadi sumber kamus Hunspell en_US/en_GB. Level di atas 50
memuat banyak kata langka yang bertabrakan dengan typo bahasa Indonesia.

```powershell
# unduh scowl-2020.12.07.tar.gz dari sourceforge.net/projects/wordlist, ekstrak ke tmp\downloads\scowl\x
.\.venv\Scripts\python build_english_words.py tmp\downloads\scowl\x\scowl-2020.12.07
```

Wordlist ini **tidak** digabung ke dictionary. Fungsinya hanya mengenali `FOREIGN_TERM`:

- Heuristik akhiran V1 (`-ing`, `-al`, dst.) kini hanya dipakai kalau wordlist tidak ada.
  Heuristik itu menyembunyikan typo yang kebetulan berakhiran sama: `banyal` (banyak),
  `tangal`, `lnternasional`, `peratural` kini terdeteksi.
- Kata Inggris yang berjarak satu huruf dari kata umum Indonesia (`mobile`/`mobil`,
  `national`/`nasional`) tidak otomatis dianggap asing, kecuali konteksnya asing
  (`jaringan mobile broadband`).
- Kata asing di dalam **kalimat berbahasa Inggris** (≥3 tetangga dalam jendela ±3 kata
  berupa kata Inggris) hanya dicatat di CSV. Naskah perjanjian dua bahasa sebelumnya
  menghasilkan ratusan highlight biru. Istilah asing di tengah kalimat Indonesia tetap
  ditandai.
- Istilah asing yang sama hanya di-highlight pada kemunculan pertama per dokumen.
  Kemunculan berikutnya hanya dicatat di CSV. Lampiran daftar produk PP 28/2021 mengulang
  `quick response code` dan `printed circuit board` di ratusan halaman (942 highlight → 387).

Alternatif yang dipertimbangkan:
- `wordfreq`: data CC BY-SA 4.0, sehingga turunannya wajib share-alike;
- WordNet: hanya lemma;
- `dwyl/english-words`: 466 ribu entri yang banyak sampahnya, sehingga ikut menutupi typo
  bahasa Indonesia;
- kamus hukum komersial seperti Black's Law: berhak cipta.

### 3. Nama diri (`PROPER_NAME`, tidak di-highlight)

Kandidat non-HIGH yang berhuruf awal kapital dianggap nama kalau memenuhi salah satu syarat:

- nama penandatangan dokumen itu (dari metadata);
- didahului kata penanda geografis (`Kabupaten`, `Kecamatan`, `Sungai`, `Danau`, `PKW`,
  `Long`, `Nanga`, dst.), langsung atau lewat rantai kata kapital (`Kabupaten Kutai
  Kartanegara`);
- token nama wilayah di `wilayah.txt`. Isinya 48.107 token dari 91.599 wilayah (provinsi
  s.d. desa) dari [`cahyadsn/wilayah`](https://github.com/cahyadsn/wilayah) (MIT,
  `LICENSE-WILAYAH.txt`), yang bersumber dari Kepmendagri. Repo `emsifa/api-wilayah-indonesia`
  tidak dipakai karena tidak berlisensi.

Typo kata umum di dalam nama juga berhuruf kapital: `Kotamadya Daserah`, `Wilayah Kccamatan`,
dan `Lembaran Negera` (*Negera* kebetulan nama sebuah desa). Karena itu token yang dekat
dengan kata umum hanya diterima kalau kedua bukti, penanda geografis **dan** gazetteer,
terpenuhi sekaligus. Contohnya `Long Midang`: *midang* dekat dengan bidang/sidang.

### 4. Typo kata umum yang tidak terkonfirmasi

Di V1, kandidat REVIEW yang sarannya tidak dipakai di tempat lain dalam dokumen menjadi
`UNVERIFIED` (tidak di-highlight). Aturan ini ternyata juga menyembunyikan typo kata umum
yang memang hanya sekali ditulis salah. Di V2, kandidat seperti itu kembali menjadi `TYPO`
REVIEW kalau berjarak satu huruf dari kata umum korpus: `dnegan`, `Thaun`, `memimbang`,
`tambaban`, `negcri`, `Mahkamah Agang`.

Pengecualiannya:
- dokumen ejaan lama;
- halaman OCR;
- potongan bertanda hubung;
- token yang muncul >2 kali di dokumen (misalnya nama tempat di tabel: `Sangata` 50×);
- nama wilayah.

### 5. Spasi kontekstual (`detect_context_spacing`)

Bagian ini menangani kesalahan yang hanya terlihat dari dua kata bersebelahan (V0 section 22).
Aturannya hanya berlaku di halaman native, dan ambangnya diambil dari statistik korpus:

| Pola | Contoh | Syarat |
|---|---|---|
| Awalan `di-`/`ke-` ditulis terpisah (HIGH) | `di maksud`, `di berikan`, `ke empat` | bentuk gabung ≥20× lebih sering dan muncul di ≥10 dokumen. `di situ` dan `di sesuatu` tidak ditandai |
| Kata depan ditulis serangkai (REVIEW) | `didalam`, `diatas`, `dibidang`, `kedalam` | bentuk terpisah ≥2× lebih sering dan muncul di ≥20 dokumen. Kata kerja `didata` dan `dicetak` tidak ditandai |
| Kata ulang tanpa tanda hubung | `masing masing`, `Bangsa Bangsa`, `Tojo Una Una` | bentuk berhubung ada di KBBI (HIGH) atau di korpus (REVIEW) |
| Kata tertulis dua kali (TYPO REVIEW) | `dan dan`, `untuk untuk`, `tanggal tanggal` | satu baris, tanpa tanda baca di antaranya |

`Pemerintah, pemerintah daerah` dan `PASAL DEMI PASAL. Pasal 1` tidak ditandai. Hasil pada
sampel: 8 awalan terpisah, 141 kata depan serangkai, 5 kata ulang, dan 10 kata ganda.

### 6. Ejaan lama

- Era ditentukan dari **isi**, yaitu jumlah kata berejaan lama (`jang`, `oe`, `dj`, `tj`,
  dst.) per 1.000 kata. Distribusinya bimodal: dokumen berejaan asli bernilai 30-126
  (uu1-1945: 126), sedangkan salinan yang sudah diketik ulang dengan EYD bernilai ~0
  walaupun tahunnya pra-1972. Ambangnya 20 (`HISTORICAL_DENSITY_MIN`). Kutipan judul UU
  lama di dokumen modern (`Propinsi Djawa Timur`, UU 12/2023: 16) tetap di bawah ambang.
- Di dokumen berejaan lama, ejaan lama itu otentik, sehingga `HISTORICAL_SPELLING` hanya
  dicatat di CSV (uu1-1945: 401 highlight → 0). Di dokumen modern tetap di-highlight.
- Ejaan serapan Belanda di dokumen pra-EYD dikenali sebagai ejaan lama: `legislatief`,
  `personeel`, `otonoom`, `effektif`, `tarief`, `propaedeuse`. Salah ketik huruf ganda
  (`daari`, `pembanngunan`, `ssampai`) tetap dianggap typo.

### 7. OCR

Scan murni tanpa text layer jarang ditemukan di korpus. Pada empat halaman pertama tiap
PDF (pemeriksaan V2.7.1):

| | UU | PP | Perpres |
|---|---|---|---|
| Teks ketikan | 1.404 | 2.704 | 839 |
| Scan + teks OCR tak terlihat | 232 | 295 | 561 |
| Scan tanpa teks sama sekali | 3 | 6 | 1 |

Teks hasil scan yang bisa diblok di viewer PDF hampir selalu berasal dari lapisan OCR tak
terlihat itu. Pengecualiannya 10 scan murni seperti UU 6/1997, yang tetap bisa diblok di
Adobe Acrobat karena Acrobat menjalankan OCR sendiri di memori. Lapisan teks itu tidak
tersimpan di file kecuali disimpan ulang, sehingga di Chrome/Edge atau di detektor tanpa OCR
dokumennya tidak punya teks.

Scan modern (2020+) umumnya sudah
punya text layer OCR tak terlihat dari JDIH (`ocr_layer`), dan kualitasnya buruk. Uji
dilakukan pada 24 halaman dari 6 PDF `ocr_layer`. Angka di tabel adalah persentase kata
≥3 huruf yang tidak dikenal dictionary maupun korpus:

| Varian | Kata tak dikenal | Waktu |
|---|---|---|
| Text layer bawaan JDIH | 2,41% (`fresioen`, `kmbaran`, `persetqjuan`) | 0 s |
| OCR ulang Tesseract 300 dpi | **1,03%** (sisanya kebanyakan nama tempat) | 80 s |
| + autocontrast + binarisasi Otsu | 1,05% | 80 s |
| 400 dpi | 1,17% | 93 s |
| `tessdata_best` (float) | 0,88% | 160 s |
| `--user-words` kosakata korpus | 0,99% | 80 s |
| OCR ulang per kata (crop 600 dpi, `--psm 7`) | 3 dari 36 kata membaik | - |

Yang dipasang hanya **OCR ulang halaman `ocr_layer`**. Pilihan teks dibuat per halaman, yaitu
teks yang kata tak dikenalnya lebih sedikit, sehingga halaman yang OCR bawaannya sudah bagus
tidak dirugikan. Varian lain tidak memberi perbaikan yang sepadan dengan biaya atau
kompleksitasnya.

Pada 18 dokumen `ocr_layer` di sampel eval (768 halaman), kandidat turun dari 836 menjadi
617, dan highlight `OCR_REVIEW` (salah baca yang tampil sebagai temuan) dari 201 menjadi 90.
Tidak ada temuan `TYPO` yang hilang. Efek sampingnya, metadata ikut membaik: blok penetapan
PP 32/2023 yang sebelumnya tidak terbaca kini lengkap, dan `2O Agustus 2O25` terbaca
`20 Agustus 2025`. Biayanya ±3 detik per halaman jika diproses satu per satu (sekitar
8 detik per halaman saat 8 proses berjalan paralel). Fitur ini bisa dimatikan dengan `--keep-ocr-layer`. Di Vercel (tanpa Tesseract)
text layer bawaan tetap dipakai.

### 8. Dokumen berbahasa Inggris

`Peraturan_0911/TERJEMAHAN` berisi 22 terjemahan resmi UU berbahasa Inggris. Bahasa ditentukan
**per halaman**: halaman dengan ≥40 kata berlabel Inggris kalau ≥60% katanya ada di kamus
Inggris dan proporsinya lebih besar daripada kata Indonesia. Halaman pendek mengikuti mayoritas
dokumen. Pemisahannya tegas:
- 1.007 halaman terjemahan semuanya lolos (rasio Inggris ≥0,77, median 1,00);
- dari 2.400 halaman dokumen Indonesia di sampel eval, hanya satu yang lolos, dan itu memang
  lampiran berbahasa Inggris (Perpres 158/2014).

Ringkasan (`summary.language`) bernilai `id`, `en`, atau `campuran`, dan web menampilkannya
di toolbar.

Halaman berbahasa Inggris diperiksa dengan `classify_word_en`:
- **Kamus.** Validitas memakai `english_words_full.txt` (SCOWL ≤80 termasuk kata kapital,
  nama diri, dan singkatan; 282.651 kata, mencakup `hereinafter`, `arbitral`, `cadastre`,
  `arrestee`). Saran koreksi diambil dari `english_words.txt` (≤50). Level 95 tidak dipakai
  karena memuat typo seperti `adminstrations`.
- **Bentuk yang dianggap valid:**
  - posesif dan jamak dalam kurung: `government’s`, `arbitrator(s)`;
  - gabungan dengan `/` atau `-`: `state/local`;
  - awalan lazim: `non-`, `sub-`, `socio-`;
  - bentuk gabung yang ada di kamus: `post-mortem`;
  - istilah korpus terjemahan (`english_corpus_terms.txt`, `build_corpus_lexicon.py --english`):
    `staatsblad`, `mutatis mutandis`, `grantor`.
- **Kata bahasa Indonesia:**
  - huruf kapital → `PROPER_NAME` (CSV), misalnya *Dewan Perwakilan Rakyat*;
  - dikutip, dimiringkan, ada di `untranslated_terms.txt` (`adat`, `ulayat`, `rupiah`), atau
    jarang di korpus (`eigendom`, `sukuk`) → `FOREIGN_TERM` informatif;
  - kata Indonesia **umum** berhuruf kecil → kategori baru **`UNTRANSLATED`** (REVIEW, hijau
    limau), kemungkinan belum diterjemahkan.
- **Typo, spasi hilang, kata ganda:**
  - transposisi dan fuzzy, dengan aturan UNVERIFIED yang sama seperti bahasa Indonesia;
  - spasi hilang dengan bagian minimal dua huruf (`istransferred` → *is transferred*);
  - kata ganda (`the the`); `had had` dan `that that` tidak ditandai.
- **Yang dilewati:**
  - pemenggalan akhir baris pada kata majemuk tidak dilaporkan, karena di bahasa Inggris
    tanda hubung itu bagian kata;
  - aturan khusus Indonesia (awalan di-/ke-, ejaan lama) tidak berjalan.

Hasil pada 22 terjemahan: **43 TYPO** dan **13 SPACING**, kebanyakan kesalahan asli:
- salah eja: `goverment`, `repeteadly`, `perfoming`, `preceeding`, `posseses`, `resepective`,
  `unautrorized`, `adminstrations`, `medicial`, `entitites`;
- kata ganda: `the the`, `of of`, `for for`;
- spasi hilang: `apartmentsbetween`, `derivingfrom`, `maynot`, `istransferred`.

Sisanya varian ejaan atau istilah teknis yang masih layak dicek (`aircrafts`, `immoveable`,
`metabolomic`). Hanya satu kata yang ditandai `UNTRANSLATED` (`aktiva`). Pada 142 dokumen
Indonesia, jumlah highlight tidak berubah (926).

**Metadata** dokumen yang dominan berbahasa Inggris dibaca `detect_metadata_en`. Field,
kategori, warna, dan `_metadata.csv`-nya sama dengan dokumen Indonesia:

| Field | Pola |
|---|---|
| Jenis, nomor, tahun, tentang | `LAW OF THE REPUBLIC OF INDONESIA` / `NUMBER 1 OF 1979` / `ON` / ... sampai `BY THE BLESSINGS OF ...`, `PRESIDENT OF THE REPUBLIC ...`, atau `Considering`. Jenis lain: `GOVERNMENT REGULATION`, `PRESIDENTIAL REGULATION`, dst. |
| Penetapan | `Enacted in Jakarta` (juga `Issued`, `Ratified`) → `on <tanggal>` → jabatan → `signed` → nama |
| Pengundangan | `Promulgated in Jakarta` atau `Promulgated` saja → pola yang sama |
| LN | `STATE GAZETTE ... OF 2011 NUMBER 49`, `YEAR 2025 NUMBER 162`, `NUMBER 5 OF 2004` (huruf kapital; sitasi di batang tubuh memakai huruf campuran) |
| TLN | `SUPPLEMENT TO/OF THE STATE GAZETTE ... NUMBER 5248`, kemunculan terakhir |

Halaman tanda tangan terjemahan umumnya stempel hasil scan, sehingga teksnya sering rusak.
Yang ditangani:
- angka terbaca huruf: `2OA4`, `2AO4`, `2OOg`, `2l April`;
- kata penanda rusak: `trnacted in`, `an 14 January`, `ort 24 September`;
- nama tempat rusak: `Jaka-rta` (kolom `normalized` berisi `Jakarta`).

Kalau tanggalnya terlalu rusak (`2 i. April 2Ol7`), nilainya dilaporkan apa adanya sebagai
perlu dicek. Contoh format di Lampiran UU 13/2022 (`on ...`, `NUMBER ... TAHUN ...`) dilewati.

**Cek konsistensi:**
- judul Penjelasan (`ELUCIDATION OF ...`) dan Lampiran (`ANNEX ...`) dibanding judul. Cukup
  satu judul yang cocok, karena Lampiran UU 13/2022 memuat contoh judul peraturan lain;
- tahun penetapan dibanding judul;
- tanggal pengundangan tidak lebih awal dari penetapan;
- tahun LN dibanding tanggal pengundangan;
- nama file `uu-no-N-tahun-Y` dibanding judul (REVIEW).

Hasil pada 22 terjemahan (`eval/scan_metadata_en.py`):

| | Dengan OCR | Tanpa OCR (Vercel) |
|---|---|---|
| Judul, jenis, nomor, tahun, tentang | 22/22 | 22/22 |
| Tanggal dan pejabat penetapan | 22/22 | 9/22 |
| Tanggal dan pejabat pengundangan | 22/22 | 9/22 |
| Nomor LN | 22/22 | 8/22 |
| Nomor TLN | 19/22 | 19/22 |

- Tiga TLN yang kosong (UU 13/2022, 26/2000, 42/1999) memang tidak tertulis di dokumennya.
- Tanpa OCR, 13 dokumen tidak terbaca blok tanda tangannya karena halamannya gambar, dan
  keterangan field menyebut nomor halaman gambar itu. Di UU 4/2011 tanggal penetapannya
  terlalu rusak, sehingga dilaporkan sebagai perlu dicek. Di UU 45/2009, baris LN tidak terbaca
  (`IqUMBER`).
- Satu temuan nyata: `uu-no-15-tahun-2011_terjemah.pdf` ternyata berisi UU 15/**2019**.
- Tidak ada MISMATCH palsu pada mode OCR.

Pemilihan teks OCR ulang (`_unknown_word_ratio`) kini juga memakai kamus Inggris. Pada 6
dokumen scan Indonesia, 5 hasilnya identik; di UU 81/2024 satu halaman berganti pilihan teks
(+1 `OCR_REVIEW`, metadata tetap). Pada 142 dokumen Indonesia tanpa OCR, metadata dan temuan
identik dengan versi sebelumnya.

### 9. Typo satu huruf yang terlewat (V2.6)

`eval/gold.csv` hanya berisi kandidat yang sudah ditemukan detektor, sehingga typo yang
terlewat tidak pernah terukur. `eval/nonword/` menutup celah ini:
- `make_benchmark.py` mengekstrak 142 dokumen hold-out dengan `analyze_pdf` tanpa OCR
  (halaman native berbahasa Indonesia, konteks dokumen sama dengan produksi);
- lalu menyuntikkan satu typo ke kata sah di posisi acak, 800 butir per jenis: ganti huruf
  (70% tombol bersebelahan), huruf hilang, sisip, ganda, tukar;
- mutasi yang kebetulan menjadi kata sah (7% untuk ganti huruf, 14% untuk huruf hilang) tidak
  dipakai, karena itu ranah [`eval/realword/`](eval/realword/README.md);
- `run.py` mencatat recall per jenis × panjang kata dan gerbang yang menelan typo, serta
  jumlah tanda di teks bersih.

Hasil pengukuran V2.5 mengungkap empat kebocoran:

| Penyebab | Contoh yang lolos | Porsi typo |
|---|---|---|
| `fuzz.ratio` menghitung satu substitusi sebagai dua operasi, sehingga kata 5–8 huruf hanya mendapat 80–87,5, di bawah `REVIEW_THRESHOLD` | `dengsn`, `bebetapa`, `adlaah` | 17% |
| Kata < 5 huruf tidak diperiksa | `yng`, `untk`, `atua` | 15% |
| Kolam saran hanya kata dasar KBBI, jadi typo kata berimbuhan tidak punya target | `dilakukn` (skor terbaik `dilamun` 80) | (bagian dari baris 1) |
| Stemmer menerima kata kalau stem apa pun ada di KBBI, termasuk entri 2–3 huruf | `memberikn` (stem `ikn`), `pertauran` | 5% |

Perbaikan:
- **Kolam saran** = dictionary + token korpus valid yang muncul di ≥20 dokumen
  (`suggestion_set`). Dua jenis token dikecualikan:
  - typo yang ter-copy-paste dan lolos stemmer (`peratuan` 24 dokumen vs peraturan 4.463,
    `dangan`, `pemeritah`), yaitu token yang berjarak satu huruf dari kata umum yang ≥20×
    lebih sering;
  - kata depan serangkai (`didaerah`).
  Bentuk berhubung korpus (`ketentuan-ketentuan`) hanya dipakai untuk token berhubung, karena
  `warganegara` sempat menjadi HIGH → `warga-negara`.
- **Jarak edit.** Kalau skor fuzzy di bawah 88, token tetap menjadi kandidat jika berjarak satu
  huruf (hapus, sisip, ganti, tukar) dari kolam saran. Kata ≥9 huruf boleh berjarak dua huruf
  dari kata umum (`silaksankan` → dilaksanakan).
- **Kata 3–4 huruf** yang berjarak satu huruf dari kata umum (`yng`, `Dcsa`, `Pasl`).
  Singkatan kapital, angka Romawi, wordlist Inggris, dan gazetteer dilewati.
- **Lolos stemmer tetapi tidak lazim di korpus** (`seperi`, `transpotasi`, `dangan`).
- **Typo judul kapital** (`TENTNG`) tidak lagi dianggap singkatan.

Untuk tiga aturan terakhir dan jarak edit, token yang ada di korpus baru dianggap sah kalau kata
umum terdekatnya kurang dari 200× lebih sering (`CORPUS_TYPO_DF_RATIO`). Contohnya `yng`
(6 dokumen) vs `yang` (4.761). Kata sah yang paling dekat ke ambang ini adalah `tegasnya` (147×)
dan `teratas` (108×).

Buktinya lebih lemah daripada skor ≥88, jadi hasilnya selalu **TYPO REVIEW**, dengan `detail`
yang menyebut aturannya. Aturan ini juga tidak berlaku pada:
- dokumen ejaan lama, halaman OCR, potongan bertanda hubung, dan token yang muncul >2× di
  dokumen;
- kata miring, frasa asing, dan kata Inggris (`"go public"`);
- nama, yaitu cukup satu bukti: penanda geografis **atau** gazetteer (`Kabupaten Hajati`);
- saran yang bukan kata umum, kecuali dipakai di dokumen yang sama.

Hasil (`eval/nonword`, 3.999 butir):

| Jenis typo | V2.5 | V2.6 | Split B (V2.6) |
|---|---|---|---|
| Ganti huruf | 30,9% | 82,6% | 85,4% |
| Huruf hilang | 53,6% | 83,4% | 82,7% |
| Huruf sisip | 83,9% | 95,5% | 95,6% |
| Huruf ganda | 81,2% | 91,5% | 91,7% |
| Tukar huruf | 51,6% | 87,5% | 87,3% |
| **Total** | **60,2%** | **88,1%** | **88,5%** |

Saran koreksi tepat pada 97,7% typo yang tertangkap. Dari sisa yang lolos, 4,8% adalah kata
pendek yang menjadi 2 huruf (`pd`) atau kebetulan kata Inggris (`bag` dari *bagi*), dan 2,7%
tidak punya target satu huruf.

Pada teks bersih 142 dokumen (281.076 kata), tanda naik dari 0,91 ke 1,12 per 1.000 kata
(+59, tidak ada yang hilang). Hasil pemeriksaan manual atas 59 tanda baru ada di
`eval/nonword/missed_real.csv` (label usulan, perlu diverifikasi):
- **49 typo asli** yang di V2.5 terlewat: `sepenuhnha`, `NOMNOR`, `dindangkannya`, `pejaknya`,
  `barnag`, `Pasl`, `kegaitan`, `bertangung`, `Dcsa`, `mcliputi`;
- 4 berasal dari teks OCR Perpres 49/2024 (`PRESIOEN`);
- 6 alarm palsu: 4 ejaan lama tidak baku (`anggautanya`, `fihak`, `Mengesyahkan`), `kerja
  samanya`, dan judul Belanda `Ordonantie`.

Istilah sah `kejuangan` dan `fasa` ditambahkan ke `legal_terms.txt`.

Pipeline penuh (`scan_typo.py`, tanpa OCR ulang):
- highlight naik dari 926 ke 979, terdiri atas `TYPO` HIGH 85 → 97 dan REVIEW 155 → 202;
- status HIGH lama tidak berubah;
- `kegunaanya` dan `keanggotaanya` naik dari REVIEW ke HIGH, karena bentuk benarnya kini ada di
  kolam saran;
- di halaman `ocr_layer`, bertambahnya kandidat membuat lebih banyak pola salah baca OCR
  dikenali, sehingga 11 `OCR_REVIEW` (`bagran`, `tah:un`) menjadi `OCR_ARTIFACT`.

Waktu proses tidak berubah: UU 10/1994 (133 halaman) 3,9 detik, PP 28/2021 (309 halaman)
6,4 detik.

### 10. Typo berupa kata sah (`REAL_WORD`, V2.7)

Typo yang kebetulan menghasilkan kata sah (`kepala` untuk *kepada*, `uang` untuk *yang*,
`mengenal` untuk *mengenai*) lolos dari pemeriksaan kamus. V2.7 memasang hasil eksperimen
[`eval/realword/`](eval/realword/README.md) ke detektor sebagai kategori `REAL_WORD`, dengan
status REVIEW. Cara kerjanya:
- **Confusion set** (`build_ngrams.py`):
  - 682 pasangan kata sah yang berjarak satu huruf dan muncul di ≥50 dokumen;
  - 236 pasangan **satu arah**, yaitu token korpus yang lolos stemmer tetapi tidak ada di KBBI
    dan berjarak satu huruf dari kata umum yang ≥20× lebih sering. Sebagian besar adalah typo
    yang ter-copy-paste dan di V2.6 masih dianggap sah: `kemanan`, `menganggu`, `bersangkuan`,
    `dilakuan`, `belaku`. Kata sah seperti `dipasarkan` tidak ditandai, karena konteksnya
    sendiri yang lazim.
- **Pasangan yang dikecualikan** (`dictionary/realword_exclude.txt`, 45 pasangan):
  - varian ejaan baku/tidak baku (`objek/obyek`, `izin/ijin`, `utang/hutang`, `diubah/dirubah`);
  - pasangan yang sama-sama sah di konteks yang sama (`ditetapkan/diterapkan`,
    `pejabat/penjabat`, `antara/antar`).
  Pasangan jenis kedua dipilih dari **korpus latih**, bukan dari sampel eval, dengan
  `eval/realword/selfflag.py`: ≥2% kemunculan kata itu di korpus sendiri sudah ditandai.
  Pasangan yang lajunya tinggi karena korpusnya memang memuat typo itu sengaja dipertahankan,
  misalnya `mengenal/mengenai`, `asal/pasal`, dan `darah/daerah` di "Rakyat Darah".
- **Skor** sama dengan eksperimen: log(trigram + 0,3 × perkiraan dua bigram).
  Kata ditandai kalau skor pasangan terbaik ≥ skor kata tertulis + `REAL_WORD_THRESHOLD`.
- **Model ringkas** (`build_ngrams.py --export`):
  - n-gram dengan hitungan <2 dibuang, lalu kunci disimpan sebagai hash 64-bit terurut +
    hitungan numpy, sehingga 31 MB menjadi **5,8 MB** (`realword_ngrams.npz`);
  - recall pada benchmark hampir sama dengan model penuh (82,1% vs 83,4%, sebelum pengecualian);
  - waktu muat tidak berubah, dan pemeriksaan bertambah 0,2–0,9 detik per dokumen 133–309
    halaman.
- **Yang dilewati** (`detect_real_word`):
  - halaman OCR atau berbahasa Inggris, dan dokumen berejaan lama;
  - kata miring, singkatan kapital (`APBD`, `DPRD`), dan kata kapital di dalam rangkaian kata
    kapital (nama tempat, judul);
  - kata yang bigram kiri atau kanannya **muncul lagi di dokumen yang sama**. Typo jarang
    berulang identik, sedangkan kolokasi sah memang berulang (`kawasan andalan`,
    `tadah hujan`, `layanan pengaduan`).

Kalibrasi memakai benchmark sintetis `eval/realword` (1.000 positif, 20.000 negatif;
threshold disetel pada split A, dilaporkan pada split B):

| Setelan | Threshold | Recall | Saran tepat | Alarm palsu / 1.000 kata |
|---|---|---|---|---|
| Sedang (`--real-word-threshold 2.34`) | 2,34 | 77,8% | 99% | 0,29 |
| Ketat (default) | 3,48 | 73,5% | 99% | 0,15 |

Aturan kolokasi dokumen memangkas alarm palsu dari 0,69 menjadi 0,29 dengan recall 79,7% →
77,8%. Dua alternatif lain diuji dan tidak dipakai, karena pada alarm palsu yang sama
recall-nya lebih rendah:
- syarat konteks tertulis tidak lazim di korpus;
- threshold per kata dari korpus latih.

**Hasil di teks asli** (142 dokumen, 281.076 kata): 93 tanda `REAL_WORD` (0,33 per 1.000 kata),
tanpa mengubah temuan lain. Hanya sekitar 6 yang typo atau penulisan tidak baku sungguhan:
- `pasal ini dalah` → adalah;
- `berlaku surat sampai dengan` → surut;
- `dengan angkat 1560` → angka;
- `itu sering dengan` → seiring;
- `disharmoni dan dan`;
- `berkerja`.

Sisanya kata sah yang konteksnya jarang di korpus (`hak`/`hal`, `dana`/`dan`, `atas`/`atau`,
`bahan`/`badan`), terutama di dokumen 1946–1967. Precision rendah ini konsekuensi base rate:
typo kata sah di dokumen yang sudah terbit sangat jarang (±1 per 50.000 kata pada sampel), jadi
alarm palsu 1 per 3.000 kata pun mendominasi. Karena itu kategorinya REVIEW dengan warna
tersendiri. Untuk dokumen final yang jarang mengandung typo, setelan ketat lebih tenang. Untuk
draf yang masih banyak salah ketik, setelan sedang lebih berguna.

Membangun ulang (setelah korpus atau daftar pengecualian berubah):

```powershell
.\.venv\Scripts\python eval\realword\build_ngrams.py --exclude eval\sample_v2.txt   # ±5 menit, 8 proses
.\.venv\Scripts\python eval\realword\build_ngrams.py --export                      # model ke dictionary/
.\.venv\Scripts\python eval\realword\make_benchmark.py --sample eval\sample_v2.txt --negatives 20000
.\.venv\Scripts\python eval\realword\run.py --compact                              # kalibrasi threshold
.\.venv\Scripts\python eval\realword\selfflag.py 2.34                              # kandidat pengecualian
```

Kalau hanya `realword_exclude.txt` yang berubah, cukup jalankan `--export`, lalu `run.py --compact`.
`run.py` belum menerapkan aturan kolokasi dokumen, karena aturan itu butuh konteks dokumen.
Angka di tabel di atas dihitung dengan konteks dokumen dari `tmp/nonword/docs`.

### 11. Kecepatan dan typo yang masih terlewat (V2.8)

**Indeks saran (SymSpell).** `SuggestionIndex` memakai algoritma symmetric delete (jarak 2,
awalan 7 huruf, verifikasi `rapidfuzz` OSA), menggantikan pemindaian 75 ribu kata per token tak
dikenal. Klasifikasi 43 dokumen turun dari 37 ke 14-17 detik tanpa mengubah kata yang ditandai.
Ambang REVIEW/HIGH dihitung dari skor tertinggi; urutan saran dihitung terpisah (jarak, dipakai
di dokumen, frekuensi korpus): `myasarakat` kini → masyarakat, dulu `masarakat`. Token ≥11 huruf
yang tidak ditemukan di indeks masih dipindai penuh.

**Entri KBBI langka.** Hanya 10.632 dari 74.536 entri `kbbi.csv` pernah muncul di korpus. Typo
yang kebetulan sama dengan entri langka (`berlau`, `entang`) dulu selalu dianggap sah. Kini
ditandai TYPO REVIEW kalau ≥5 huruf dan berjarak satu huruf dari kata umum, kecuali terdaftar di
`kbbi_keep.txt`. Aturan ini hanya aktif untuk jenis peraturan yang membentuk leksikon korpus
(`CORPUS_DOCUMENT_TYPES`). Pada 84 Permen (`eval/sample_permen.txt`) aturan itu menandai 32 kata
dan hampir semuanya sah (`angsa`, `silat`, `ukiran`).

**Dokumen pra-1972 berejaan EYD.** Aturan typo lemah dulu dimatikan berdasarkan tahun. Dari 38
dokumen pra-1972 di sampel, 35 sudah diketik ulang dengan EYD. Kini yang dilihat isinya
(`historical_document`). Ejaan tidak baku zamannya (`fihak`, `anggauta`) ada di
`old_spelling_variants.txt` dan hanya dicatat di CSV.

**OCR paralel.** Halaman dirender berurutan, proses Tesseract berjalan paralel (`--ocr-workers`),
masing-masing satu thread. UU 3/2022 (160 halaman, 130 scan): 592 detik → 269 (3 proses) atau 237
(4 proses), teks identik. Dokumen scan yang diperiksa per bagian di web tidak lagi di-OCR dua
kali: `api/check.py` menahan hasil OCR tahap 1 di memori (`OcrCache`).

| `eval/nonword` | V2.7 | V2.8 |
|---|---|---|
| Recall | 88,1% | 92,5% |
| Recall dokumen pra-1972 berejaan EYD | 56,8% | 95,6% |
| Recall typo = entri KBBI langka (`benchmark_kbbi.jsonl`) | 0% | 27,0% |
| Saran tepat | 97,7% | 97,6% |
| Tanda di teks bersih per 1.000 kata | 1,12 | 1,17 |

`kbbi_keep.txt` dan `old_spelling_variants.txt` sebagian disusun dari tanda palsu di sampel eval
yang sama, jadi angka teks bersih sedikit optimistis. `make_benchmark.py --kbbi-only` membuat
benchmark KBBI tanpa menimpa `benchmark.jsonl` (isinya bergeser kalau kamus berubah).

### 12. Pemeriksa konteks (V3.0, `contextCheck.py`)

Tanda yang sudah jadi dinilai ulang oleh LLM yang membaca kalimatnya. Opsional: tanpa
`GEMINI_API_KEY` tidak ada permintaan keluar, dan hasilnya sama dengan detektor biasa.

- **Yang dinilai** (`apply_context`): TYPO, SPACING, dan REAL_WORD berstatus HIGH/REVIEW yang
  di-highlight di halaman native berbahasa Indonesia. Pemenggalan di ujung baris tidak dinilai.
- **Kandidat tambahan**: REAL_WORD berselisih skor 2,0-3,48 (`CONTEXT_EXTRA_THRESHOLD`), paling
  banyak 80 per dokumen.
- **Yang dikirim**: kalimat (20 kata di kiri dan kanan), kata yang diapit `«...»`, dan saran. Nama
  berkas, halaman, dan pengguna tidak pernah ikut. `store: false`.

| Penilaian | REVIEW | HIGH | Kandidat tambahan |
|---|---|---|---|
| `typo` | tetap, alasan ditambahkan | tetap | muncul sebagai REVIEW kalau perbaikannya kata sah yang ejaannya dekat |
| `ragu` / tidak ternilai | tetap | tetap | dibuang |
| `benar` | tidak di-highlight, tetap di CSV | tetap, diberi catatan | dibuang |

**Model.** Utama `gemini-3.5-flash-lite` (3-8 detik per 20 kalimat), cadangan `gemini-3.8-flash`.
Saat diuji (20 Desember 2026), 3.8 Flash tingkat gratis sering menjawab HTTP 503, atau butuh 74 detik
untuk 10 kalimat. Galat, batas waktu (60 detik per dokumen), atau kuota habis: pindah model, lalu
kembali ke hasil tanpa konteks dengan pemberitahuan.

**Privasi.** Tingkat gratis Gemini memakai isi permintaan untuk pengembangan produk dan bisa dibaca
peninjau manusia. Jangan dipakai untuk rancangan yang belum terbit; halaman web menyediakan kotak
centang per pemeriksaan. Jangan mengisi `GEMINI_API_KEY` di deploy publik (Vercel): siapa pun bisa
menghabiskan kuotanya.

```powershell
$env:GEMINI_API_KEY = "..."                                   # atau GEMINI_API_KEY=... di .env (dibaca eval saja)
.\.venv\Scripts\python api\check.py                          # halaman web dengan kotak centang Periksa konteks
.\.venv\Scripts\python eval\context\make_sheet.py            # butir yang akan dinilai -> tmp/context/sheet.csv
.\.venv\Scripts\python eval\context\run.py --split setel      # ukur pada set penyetelan
.\.venv\Scripts\python eval\context\run.py --split uji        # angka akhir; jangan dipakai menyetel prompt
.\.venv\Scripts\python eval\context\extra.py                  # typo sintetis yang dilewati V2.8
```

**Data acuan** (`eval/context/labels.csv`, 1.307 butir dari 226 dokumen sampel). Labelnya dibuat
**dua AI (Claude) yang bekerja terpisah, bukan manusia**: sama pada 93,9% butir (kappa 0,885). Yang
berbeda diperiksa lagi, sisanya `ragu` dan dilaporkan terpisah. Dokumen dibagi tetap: "setel" dan
"uji". Prompt, ambang, dan tanda baca di luar `«...»` hanya disetel pada "setel".

| Set uji (77 dokumen) | Target | Hasil |
|---|---|---|
| Typo tetap terlihat | 97% | 98,7% (295/299) |
| Tanda keliru tersembunyi | 60% | 72,5% (100/138) |
| Tanda tambahan memang typo | 70% | 50% (2/4), belum tercapai; contohnya terlalu sedikit |

28 dari 38 tanda keliru yang tersisa adalah "pasca-Krisis" di satu Permenkes. Aturan
`_is_prefix_before_capital` yang menghapusnya dibuat **sesudah** set uji dilihat, jadi ketepatan 96,1%
(tanpa aturan itu 88,1%) sedikit optimistis. Pada 38 typo kata sah sintetis yang dilewati V2.8, 37
ditemukan kembali; dengan ambang 2,0, 25 di antaranya yang dikirim.

## Batasan V2

- Gold set (`eval/gold.csv`) belum dianotasi, jadi precision belum terukur. Recall typo
  non-word terukur lewat benchmark sintetis `eval/nonword/` (88% di V2.6), tetapi distribusi
  typo nyata bisa berbeda. `eval/nonword/missed_real.csv` adalah awal gold set recall dari
  dokumen sungguhan.
- Typo yang ter-copy-paste di korpus dan lolos stemmer (`kemanan`, `menganggu`) hanya
  ditangkap lewat konteks (`REAL_WORD`). Typo kata pendek yang menjadi kata 2 huruf (`pd`)
  atau kata Inggris (`bag` dari *bagi*) belum diperiksa.
- `REAL_WORD` hanya melihat satu kata di kiri dan kanan. Precision-nya di dokumen terbit rendah
  (±6 dari 93 tanda pada sampel), terutama untuk pasangan kata yang sangat sering (`hak`/`hal`,
  `atas`/`atau`) dan di dokumen lama. Tata bahasa belum ditangani. IndoBERT
  (`indolem/indobert-base-uncased`) hanya menambah 3–7 poin recall, dengan biaya PyTorch
  ±1,3 GB yang tidak muat di Vercel.
- Kata depan serangkai (`diatas`, `didalam`) ditandai REVIEW sesuai PUEBI. Masalahnya,
  bentuk ini juga lazim di korpus (`didalam` di 294 dokumen), sehingga hasilnya bisa terasa
  ramai. Ambangnya diatur lewat konstanta `SPACING_PREPOSITION_*`.
- Leksikon korpus mencerminkan isi `Peraturan_0911` saat dibangun. Potongan kata yang gagal
  digabung (`gaimana`, `nasio`) ikut masuk. Bangun ulang leksikon setelah korpus berubah.
- Nama tempat yang dekat dengan kata umum dan tidak didahului penanda (`Long Bawan` vs
  *bawa*, `Gosong Awing`) masih bisa muncul sebagai REVIEW. Nama sungai/gunung yang tidak
  ada di gazetteer bergantung pada kata penanda.
- Istilah sah yang dekat dengan kata umum (`infestasi` vs *investasi*) bisa ikut naik dari
  UNVERIFIED menjadi REVIEW.
- OCR tetap bagian paling lama: ±2 detik per halaman scan dengan 3 proses (V2.8).
- Dictionary KBBI tetap bersifat umum. Istilah hukum baru yang belum ada di korpus atau di
  `legal_terms.txt` masih muncul sebagai REVIEW.
