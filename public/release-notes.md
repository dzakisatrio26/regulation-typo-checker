# Catatan rilis Typo Checker PDF

<!--
Cara menambah rilis: tulis bagian baru di PALING ATAS dengan format yang sama.
  ## V<versi> | <tanggal> | <judul singkat>
  Satu paragraf ringkasan.
  ### Baru / Perbaikan / Perubahan / Batasan / Riset
  - poin
Halaman web membaca file ini apa adanya; **tebal** dan `kode` didukung.
-->

## V3.0 | 20 Desember 2026 | Pemeriksa konteks: tanda keliru jauh berkurang

Kalimat yang dicurigai kini dibaca ulang oleh **Gemini** sebelum hasilnya ditampilkan. Pada 77 dokumen uji, tanda yang memang salah ketik naik dari **68%** menjadi **96%** dari semua tanda yang tampil, dan 98,7% typo tetap terlihat.

### Baru
- **Periksa konteks (Gemini)**, kotak centang di halaman unggah. Tanda **perlu dicek** yang ternyata benar dalam kalimatnya disaring, misalnya `data dukung` (dulu disarankan *daya*) dan `nota kesepahaman` (dulu *kota*).
- Tanda yang disaring tidak hilang. Klik **Lihat yang disaring** di daftar temuan; di CSV barisnya tetap ada, dengan alasannya di kolom `detail` dan nilai `benar` di kolom `context_verdict`.
- **Typo baru dari konteks.** Kata sah yang salah tempat dan dulu terlewat kini bisa ditemukan, misalnya `«sering» dengan keluarnya peraturan` → *seiring*. Tandanya selalu **perlu dicek**, dengan keterangan *ditemukan dari konteks*.
- Tanda yang dipertahankan dilengkapi alasan singkat.

### Perbaikan
- `pasca-Krisis`, `antar-Desa`, dan sejenisnya (unsur terikat di depan huruf kapital) tidak lagi ditandai, karena tanda hubungnya memang benar.

### Batasan
- **Kalimat yang dicurigai dikirim ke Google.** Yang dikirim potongan ±40 kata di sekitar kata itu, tanpa nama berkas dan nama pengguna. Pada tingkat gratis, Google boleh memakainya untuk pengembangan produk. **Matikan centangnya untuk rancangan yang belum terbit.**
- Hanya halaman teks asli berbahasa Indonesia yang dinilai. Hasil OCR, ejaan lama, dan metadata tidak ikut dinilai.
- Tanda **kuat** (HIGH) tidak pernah disaring, hanya diberi keterangan *mungkin benar*.
- Kalau layanan penuh atau kuotanya habis, tanda tampil seperti V2.8 dan ada pemberitahuannya.
- Penilaiannya bisa keliru. Pada dokumen uji, 4 dari 299 typo ikut tersaring.

## V2.8 | 15 Desember 2026 | Dokumen scan lebih cepat, typo yang terlewat berkurang

Dokumen hasil scan selesai lebih dari dua kali lebih cepat. Pada uji 4.000 typo sintetis, typo yang terdeteksi naik dari **88%** menjadi **92%**.

### Baru
- **OCR beberapa halaman sekaligus.** UU 3/2022 (130 halaman scan) turun dari ±10 menit menjadi ±4,5 menit, dengan hasil baca yang sama persis. Dokumen scan besar yang dibagi menjadi beberapa bagian tidak lagi di-OCR dua kali.
- **Dokumen sebelum 1972 yang sudah diketik ulang dengan EYD** kini diperiksa seperti dokumen modern. Typo yang terdeteksi di dokumen ini naik dari 57% menjadi 96%, misalnya `pejanjian`, `Meneri`, dan `yag`.
- Salah ketik yang kebetulan sama dengan kata KBBI yang sangat jarang (`berlau` untuk *berlaku*, `entang` untuk *tentang*) kini ditandai **perlu dicek** di UU, PP, dan Perpres.

