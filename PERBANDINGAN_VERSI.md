# Perbandingan versi typo checker: V2.7.2, V2.8, dan V3.0

Dokumen ini membandingkan typo checker sebelum pengembangan dua fase dengan hasil kedua fasenya. Disusun 20 Desember 2026.

| | Versi | Isi |
|---|---|---|
| Sebelum | V2.7.2 (19 November 2026) | Kamus KBBI, leksikon peraturan, dan n-gram |
| Fase 1 | V2.8 (15 Desember 2026) | Pencarian saran yang cepat, OCR paralel, dokumen pra-1972 |
| Fase 2 | V3.0 (20 Desember 2026) | Pemeriksa konteks dengan Gemini |

## Ringkasan

- **Fase 1 menemukan lebih banyak typo dan jauh lebih cepat untuk dokumen hasil scan.** Typo sintetis yang terdeteksi naik dari 88,1% menjadi 92,5%, dan pemeriksaan UU 3/2022 turun dari ±10 menjadi ±4,5 menit.
- **Fase 2 mengurangi tanda keliru.** Pada 77 dokumen uji, tanda yang memang typo naik dari 68,4% menjadi 96,1%. Verifikator memeriksa 325 tanda, sebelumnya 462, dan 98,7% typo tetap terlihat.
- **Kemampuan menemukan typo baru dari konteks belum terbukti kuat.** Pada dokumen uji, 2 dari 4 tanda tambahan memang typo, di bawah target 70%.
- **V3.0 mengirim potongan kalimat ke Google.** Fitur ini harus dimatikan untuk rancangan yang belum terbit.

## Hasil pengukuran

### Kemampuan menemukan typo

Diukur dengan typo buatan yang disisipkan ke teks peraturan, tanpa pemeriksa konteks.

| Ukuran | V2.7.2 | V2.8 | V3.0 |
|---|---|---|---|
| Typo terdeteksi (4.000 butir) | 88,1% | 92,5% | 92,5% |
| Khusus dokumen pra-1972 yang diketik ulang dengan EYD | 56,8% | 95,6% | 95,6% |
| Typo yang kebetulan sama dengan kata KBBI langka (`berlau`) | 0% | 27,0% | 27,0% |
| Saran perbaikan tepat | 97,7% | 97,6% | 97,6% |
| Tanda di teks bersih, per 1.000 kata | 1,12 | 1,17 | 1,17 |

### Ketepatan tanda

Diukur pada 77 dokumen uji, untuk tanda kategori typo, spasi, dan kata sah. Butir yang tidak bisa dipastikan tidak dihitung dalam persentase.

| Ukuran | V2.8 | V3.0 |
|---|---|---|
| Tanda yang tampil | 462 | 325 |
| Memang typo | 299 | 297 |
| Tanda keliru | 138 | 12 |
| Tidak bisa dipastikan | 25 | 16 |
| **Tanda yang memang typo** | **68,4%** | **96,1%** |

V2.7.2 tidak diukur dengan cara ini, karena data acuannya disusun dari tanda V2.8. Jumlah tandanya hampir sama: 906 di 226 dokumen, dibanding 911 di V2.8.

Penurunan tanda keliru di V3.0 berasal dari dua hal:

1. **Pemeriksa konteks** menyaring 100 dari 138 tanda keliru.
2. **Aturan baru untuk tanda hubung sebelum huruf kapital** menghapus 28 tanda "pasca-Krisis" lain, semuanya dari satu Permenkes. Tanpa aturan ini, ketepatannya 88,1%.

### Target Fase 2

| Target pada dokumen uji | Batas | Hasil | Status |
|---|---|---|---|
| Typo tetap terlihat | ≥ 97% | 98,7% (295/299) | Tercapai |
| Tanda keliru tersaring | ≥ 60% | 72,5% (100/138) | Tercapai |
| Typo sintetis yang terdeteksi tidak turun | ≥ 92,5% | 92,5% | Tercapai |
| Tanda tambahan memang typo | ≥ 70% | 50% (2/4) | Belum tercapai |

