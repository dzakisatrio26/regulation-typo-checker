# Eksperimen: typo berupa kata sah (pasal → pasar)

Typo yang kebetulan menghasilkan kata sah (`kepala` untuk *kepada*, `mengenal` untuk
*mengenai*, `uang` untuk *yang*) lolos dari pemeriksaan kamus, sehingga sebelum eksperimen ini
**0% terdeteksi**. Eksperimen ini membandingkan tiga cara mendeteksinya, sebagai dasar
keputusan apakah IndoBERT layak dipasang.

> **V2.7:** metode trigram sudah dipasang di detektor sebagai kategori `REAL_WORD`. Model
> ringkasnya ada di `dictionary/` (`build_ngrams.py --export`), dan kalibrasinya memakai
> `run.py --compact`. Perubahan dibanding eksperimen di bawah: daftar pengecualian
> (`dictionary/realword_exclude.txt`, dipilih dengan `selfflag.py`), pasangan satu arah untuk
> typo yang ter-copy-paste, dan aturan kolokasi dokumen. Lihat README utama, bagian
> "10. Typo berupa kata sah". Angka di bawah adalah hasil eksperimen awal (V2.5).

## Cara mengulang

```powershell
# 1-2. confusion set + n-gram korpus (±3 menit, 8 proses; sampel eval dikecualikan)
.\.venv\Scripts\python eval\realword\build_ngrams.py --exclude eval\sample_v2.txt
# 3. benchmark sintetis dari dokumen hold-out (seed tetap)
.\.venv\Scripts\python eval\realword\make_benchmark.py --sample eval\sample_v2.txt --negatives 20000
# 4. pilih butir untuk IndoBERT, lalu skor IndoBERT (venv terpisah: PyTorch CPU + transformers)
.\.venv\Scripts\python eval\realword\run.py --write-bert-ids
tmp\bertvenv\Scripts\python eval\realword\bert_score.py
# 5. bandingkan
.\.venv\Scripts\python eval\realword\run.py
```

Data dan model disimpan di `tmp/realword/` dan `tmp/models/`, dan tidak dikomit.

## Data

- **Confusion set:** 725 pasangan kata (912 kata). Keduanya valid di dictionary, muncul di
  ≥50 dokumen korpus, dan berjarak satu huruf. Contoh: `jatuh/jauh`, `memadai/memakai`,
  `dikenai/dikenal`, `pengajuan/pengakuan`, `olah/oleh`, `kepala/kepada`.
- **N-gram korpus:** 5.907 PDF UU/PP/Perpres, halaman native, sampel eval tidak ikut. Isinya
  3,7 juta kemunculan kata confusion set, 380 ribu bigram, dan 860 ribu trigram unik
  (`ngrams.pkl` 31 MB).
- **Benchmark:** 142 dokumen hold-out (`eval/sample_v2.txt`, 271.865 kata).
  - 1.000 posisi positif: kata ditukar ke pasangannya;
  - 20.000 posisi negatif: teks asli;
  - seed 20261030;
  - dokumen genap (split A) dipakai untuk menyetel threshold, dokumen ganjil (split B) untuk
    angka di bawah.
- **Kepadatan:** 386 dari setiap 1.000 kata termasuk confusion set. Akibatnya, alarm palsu
  1% per posisi sudah setara ±4 tanda palsu per 1.000 kata, sehingga metode apa pun harus
  sangat presisi.

## Metode

- **Trigram:** skor kata = log(c(kiri, kata, kanan) + 0,3 × perkiraan dua bigram). Kata
  ditandai kalau pasangan terbaik ≥ skor kata yang tampil + θ.
- **IndoBERT:** `indolem/indobert-base-uncased` (MIT), pseudo-log-likelihood masked LM
  dengan konteks ±12 kata.
  - `indobenchmark/indobert-base-p1` **tidak bisa dipakai**: checkpoint-nya tanpa head
    masked-LM (`cls.predictions.*` diinisialisasi acak), sehingga skornya acak.
    `bert_score.py` kini berhenti dengan pesan kalau head itu tidak ada.
- **Trigram + IndoBERT:** trigram dengan threshold longgar sebagai saringan (4–10% posisi
  lolos), lalu IndoBERT yang memutuskan.