### Perbaikan
- Pemeriksaan kata 2 kali lebih cepat, dan sarannya mengutamakan kata yang lazim di peraturan: `myasarakat` kini disarankan *masyarakat*, bukan *masarakat*.
- Ejaan lama tidak baku (`fihak`, `anggauta`, `fungsionil`) tidak lagi ditandai sebagai typo, hanya dicatat di CSV.
- `masing-` di ujung baris dan `kerja samanya` tidak lagi ditandai.

### Batasan
- Salah ketik yang menjadi kata KBBI langka berhuruf 3–4 (`drai`, `dsn`) sebagian besar masih lolos. Di Permen aturan ini dimatikan, karena banyak kata sah yang tidak dikenal leksikon peraturan.

## V2.7.2 | 19 November 2026 | Satu web dengan Perapih Tabel, mode terang & gelap

Typo Checker kini satu web dengan **Perapih Tabel PDF**, dan bisa dipakai dalam mode terang maupun gelap. Pemeriksaan typo tidak berubah.

### Perubahan
- Halaman awal web kini menampilkan pilihan alat: **Typo Checker** atau **Perapih Tabel**.
- Bilah di atas setiap halaman dipakai untuk berpindah alat. Typo Checker kini ada di alamat `typo.html`.
- **Mode terang & gelap.** Tombol bulan/matahari di kanan atas mengganti mode, dan pilihannya berlaku di semua alat.
  - Bawaannya mengikuti pengaturan Windows.
  - Warna mode terang diselaraskan dengan Perapih Tabel; mode gelap tetap seperti sebelumnya.

## V2.7.1 | 13 November 2026 | Keterangan untuk dokumen hasil scan tanpa teks

Dokumen hasil scan yang tidak menyimpan teks sama sekali kini diberi keterangan yang jelas, tidak lagi sepuluh label "tidak ditemukan".

### Perbaikan
- Kalau semua halaman berupa gambar tanpa teks (misalnya UU 6/1997), PDF hasil hanya menampilkan **satu** label: *hasil scan tanpa teks; perlu OCR*. Dokumen ini juga dihitung satu isu metadata.
- Peringatan di halaman web menyarankan menjalankan OCR lebih dulu (misalnya di Adobe Acrobat: Scan & OCR > Recognize Text, lalu simpan), kemudian mengunggah ulang file hasilnya.
- Metadata yang tidak ditemukan karena halamannya berupa gambar kini dijelaskan juga pada dokumen berbahasa Indonesia, tidak hanya pada terjemahan berbahasa Inggris.
- Perbaikan error pada mode `--verbose` sejak V2.7.

### Catatan
- Teks hasil scan yang bisa diblok di Adobe Acrobat belum tentu tersimpan di file. Sebagian besar dokumen scan di JDIH memang menyimpan teks hasil OCR yang tak terlihat, tetapi pada scan murni Acrobat menjalankan OCR sendiri di memori. Teks itu tidak ikut terkirim ke pemeriksa kecuali file disimpan ulang setelah OCR.

## V2.7 | 12 November 2026 | Typo yang berupa kata sah

Salah ketik yang kebetulan menjadi kata lain yang sah, seperti `kepala` untuk *kepada*, `uang` untuk *yang*, atau `mengenal` untuk *mengenai*, kini bisa ditemukan dari konteks kalimatnya. Kategorinya baru, **Kata sah, cek konteks**, dengan warna biru keunguan.

### Baru
- Setiap kata dibandingkan dengan pasangannya yang hanya berselisih satu huruf, menurut kebiasaan penulisan di ±5.900 UU, PP, dan Perpres. Contoh: `belanja desa uang diatur` → *yang*, `berlaku surat sejak` → *surut*.
- Typo yang tersalin di banyak dokumen dan dulu dianggap sah kini juga diperiksa, misalnya `kemanan` (*keamanan*), `menganggu` (*mengganggu*), dan `bersangkuan` (*bersangkutan*).
- Pada uji 1.000 typo sintetis, 78% tertangkap, dan 99% sarannya tepat.