Contoh untuk target terakhir hanya empat, jadi angkanya belum bisa diandalkan. Pengujian lain memberi gambaran lebih baik: dari 38 typo buatan yang dilewati V2.8, Gemini mengenali 37. Dengan ambang yang dipakai sekarang, 25 di antaranya yang dikirim untuk dinilai. Fitur ini tetap diaktifkan atas keputusan pemilik proyek, dan tandanya selalu berstatus "perlu dicek".

### Waktu pemeriksaan

| Dokumen | V2.7.2 | V2.8 | V3.0 |
|---|---|---|---|
| UU 3/2022, 160 halaman (130 scan) | ±10 menit | ±4,5 menit | ±5 menit |
| Permenkum 7/2025, teks asli | tidak diukur | 14 detik | 15 detik |

Angka V3.0 diukur lewat halaman web di laptop, termasuk unggah dan menyiapkan tampilan. Kolom V2.8 untuk Permenkum adalah V3.0 dengan pemeriksa konteks dimatikan. Bila layanan Gemini lambat, tambahan waktunya dibatasi 60 detik per dokumen, atau per bagian untuk dokumen besar yang dibagi.

## Perbedaan fitur

| Fitur | V2.7.2 | V2.8 | V3.0 |
|---|---|---|---|
| Typo yang bukan kata KBBI | Ada | Lebih lengkap | Sama |
| Typo berupa kata sah (`kepala` → *kepada*) | Dua kata tetangga (n-gram) | Sama | Ditambah penilaian satu kalimat |
| Dokumen pra-1972 ber-EYD | Aturan dibatasi | Diperiksa penuh | Sama |
| Ejaan lama (`fihak`, `anggauta`) | Sebagian ditandai typo | Hanya dicatat di CSV | Sama |
| OCR beberapa halaman sekaligus | Tidak | Ya | Ya |
| `pasca-Krisis`, `antar-Desa` | Ditandai | Ditandai | Dianggap benar |
| Alasan pada tanda | Terbatas | Terbatas | Ada untuk tanda yang dinilai Gemini |
| Data keluar dari server | Tidak | Tidak | Hanya potongan kalimat yang dicurigai, bisa dimatikan |

## Contoh perubahan di V3.0

| Teks dokumen | V2.8 | V3.0 |
|---|---|---|
| **data** dukung kertas kerja | `data` ditandai, saran *daya* | Disaring |
| **nota** kesepahaman | `nota` ditandai, saran *kota* | Disaring |
| Lain dari pada itu **sering** dengan keluarnya peraturan (UU 2/1960) | Terlewat | Ditemukan, saran *seiring* |
| penanaman bahan **makan** (UU 2/1960) | Terlewat | Ditemukan, saran *makanan* |
| **sarana** lain yang mempunyai keahlian di bidang hukum (UU 14/1985) | Terlewat | Ditemukan, saran *sarjana* |
| menyediakan pelayanan **ulang** | Tidak ditandai | Keliru ditandai, saran *uang* |
| harga **perolahan** | Ditandai, saran *perolehan* | Keliru disaring |

## Batasan

- **Data acuan dilabeli AI, bukan manusia.** Dua pelabel AI (Claude) bekerja terpisah dan sepakat pada 93,9% dari 1.307 butir. Kesalahan yang dilakukan keduanya tidak terlihat dari angka ini. Penilainya (Gemini) berbeda dari pelabelnya.
- **Angka 96,1% sedikit optimistis**, karena aturan "pasca-Krisis" dibuat setelah dokumen uji dilihat.
- **Halaman hasil scan tidak mendapat manfaat Fase 2.** Hanya halaman teks asli berbahasa Indonesia yang dinilai.
- **Typo bisa ikut tersaring**: 4 dari 299 pada dokumen uji. Karena itu tanda yang disaring tetap bisa dibuka dan tetap ada di CSV.
- **Bergantung pada layanan gratis Google.** Kuotanya terbatas dan layanannya bisa penuh. Saat itu hasilnya kembali seperti tanpa pemeriksa konteks, disertai pemberitahuan.
- **Privasi.** Pada tingkat gratis, Google memakai isi permintaan untuk pengembangan produk. Tingkat berbayar tidak, dan bisa dipakai tanpa mengubah kode.

## Mengulang pengukuran

Perintahnya ada di `README.md` bagian 11 (Fase 1) dan bagian 12 (Fase 2). Label acuan ada di `eval/context/labels.csv`.