## Hasil (split B: 521 positif, 10.590 negatif)

| Metode | Target alarm palsu / 1.000 kata | Recall | Saran koreksi tepat | Alarm palsu aktual |
|---|---|---|---|---|
| Trigram | 2 | 88,9% | 99,6% | 2,22 |
| IndoBERT saja | 2 | 83,9% | 98,4% | 2,36 * |
| Trigram + IndoBERT | 2 | 93,5% | 98,2% | 1,57 |
| Trigram | 0,5 | 79,8% | 99,8% | 0,44 |
| IndoBERT saja | 0,5 | 73,7% | 98,2% | 1,45 * |
| Trigram + IndoBERT | 0,5 | 86,8% | 99,3% | 0,62 |
| Trigram | 0,1 | 72,4% | 100% | 0,15 |
| IndoBERT saja | 0,1 | 50,7% | 98,5% | 0,00 * |
| Trigram + IndoBERT | 0,1 | 75,4% | 99,7% | 0,04 |

\* IndoBERT saja hanya dinilai pada 2.128 negatif acak di split B, sehingga estimasi alarm
palsunya lebih kasar.

**Biaya:**

| | Trigram | Trigram + IndoBERT |
|---|---|---|
| Data / dependensi | `ngrams.pkl` 31 MB, tanpa library baru | PyTorch CPU ±0,9 GB + model ±0,45 GB |
| Waktu | hampir nol | ±0,17 dtk per kandidat (8 thread CPU) ≈ 3 dtk per 1.000 kata, ditambah memuat model |
| Vercel | muat | tidak muat (batas bundle 250 MB) |

## Contoh (trigram, target 0,5)

- **Tertangkap:** `[kepala→kepada] sebagai hasil penyesuaian`, `lebih lanjut [mengenal→mengenai]
  pengawasan`, `belanja desa [uang→yang] diatur`, `kurikulum satuan [penyidikan→pendidikan]`,
  `menjaga [sistim→sistem] tata air`.
- **Terlewat:** biasanya konteks nama tempat atau konteks yang jarang di korpus, misalnya
  `kabupaten kutai [timor→timur]`, `kabupaten kapuas [dulu→hulu]`, `pengadilan tinggi kupang
  [mulia→mulai]`.
- **Alarm palsu:** didominasi **pasangan varian ejaan** yang keduanya sah (`praktik→praktek`,
  `pemukiman→permukiman`, `pelindungan→perlindungan`, `fasilitas→fasilitasi`), serta kata yang
  sah di konteksnya (`pasar modern [pasar→dasar]`, `kesepakatan [adat→ayat]`). Kalau metode ini
  dipasang, pasangan varian ejaan harus dikeluarkan dari confusion set.

## Kesimpulan

1. **Trigram korpus sudah memberi lompatan terbesar:** dari 0% menjadi ±72–80% typo sintetis
   tertangkap, dengan 0,15–0,44 alarm palsu per 1.000 kata dan saran koreksi hampir selalu
   tepat. Biayanya hampir nol dan bisa jalan di Vercel.
2. **IndoBERT menambah sedikit, bukan lompatan:** +3 sampai +7 poin recall pada tingkat alarm
   palsu yang sama. Pada setelan paling ketat, alarm palsunya turun sekitar 4× (0,15 → 0,04
   per 1.000 kata). IndoBERT **saja** lebih buruk daripada trigram. Model umum (berita,
   Wikipedia) kalah dari statistik korpus peraturan itu sendiri.
3. **Rekomendasi:**
   - pasang trigram (tanpa pasangan varian ejaan) ke detektor sebagai kategori baru dengan
     status REVIEW dan threshold ketat;
   - IndoBERT cukup dijadikan opsi lokal (`--verify-bert`) kalau nanti alarm palsu trigram
     dianggap masih terlalu banyak.
4. **Batasan eksperimen:**
   - typo-nya sintetis (pertukaran satu huruf menuju kata sah), sehingga distribusi kesalahan
     nyata di dokumen bisa berbeda;
   - gold set (`eval/gold.csv`) masih perlu dianotasi untuk mengukur dampaknya pada dokumen
     sungguhan.