### Batasan
- Temuan kategori ini selalu **perlu dicek**. Typo semacam ini jarang di dokumen yang sudah terbit, sehingga sebagian besar tanda berupa kata yang memang benar tetapi jarang dipakai dalam konteks itu (sekitar 1 tanda per 3.000 kata).
- Varian ejaan (`ijin/izin`, `obyek/objek`) dan pasangan yang sama-sama lazim (`ditetapkan/diterapkan`, `pejabat/penjabat`) tidak diperiksa.
- Halaman hasil scan, halaman berbahasa Inggris, dan dokumen berejaan lama dilewati.

## V2.6 | 12 November 2026 | Typo satu huruf yang terlewat

Typo satu huruf yang dulu sering lolos kini tertangkap. Pada uji 4.000 typo sintetis di 142 dokumen, typo yang terdeteksi naik dari **60%** menjadi **88%**, dan untuk salah ketik satu huruf (`dengsn`) dari 31% menjadi 83%.

### Baru
- Salah ketik pada kata 5–8 huruf (`dengsn`, `bebetapa`, `adlaah`) kini ditandai **REVIEW**. Sebelumnya skor kemiripannya selalu di bawah ambang.
- Typo pada kata berimbuhan (`dilakukn`, `diteetapkan`) mendapat saran yang tepat. Daftar saran kini memuat bentuk berimbuhan yang sering dipakai di korpus peraturan, tidak hanya kata dasar KBBI.
- Kata pendek 3–4 huruf juga diperiksa (`yng`, `untk`, `Pasl`, `Dcsa`).
- Kata yang hanya "lolos" karena pemotongan imbuhan, tetapi tidak pernah dipakai di korpus, kini ditandai (`memberikn`, `seperi`, `transpotasi`, `dangan`).
- Typo pada judul berhuruf kapital (`TENTNG`) tidak lagi dianggap singkatan.

### Perbaikan
- Pada 142 dokumen uji, ditemukan 49 typo asli yang sebelumnya terlewat, seperti `sepenuhnha`, `NOMNOR`, `dindangkannya`, `pejaknya`, `barnag`, dan `kegaitan`. Tambahannya kecil, sekitar 1 tanda per 5.000 kata, dan tidak ada temuan lama yang hilang.
- `kegunaanya` dan `keanggotaanya` kini ditandai **HIGH**.

### Batasan
- Aturan baru tidak berlaku untuk dokumen berejaan lama, halaman hasil OCR, nama tempat, dan istilah asing. Ejaan lama yang tidak baku di dokumen modern (`fihak`, `anggauta`) bisa ikut ditandai REVIEW.
- Typo yang kebetulan menjadi kata sah (`pasar` untuk *pasal*) belum ditangani.

## V2.5 | 6 November 2026 | Metadata dokumen berbahasa Inggris

Terjemahan resmi UU berbahasa Inggris kini juga diperiksa metadatanya, dengan tab dan penandaan yang sama seperti dokumen Indonesia.

### Baru
- Metadata terjemahan dideteksi dan ditandai di PDF:
  - judul, jenis, nomor, tahun, dan tentang (`LAW OF THE REPUBLIC OF INDONESIA / NUMBER 1 OF 1979 / ON ...`);
  - tempat, tanggal, dan pejabat penetapan (`Enacted in Jakarta`, juga `Issued in Jakarta`);
  - tempat, tanggal, dan pejabat pengundangan (`Promulgated in Jakarta`);
  - nomor Lembaran Negara (`STATE GAZETTE ...`) dan Tambahan Lembaran Negara (`SUPPLEMENT TO THE STATE GAZETTE ...`).
