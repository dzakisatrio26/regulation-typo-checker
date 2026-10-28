# Typo Detector V1

Prototype deteksi typo "obvious" (mis. `Indonsia` → `Indonesia`) pada dokumen PDF
berbahasa Indonesia — baik yang sudah punya text layer maupun hasil scan/image (lewat
OCR fallback). Lihat [`typo_detector_v0.md`](typo_detector_v0.md) untuk spesifikasi
dasar V0.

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
│   ├── corpus_sample.txt    # daftar PDF sampel untuk leksikon korpus
│   └── corpus_terms.txt     # hasil --build-corpus-lexicon (saat ini 0 term)
├── img_sample_test/        # capture false detection (sumber regression test)
├── tests/                  # regression test (unittest)
├── api/check.py            # endpoint web (Vercel Python Function) + server uji lokal
├── public/index.html       # halaman upload PDF
├── vercel.json, .vercelignore
├── .venv/                  # virtual environment (lokal, tidak perlu dikomit)
├── requirements.txt
├── typoDetectorV0.0.py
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
--frequency-threshold N       default: 2    (kata HIGH berulang identik >=N kali/dokumen -> REVIEW; 0 = matikan)
--show-ocr-noise              highlight juga OCR_ARTIFACT/OCR_UNCERTAIN di PDF (default: hanya di CSV)
--show-unverified             highlight juga kandidat UNVERIFIED (default: hanya di CSV)
--no-margin-notes             jangan tambahkan kolom keterangan di kanan halaman
--no-metadata                 jangan deteksi metadata peraturan (dan tidak menulis <stem>_metadata.csv)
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
├── public/index.html  # halaman upload: drag & drop, ringkasan, tabel mark, unduh PDF/CSV
├── vercel.json      # konfigurasi function (maxDuration, file yang ikut di-bundle)
└── .vercelignore    # .venv, input/, output/, dst tidak ikut di-upload
```

`api/check.py` menerima isi PDF mentah (`Content-Type: application/pdf`, nama file di header
`X-Filename`), menjalankan `process_pdf` di folder sementara, lalu mengembalikan JSON berisi
ringkasan, baris CSV, dan PDF bertanda (base64). Tidak ada file yang disimpan.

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
- **Maks 3 MB per PDF.** Vercel membatasi body request/response sekitar 4,5 MB, dan response
  memuat PDF hasil dalam base64. Rata-rata PDF di `Peraturan_0911/UU` sekitar 0,74 MB.
- **Durasi.** `maxDuration` diset 60 detik di `vercel.json`. Uji lokal tanpa OCR: UU 10/1994
  (133 halaman) selesai dalam ±4 detik, ditambah cold start beberapa detik untuk memuat
  dictionary. Naikkan nilainya jika paket Vercel Anda mengizinkan.
- **Ukuran bundle.** Dependency sekitar 200 MB (pandas + numpy ±120 MB), mendekati batas bundle
  function Python. Jika build gagal karena ukuran, ganti pemakaian pandas dengan modul `csv`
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
  threshold), dan kolom `detail` berisi alasan klasifikasi.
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

  Sampel saat ini: `dictionary/corpus_sample.txt`, berisi 30 PDF acak (seed 20261027) dari
  `Peraturan_0911/UU` yang ber-text layer ketikan; PDF di `input/` tidak diikutkan. Hasilnya
  **0 term**: seluruh 1.141 token yang muncul di ≥3 dokumen sudah dikenali valid oleh pipeline.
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
  menyebabkan field terkait dilaporkan `MISSING`.

## Batasan V1

- Tidak ada pemahaman konteks kalimat/tata bahasa (mis. `di ubah`, `yang di maksud` tidak
  terdeteksi) — **ditunda ke V2**, karena butuh pendekatan di luar pengecekan per-kata
  independen (lihat section 22 spec).
- Dokumen dengan ejaan lama (pra-EYD, mis. UU 1945 yang pakai `dj`, `tj`, `j` untuk `y`)
  tetap menghasilkan banyak kandidat REVIEW — **ditunda ke V2**. Kalibrasi threshold V1
  mengurangi jumlahnya sebagai efek samping (≈399→≈247 pada sample UU 1945) tapi tidak
  menyelesaikan akar masalahnya (dictionary modern vs ejaan historis).
- Dictionary KBBI bersifat umum; istilah hukum/nama orang/singkatan teknis yang tidak ada
  di dictionary akan tetap muncul sebagai kandidat REVIEW (kuning) — perlu direview
  manual, bukan otomatis dianggap typo.
- OCR bergantung kualitas gambar/scan. Belum ada preprocessing gambar (binarisasi/deskew),
  OCR ulang crop kata yang mencurigakan, maupun `--user-words` Tesseract.
- Kosakata bahasa Inggris masih dideteksi lewat heuristik akhiran, belum lewat wordlist
  bahasa Inggris.