- Cek konsistensi: judul Penjelasan/Lampiran dibanding judul, tahun penetapan, urutan tanggal, tahun Lembaran Negara, serta **nama file dibanding judul**. Contohnya file `uu-no-15-tahun-2011_terjemah.pdf` ternyata berisi UU 15/2019.
- Teks rusak pada stempel hasil scan tetap terbaca (`14 January 2OA4` menjadi 2004-01-14, `Jaka-rta` menjadi Jakarta).

### Perbaikan
- Pembacaan ulang OCR kini menilai halaman terjemahan dengan kamus Inggris juga, tidak hanya kamus Indonesia.

### Batasan
- Pada 13 dari 22 terjemahan, halaman tanda tangan berupa gambar, sehingga butuh OCR. Di server tanpa OCR, field-nya dilaporkan tidak ditemukan beserta nomor halaman gambarnya.

## V2.4 | 2 November 2026 | Catatan rilis di halaman web

Riwayat pengembangan kini bisa dibaca langsung dari halaman web, dari versi paling awal sampai yang terbaru.

### Baru
- Tombol **Catatan rilis** di halaman unggah dan di toolbar hasil pemeriksaan.
- Urutan bisa dipilih (terbaru dulu atau terlama dulu), dan setiap versi bisa dibuka langsung dari daftar versi.
- Tanda **baru** pada tombol kalau ada versi yang belum Anda baca sejak kunjungan terakhir.

## V2.3 | 30 Oktober 2026 | Dokumen berbahasa Inggris

Terjemahan resmi UU berbahasa Inggris kini diperiksa dengan kamus bahasa Inggris, tidak lagi dengan kamus Indonesia.

### Baru
- Bahasa dikenali **per halaman**, jadi lampiran berbahasa Inggris di dokumen Indonesia (mis. naskah perjanjian) juga ikut diperiksa dengan kamus Inggris. Dari 22 terjemahan UU, semua halamannya dikenali sebagai bahasa Inggris. Dari 2.400 halaman dokumen Indonesia, hanya satu halaman lampiran berbahasa Inggris yang ikut dikenali.
- Typo bahasa Inggris (`goverment`, `repeteadly`, `preceeding`), spasi hilang (`apartmentsbetween`, `istransferred`), dan kata yang tertulis dua kali (`the the`).
- Kategori baru **Belum diterjemahkan**: kata bahasa Indonesia umum yang tertinggal di teks berbahasa Inggris.
- Istilah hukum Inggris (`hereinafter`, `arbitral`), istilah Belanda/Latin (`staatsblad`, `mutatis mutandis`), serta nama dan istilah Indonesia yang memang dipertahankan (`adat`, `ulayat`, `rupiah`) tidak ditandai sebagai typo.
- Toolbar menampilkan bahasa dokumen ("Bahasa Inggris").

### Batasan
- Metadata (judul, penetapan, pengundangan) belum dideteksi untuk dokumen berbahasa Inggris.

### Riset
- Uji coba deteksi typo yang kebetulan menjadi kata lain yang sah (`kepala` untuk *kepada*, `mengenal` untuk *mengenai*). Statistik dari ribuan peraturan menangkap ±80% typo uji dengan sedikit tanda palsu. Model bahasa IndoBERT hanya menambah 3–7 poin dengan biaya besar (±1,3 GB, tidak bisa jalan di server web). Fitur ini **belum dipasang**; menunggu keputusan.

## V2.2 | 30 Oktober 2026 | File besar

PDF di atas batas server (3 MB) tidak lagi ditolak.

### Baru
- File besar dikompres di browser: gambar, logo, tanda tangan hasil scan, peta, dan aset visual lain dihapus dari salinan yang dikirim ke server. Sebelum proses dimulai, muncul **konfirmasi** yang menjelaskan apa yang dihapus beserta perkiraan ukurannya.
- Preview dan PDF yang diunduh tetap memakai **dokumen asli** dengan kualitas penuh, karena tanda hasil pemeriksaan ditempelkan kembali ke dokumen asli.
- Dokumen sangat besar (mis. UU 6/2023, 81 MB, 1.127 halaman) otomatis dibagi menjadi beberapa bagian, lalu hasilnya digabung. Dokumen hasil scan yang dibagi diperiksa dua tahap, sehingga salah baca OCR yang tampil sebagai temuan tetap sedikit (48, setara pemeriksaan utuh).

### Perbaikan
- Saran koreksi kini selalu sama untuk dokumen yang sama. Sebelumnya, saran untuk kata yang skornya seri bisa berbeda antar pemeriksaan.

### Batasan
- Teks di dalam gambar tidak diperiksa pada file yang dikompres.
- Pada dokumen yang dibagi, sebagian cek konsistensi metadata lintas bagian tidak berjalan.

## V2.1 | 29 Oktober 2026 | Progress dan peringatan dokumen scan

### Baru
- **Progress bar** selama pemeriksaan: persentase unggahan, lalu tahap per halaman ("Membaca halaman 12 dari 40", "OCR halaman 3 dari 8", "Memeriksa kata"), lengkap dengan waktu berjalan.
- **Konfirmasi dokumen hasil scan.** Kalau ≥20% halaman berupa scan, muncul peringatan bahwa hasil OCR jauh kurang akurat dibanding PDF berteks asli, beserta perkiraan lama pemeriksaan.

## V2.0 | 28 Oktober 2026 | Akurasi meningkat dan tampilan baru

Pada 142 dokumen uji, jumlah tanda turun **50%** (1.854 → 926), sementara jenis kesalahan yang terdeteksi justru bertambah.

### Baru
- **Tampilan hasil baru:** PDF hasil pemeriksaan langsung tampil sebagai preview. Daftar temuan ada di sidebar yang bisa disembunyikan, dan mengklik temuan langsung melompat ke posisinya di dokumen. Tab terpisah untuk metadata menaruh isu di urutan teratas.
- **Kesalahan spasi** yang hanya terlihat dari dua kata berdampingan: `di maksud` (seharusnya *dimaksud*), `didalam` (seharusnya *di dalam*), `masing masing` (seharusnya *masing-masing*), dan kata yang tertulis dua kali (`dan dan`).
- **Typo kata umum yang dulu tersembunyi** kini tampil, mis. `dnegan`, `Thaun`, `Mahkamah Agang`.
- **Pembacaan ulang dokumen scan.** Teks OCR bawaan JDIH pada PDF scan dibaca ulang. Kata rusak turun dari 2,4% menjadi 1,0%, dan metadata dokumen scan ikut lebih lengkap.

### Perbaikan
- Kosakata dari ±4.800 peraturan dipakai sebagai acuan, sehingga istilah sah di luar KBBI (`royong`, `satyalancana`, `habibie`) tidak lagi ditandai.
- Kata bahasa Inggris dikenali lewat kamus Inggris. Sebelumnya ditebak dari akhiran kata, dan typo seperti `banyal` atau `tangal` ikut terlewat.
- Nama tempat dan orang dikenali dari daftar wilayah Kemendagri, kata penanda (Kabupaten, Sungai, ...), dan nama penandatangan. Typo di dalam nama (`Kotamadya Daserah`) tetap ditandai.
- Dokumen berejaan lama dikenali dari isinya, bukan hanya tahunnya. Ejaan lama yang memang asli dari zamannya tidak lagi memenuhi halaman dengan tanda oranye; ejaan serapan Belanda (`legislatief`, `personeel`) juga dikenali.
- Istilah asing cukup ditandai sekali per dokumen. Kata di dalam kalimat berbahasa Inggris hanya dicatat di CSV.

## V1.2 | 28 Oktober 2026 | Deteksi metadata peraturan

### Baru
- Metadata dideteksi dan ditandai kotak berwarna dengan keterangan:
  - judul, jenis, nomor, tahun, dan tentang;
  - tempat, tanggal, dan pejabat penetapan;
  - tanggal dan pejabat pengundangan;
  - nomor Lembaran Negara dan Tambahan Lembaran Negara.
- **Cek konsistensi metadata**, mis. judul Penjelasan UU 4/1955 tertulis "Tahun **1995**", tahun Lembaran Negara yang berbeda dengan tanggal pengundangan, atau tanggal pengundangan yang lebih awal dari penetapan.
- Laporan `_metadata.csv` dan tabel metadata di halaman web.

### Perbaikan
- Keterangan metadata kini muncul saat kursor diarahkan atau diklik.
- Judul dengan format tak biasa (mis. "UNDANG-UNDANG 1946 NOMOR 15"), watermark diagonal, dan blok tanda tangan tanpa "ttd." kini terbaca. Pada sampel 240 UU, metadata wajib terbaca lengkap pada 225 dokumen.

## V1.1 | 28 Oktober 2026 | Istilah hukum dan istilah asing

### Perbaikan
- Istilah hukum serapan yang sah tetapi tidak ada di KBBI (`minuta`, `ajudikasi`, `subrogasi`, `konsideran`, `pledoi`) tidak lagi ditandai.
- Istilah Latin/Belanda/Inggris (`petita`, `specialis`, `waarmerking`) ditandai sebagai **istilah asing**, bukan typo. Kata yang ditulis miring atau berada di frasa asing juga dikenali.
- Kata yang terpenggal di akhir baris (`sebagai-` + `mana`) ditandai dengan saran yang tepat. Kata ulang (`masing-masing`) tidak ditandai.

## V1.0 | 27 Oktober 2026 | Pemeriksaan lengkap pertama

Versi pertama yang bisa dipakai lewat halaman web.

### Baru
- **Halaman web** untuk mengunggah PDF dan mengunduh hasil (PDF bertanda dan CSV).
- **OCR** untuk halaman hasil scan tanpa teks. Salah baca OCR dipisahkan dari typo dokumen.
- **Warna per kategori:**
  - typo kuat (merah) dan perlu dicek (kuning);
  - ejaan lama (oranye) dan istilah asing (biru);
  - spasi/tanda hubung (merah muda), teks rusak (cyan), dan OCR (ungu).
- **Catatan di sisi kanan halaman** untuk setiap tanda, serta keterangan lengkap saat kursor diarahkan.
- **Teks rusak** dikenali dan diperbaiki otomatis (mis. `UndangÄundang`).
- **Laporan ringkas per pola** (`_summary.csv`): kata yang sama cukup dinilai sekali.

### Perbaikan
- Batas kemiripan dikalibrasi ulang dari dokumen nyata, sehingga kandidat palsu pada dokumen modern turun dari 26 menjadi ±4 tanpa kehilangan typo asli.
- Kata berimbuhan (`dipertanggungjawabkan`), kata ulang, dan kata yang terpotong di akhir baris tidak lagi ditandai.
- Kandidat yang sarannya tidak didukung isi dokumen (umumnya nama atau istilah asing) hanya dicatat di CSV.

## V0 | 8 Oktober 2026 | Spesifikasi dan prototipe

Rancangan dasar typo checker untuk dokumen peraturan berbahasa Indonesia.

### Baru
- Pemeriksaan kata terhadap kamus KBBI (74.536 kata) ditambah pencocokan kemiripan untuk menemukan typo "jelas" seperti `Indonsia` → *Indonesia*.
- Kata berimbuhan dikenali lewat stemming bahasa Indonesia.
- Lokasi typo ditandai langsung di PDF (merah = kuat, kuning = perlu dicek), dan laporannya diekspor ke CSV.
- Satu folder PDF bisa diperiksa sekaligus.

### Batasan
- Belum mendukung PDF hasil scan, kesalahan yang bergantung konteks kalimat, maupun tata bahasa.
