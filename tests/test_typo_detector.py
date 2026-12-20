"""
Regression test dari capture false detection di img_sample_test/ plus typo
asli yang harus tetap terdeteksi. Jalankan dari folder typo_detector:

    .\\.venv\\Scripts\\python -m unittest discover -s tests -v
"""

import importlib.util
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("typo_detector", ROOT / "typoDetectorV0.0.py")
td = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(td)


def _word(text, block=1, line=1, word=0, **extra):
    return {"text": text, "bbox": (0, 0, 10, 10), "block": block, "line": line, "word": word, **extra}


class TypoDetectorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dictionary = ROOT / "dictionary"
        cls.dict_set, cls.dict_list, cls.categories = td.load_dictionary_with_categories(
            dictionary / "kbbi.csv", dictionary / "legal_terms.txt", dictionary
        )
        cls.stemmer = td.KbbiStemmer(cls.dict_set)

    def classify(self, raw_word, **kwargs):
        return td.classify_word(raw_word, self.dict_set, self.dict_list, self.stemmer, self.categories, **kwargs)

    # --- false detection dari capture ---

    def test_kata_berimbuhan_gabungan_valid(self):  # uu_10_2010
        for word in ("dipertanggungjawabkan", "dipertanggungjawabkan;", "ditandatangani", "dilipatgandakan"):
            self.assertIsNone(self.classify(word), word)

    def test_kata_ulang_berimbuhan_valid(self):  # uu_10_94, uu_18_46
        for word in ("setinggi-tingginya", "selambat-lambatnya", "sebanyak-banyaknya"):
            self.assertIsNone(self.classify(word), word)

    def test_varian_tanda_hubung_valid(self):
        for word in ("Undang–Undang", "masing--masing", "undang‑undang"):
            self.assertIsNone(self.classify(word), word)

    def test_unsur_terikat_serangkai_valid(self):
        self.assertIsNone(self.classify("antarjenis"))

    def test_rejoin_tanda_hubung_ganti_baris(self):  # uu_10_2010
        merged = td.rejoin_split_words(
            [_word("masing-", line=1), _word("masing", line=2)], self.dict_set, self.stemmer
        )
        self.assertEqual([w["text"] for w in merged], ["masing-masing"])

    def test_rejoin_tanda_hubung_baris_sama(self):  # uu_18_46: "masing- masing"
        merged = td.rejoin_split_words(
            [_word("masing-", word=0), _word("masing", word=1)], self.dict_set, self.stemmer
        )
        self.assertEqual([w["text"] for w in merged], ["masing-masing"])

    def test_rejoin_pemenggalan_suku_kata(self):
        merged = td.rejoin_split_words(
            [_word("pemerin-", line=1), _word("tahan", line=2)], self.dict_set, self.stemmer
        )
        self.assertEqual([w["text"] for w in merged], ["pemerintahan"])

    def test_rejoin_tidak_menggabung_dua_kata_sah(self):
        merged = td.rejoin_split_words(
            [_word("sumber", line=1), _word("daya", line=2)], self.dict_set, self.stemmer
        )
        self.assertEqual([w["text"] for w in merged], ["sumber", "daya"])

    def test_potongan_bertanda_hubung_bukan_istilah_asing(self):
        result = self.classify("masing-")
        self.assertTrue(result is None or result["category"] != "FOREIGN_TERM", result)

    def test_istilah_inggris_tetap_foreign(self):
        self.assertEqual(self.classify("Development")["category"], "FOREIGN_TERM")

    def test_encoding_artifact_dipelajari(self):  # uu_4_65
        tokens = ["UndangÄundang", "UNDANGÄUNDANG", "tiapÄtiap", "peraturanÄperaturan", "sebanyakÄbanyaknya"]
        pages = [(1, [_word(t, word=i) for i, t in enumerate(tokens)], "native")]
        fixes = td.learn_encoding_fixes(pages, self.dict_set, self.stemmer)
        self.assertEqual(fixes, {"ä": "-"})
        findings = td.apply_encoding_fixes(pages, fixes, "uu4-1955.pdf")
        # Setiap kata yang terdampak ditandai, bukan hanya kemunculan pertama.
        self.assertEqual([f.original_word for f in findings], tokens)
        self.assertEqual({f.category for f in findings}, {"ENCODING_ARTIFACT"})
        self.assertEqual(findings[2].suggestion, "tiap-tiap")
        for item in pages[0][1]:
            self.assertIsNone(self.classify(item["text"]), item["text"])
            self.assertIn("raw_text", item)

    def test_encoding_rusak_per_kata_tanpa_statistik_dokumen(self):  # kemunculan < ENCODING_MIN_TOKENS
        pages = [(1, [_word("buktiÄbukti"), _word("café", word=1)], "native")]
        fixes = td.learn_encoding_fixes(pages, self.dict_set, self.stemmer)
        self.assertEqual(fixes, {})
        findings = td.apply_encoding_fixes(pages, fixes, "x.pdf", self.dict_set, self.stemmer)
        self.assertEqual([(f.original_word, f.suggestion) for f in findings], [("buktiÄbukti", "bukti-bukti")])
        self.assertEqual(pages[0][1][1]["text"], "café")

    def test_huruf_non_ascii_sah_tidak_dianggap_encoding(self):
        pages = [(1, [_word(t) for t in ("café", "cafés", "résumé")], "native")]
        self.assertEqual(td.learn_encoding_fixes(pages, self.dict_set, self.stemmer), {})

    def test_kata_tergabung_tanpa_spasi(self):  # uu_3_2022 "LATAR BELAKANG"
        categories = {**self.categories, "document_vocabulary": {"latar", "belakang"}}
        result = td.classify_word("LATARBELAKANG", self.dict_set, self.dict_list, self.stemmer, categories)
        self.assertEqual(result["category"], "SPACING")
        self.assertEqual(result["suggestion"], "latar belakang")

    def test_pemecahan_spasi_butuh_kosakata_dokumen(self):  # regresi UU 10/1994
        vocabulary = {"latar", "belakang", "dikeluarkan", "atau", "indeks", "dril"}
        categories = {**self.categories, "document_vocabulary": vocabulary}
        for word, expect_spacing in (
            ("dikeluarkanatau", True),
            ("amortasi", False),
            ("indeksasi", False),
            ("drilling", False),
            ("operate", False),
        ):
            result = td.classify_word(word, self.dict_set, self.dict_list, self.stemmer, categories)
            is_spacing = result is not None and result["category"] == "SPACING"
            self.assertEqual(is_spacing, expect_spacing, (word, result))

    def test_prefiks_bertanda_hubung_tetap_terdeteksi(self):  # regresi UU 10/1994
        self.assertIsNotNone(self.classify("se-bagaimana"))

    def test_konfiks_tidak_meloloskan_typo(self):  # regresi UU 10/1994
        result = self.classify("pemakainan")
        self.assertEqual((result["status"], result["suggestion"]), ("HIGH", "pemakaian"))

    def test_label_margin_tidak_bertumpuk(self):
        tops = td._stack_note_tops([100, 101, 102, 790], note_height=20, page_height=800)
        for upper, lower in zip(tops, tops[1:]):
            self.assertGreaterEqual(lower - upper, 20)
        self.assertLessEqual(tops[-1] + 20, 800)

    def test_text_layer_ocr_tak_terlihat(self):  # pola UU 2023-2024: scan + lapisan OCR
        doc = td.fitz.open()
        doc.new_page().insert_text((72, 72), "Presiden Republik Indonesia")
        doc.new_page().insert_text((72, 72), "Fresiden Republik Tndonesia", render_mode=3)
        self.assertFalse(td.is_ocr_text_layer(doc[0]))
        self.assertTrue(td.is_ocr_text_layer(doc[1]))
        doc.close()

    def test_kandidat_dari_text_layer_ocr_bukan_typo(self):
        candidate = td.TypoCandidate("x.pdf", 1, "Tndonesia", "indonesia", 88.9, (0, 0, 1, 1), 1, 1, 0,
                                     "REVIEW", source="ocr_layer")
        td.classify_ocr_candidates([candidate])
        self.assertTrue(candidate.category.startswith("OCR_"))
        self.assertEqual(candidate.status, "INFO")

    def test_csv_tetap_ber_header_tanpa_kandidat(self):  # uu2-1955.pdf: 0 kandidat -> web gagal baca CSV
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            typos_path, summary_path = Path(tmp) / "typos.csv", Path(tmp) / "summary.csv"
            td.export_csv([], typos_path)
            td.export_summary_csv([], summary_path)
            for path in (typos_path, summary_path):
                df = td.pd.read_csv(path, encoding="utf-8-sig")
                self.assertEqual(len(df), 0)
                self.assertIn("original", df.columns)

    def test_garis_margin_mulai_dari_ujung_baris(self):
        row = [
            {"bbox": (10, 100, 50, 110)},
            {"bbox": (60, 100, 90, 110)},  # kata yang ditandai
            {"bbox": (100, 101, 300, 111)},  # ujung baris yang sama
            {"bbox": (10, 115, 400, 125)},  # baris berikutnya, tidak dihitung
        ]
        self.assertEqual(td._row_right_edge((60, 100, 90, 110), row), 300)

    # --- penyaringan TYPO REVIEW (dikalibrasi pada 184 kandidat dari 35 PDF UU) ---

    def _document_categories(self, *document_words):
        vocabulary = set(document_words)
        return {**self.categories, "document_vocabulary": vocabulary,
                "document_dictionary_words": sorted(vocabulary & self.dict_set)}

    def test_review_nama_diri_tidak_terkonfirmasi(self):  # UU 3/2022 "Kutai Kartanegara"
        # Tanpa leksikon korpus dan gazetteer: rantai kata kapital setelah "Kabupaten".
        categories = {**self._document_categories("kutai", "kartanegara", "kabupaten", "dan"),
                      "corpus": set(), "wilayah": set()}
        words = [_word(t, word=i) for i, t in enumerate(("Kabupaten", "Kutai", "Kartanegara", "dan"))]
        result = td.classify_word("Kartanegara", self.dict_set, self.dict_list, self.stemmer, categories, words, 2)
        self.assertEqual((result["category"], result["status"]), (td.PROPER_NAME_CATEGORY, "INFO"))
        candidate = td.TypoCandidate("x.pdf", 1, "Kartanegara", result["suggestion"], 90.9, (0, 0, 1, 1),
                                     1, 1, 2, result["status"], category=result["category"])
        self.assertFalse(td._is_highlighted(candidate, show_ocr_noise=False))
        # Dengan leksikon korpus V2 (muncul di banyak dokumen lintas tahun): valid.
        self.assertIsNone(self.classify("Kartanegara"))

    def test_review_typo_terkonfirmasi_dokumen(self):  # UU 10/1994 "dengann", UU 7/1999 "angaran"
        categories = self._document_categories("dengan", "anggaran", "rencana")
        for word, expected in (("dengann", "dengan"), ("angaran", "anggaran"), ("renana", "rencana")):
            result = td.classify_word(word, self.dict_set, self.dict_list, self.stemmer, categories)
            self.assertEqual((result["category"], result["status"], result["suggestion"]),
                             ("TYPO", "REVIEW", expected), word)

    def test_review_istilah_inggris_jadi_foreign(self):  # UU 10/1994 "pooling of interest"
        categories = self._document_categories("interes", "pooling", "of")
        words = [_word(t, word=i) for i, t in enumerate(("pooling", "of", 'interest").', "dalam"))]
        result = td.classify_word('interest").', self.dict_set, self.dict_list, self.stemmer, categories, words, 2)
        self.assertEqual((result["category"], result["status"]), ("FOREIGN_TERM", "INFO"))

    def test_review_italic_jadi_foreign(self):  # UU 10/2010 "Crude Price"
        categories = self._document_categories("cude")
        words = [_word("Indonesian"), _word("Crude", word=1, italic=True), _word("Price", word=2)]
        result = td.classify_word("Crude", self.dict_set, self.dict_list, self.stemmer, categories, words, 1)
        self.assertEqual(result["category"], "FOREIGN_TERM")

    def test_high_kata_asing_mirip_indonesia_jadi_foreign(self):  # UU 10/2010 "[Indonesian Crude Price"
        words = [_word(t, word=i) for i, t in enumerate(("dalam", "[Indonesian", "Crude", "Price"))]
        words[2]["italic"] = words[3]["italic"] = True
        result = td.classify_word("[Indonesian", self.dict_set, self.dict_list, self.stemmer,
                                  self._document_categories("indonesia"), words, 1)
        self.assertEqual((result["category"], result["status"]), ("FOREIGN_TERM", "INFO"))
        # tanpa konteks asing, typo HIGH tetap HIGH
        self.assertEqual(self.classify("Indonsia")["status"], "HIGH")

    def test_penanda_butir_miring_bukan_konteks_asing(self):  # uu45-2007 "tekonologi informasi; (iii)"
        words = [_word(t, word=i) for i, t in enumerate(("pemungutan", "berbasis", "tekonologi", "informasi;", "(iii)"))]
        words[4]["italic"] = True
        result = td.classify_word("tekonologi", self.dict_set, self.dict_list, self.stemmer,
                                  self._document_categories("teknologi"), words, 2)
        self.assertEqual((result["category"], result["status"], result["suggestion"]), ("TYPO", "HIGH", "teknologi"))

    def test_pemenggalan_kata_ditandai_review(self):  # "sebagai-" / "mana" -> konversi jadi "sebagai-mana"
        words = td.rejoin_split_words(
            [_word("sebagai-", line=1), _word("mana", line=2, bbox=(0, 20, 10, 30))], self.dict_set, self.stemmer
        )
        self.assertEqual(words[0]["hyphenation"], "sebagai-mana")
        candidates = td.process_page(None, 1, "x.pdf", self.dict_set, self.dict_list, self.stemmer, words,
                                     self.categories)
        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertEqual((candidate.original_word, candidate.suggestion, candidate.status, candidate.category),
                         ("sebagai-mana", "sebagaimana", "REVIEW", "TYPO"))
        self.assertEqual(len(candidate.bboxes), 2)  # highlight per potongan baris

    def test_tanda_hubung_diikuti_elipsis_bukan_pemenggalan(self):  # UU 13/2001 "Undang-" + "…"
        words = td.rejoin_split_words([_word("Undang-"), _word("…", word=1)], self.dict_set, self.stemmer)
        self.assertEqual([w["text"] for w in words], ["Undang-", "…"])

    def test_kata_ulang_terpotong_tidak_ditandai(self):  # "masing-" / "masing" tetap benar setelah konversi
        words = td.rejoin_split_words(
            [_word("masing-", line=1), _word("masing", line=2)], self.dict_set, self.stemmer
        )
        self.assertNotIn("hyphenation", words[0])
        self.assertEqual(
            td.process_page(None, 1, "x.pdf", self.dict_set, self.dict_list, self.stemmer, words, self.categories),
            [],
        )

    def test_review_konteks_kata_indonesia_bukan_inggris(self):  # "tanggal 1 Paril" pernah dianggap frasa Inggris
        words = [_word(t, word=i) for i, t in enumerate(("tanggal", "1", "Paril", "1999"))]
        self.assertFalse(td._has_foreign_context(words, 2, self.categories, self.dict_set, self.stemmer))

    def test_review_akronim_diabaikan(self):  # UU 10/2010 "(PIPPA)", "KUMKM)"
        categories = self._document_categories("pipa", "umkm")
        for word in ("(PIPPA)", "KUMKM)"):
            self.assertIsNone(td.classify_word(word, self.dict_set, self.dict_list, self.stemmer, categories), word)

    def test_review_huruf_beraksen(self):  # UU 10/1994 "bagìan"
        result = self.classify("bagìan")
        self.assertEqual((result["status"], result["suggestion"]), ("REVIEW", "bagian"))

    def test_kata_ulang_tanpa_tanda_hubung_dari_kosakata(self):  # UU 11/1994 "barangbarang"
        categories = self._document_categories("barang")
        result = td.classify_word("barangbarang", self.dict_set, self.dict_list, self.stemmer, categories)
        self.assertEqual((result["category"], result["suggestion"]), ("SPACING", "barang-barang"))

    def test_nama_title_case_tidak_dipecah(self):
        result = self.classify("Jayapura")
        self.assertTrue(result is None or result["category"] != "SPACING", result)

    def test_kata_ulang_tanpa_tanda_hubung(self):
        result = self.classify("Undangundang")
        self.assertEqual((result["category"], result["suggestion"]), ("SPACING", "undang-undang"))

    def test_typo_di_dokumen_ejaan_lama_bukan_historis(self):  # regresi uu18-1946 "mejadi"
        result = self.classify("mejadi", historical_era=True)
        self.assertEqual((result["category"], result["suggestion"]), ("TYPO", "menjadi"))
        self.assertEqual(self.classify("jang", historical_era=True)["suggestion"], "yang")

    def test_kata_inggris_pendek_bukan_transposisi(self):  # regresi UU 10/2010 "single"
        result = self.classify("single")
        self.assertTrue(result is None or result.get("detail") != "transposisi dua huruf bersebelahan", result)

    def test_ejaan_lama_robah(self):  # uu_18_46
        result = self.classify("perobahan")
        self.assertEqual((result["category"], result["suggestion"]), ("HISTORICAL_SPELLING", "perubahan"))

    def test_ocr_salah_baca_sistematis(self):  # uu_3_2022 "FPemindahan"
        candidates = [
            td.TypoCandidate("x.pdf", 1, word, suggestion, 95.0, (0, 0, 1, 1), 1, 1, 0, "INFO",
                             source="ocr", ocr_confidence=30.0)
            for word, suggestion in (
                ("FPemindahan", "pemindahan"),
                ("PFembangunan", "pembangunan"),
                ("PFertahanan", "pertahanan"),
                ("PFada", "pada"),
            )
        ]
        candidates.append(
            td.TypoCandidate("x.pdf", 1, "LATARBELAKANG", "latar belakang", 96.0, (0, 0, 1, 1), 1, 1, 0,
                             "REVIEW", source="ocr", category="SPACING", ocr_confidence=91.0)
        )
        td.classify_ocr_candidates(candidates)
        self.assertEqual({c.category for c in candidates}, {"OCR_ARTIFACT"})
        self.assertTrue(all(not td._is_highlighted(c, show_ocr_noise=False) for c in candidates))

    def test_ocr_tak_terjelaskan_confidence_tinggi_tetap_direview(self):
        candidate = td.TypoCandidate("x.pdf", 1, "Indonsia", "indonesia", 94.1, (0, 0, 1, 1), 1, 1, 0,
                                     "HIGH", source="ocr", ocr_confidence=92.0)
        td.classify_ocr_candidates([candidate])
        self.assertEqual(candidate.category, "OCR_REVIEW")
        self.assertTrue(td._is_highlighted(candidate, show_ocr_noise=False))

    # --- typo asli harus tetap terdeteksi ---

    def test_transposisi_jadi_high(self):  # uu_18_46 "Indoneisa"
        result = self.classify("Indoneisa")
        self.assertEqual((result["status"], result["suggestion"]), ("HIGH", "indonesia"))

    def test_typo_asli_tetap_terdeteksi(self):
        self.assertEqual(self.classify("Indonsia")["status"], "HIGH")
        self.assertEqual(self.classify("INDONSIA")["status"], "HIGH")
        for word in ("Pemrintah", "mejadi"):
            result = self.classify(word)
            self.assertIsNotNone(result, word)
            self.assertEqual(result["category"], "TYPO", word)

    def test_istilah_hukum_tidak_ditandai_typo(self):  # laporan pengguna: "minuta" ditandai TYPO REVIEW
        for term in ("minuta", "minuta-minuta", "subrogasi", "ajudikasi", "konsideran", "Darussalam", "pledoi"):
            self.assertIsNone(self.classify(term), term)
        for term in ("petita", "specialis", "waarmerking"):
            self.assertEqual(self.classify(term)["category"], "FOREIGN_TERM", term)
        # ejaan tidak baku dari kata KBBI tetap ditandai
        self.assertIsNotNone(self.classify("jurisprudensi"))

    def test_tahun_dokumen(self):
        cases = {
            "uu18-1946": 1946,
            "uu4-1955": 1955,
            "UU+Nomor++10+Tahun+2010": 2010,
            "UU Nomor 3 Tahun 2022-pjl": 2022,
            "1608. PP 18-1993": 1993,
        }
        for stem, year in cases.items():
            self.assertEqual(td.detect_document_year(Path(f"{stem}.pdf"), []), year, stem)


class KosakataV2Test(unittest.TestCase):
    """Wordlist Inggris, leksikon korpus, nama diri, dan typo kata umum (V2 fase 1-3)."""

    @classmethod
    def setUpClass(cls):
        dictionary = ROOT / "dictionary"
        cls.dict_set, cls.dict_list, cls.categories = td.load_dictionary_with_categories(
            dictionary / "kbbi.csv", dictionary / "legal_terms.txt", dictionary
        )
        cls.stemmer = td.KbbiStemmer(cls.dict_set)

    def classify(self, raw_word, words=None, index=0, categories=None, **kwargs):
        return td.classify_word(raw_word, self.dict_set, self.dict_list, self.stemmer,
                                categories or self.categories, words, index, **kwargs)

    def _document(self, *texts, counts=None):
        """(words, categories) untuk satu kalimat dokumen."""
        words = [_word(t, word=i) for i, t in enumerate(texts)]
        vocabulary = {td.normalize_word(t) for t in texts}
        categories = {**self.categories, "document_vocabulary": vocabulary,
                      "document_dictionary_words": sorted(vocabulary & self.dict_set),
                      "document_token_counts": counts or {w: 1 for w in vocabulary}}
        return words, categories

    def test_kata_inggris_jadi_foreign(self):  # Perpres 2024 "belanja online"
        for word in ("online", "Government", "cooperation", "cost-accounting"):
            self.assertEqual(self.classify(word)["category"], "FOREIGN_TERM", word)

    def test_akhiran_inggris_tidak_menyembunyikan_typo(self):  # UU 1/2026 "banyal", "tangal"
        for word in ("banyal", "tangal", "fatsal"):
            result = self.classify(word)
            self.assertTrue(result is None or result["category"] != "FOREIGN_TERM", (word, result))

    def test_kata_inggris_dekat_kata_umum_bukan_foreign(self):  # "mobile" vs "mobil"
        self.assertNotEqual(self.classify("mobile")["category"], "FOREIGN_TERM")
        words, categories = self._document("jaringan", "mobile", "broadband", "4G")
        self.assertEqual(self.classify("mobile", words, 1, categories)["category"], "FOREIGN_TERM")

    def test_kalimat_inggris_hanya_csv(self):  # naskah perjanjian dua bahasa
        words, categories = self._document("the", "treaty", "of", "friendship", "and", "cooperation")
        result = self.classify("friendship", words, 3, categories)
        self.assertEqual(result["category"], "FOREIGN_TERM")
        self.assertIs(result["highlight"], False)
        # istilah asing di tengah kalimat Indonesia tetap ditandai
        words, categories = self._document("melalui", "sistem", "matchmaking", "pembiayaan", "daerah")
        self.assertNotIn("highlight", self.classify("online", words, 2, categories))

    def test_leksikon_korpus(self):  # muncul di banyak dokumen lintas tahun
        for word in ("royong", "habibie", "satyalancana", "bolaang"):
            self.assertIsNone(self.classify(word), word)
        # typo yang berulang lintas dokumen tidak masuk leksikon korpus
        terms = self.categories["corpus"]
        for typo in ("negera", "pelaksanaanya", "tangal", "lndonesia", "intemasional", "fresiden"):
            self.assertNotIn(typo, terms)

    def test_nama_geografis(self):  # Perpres 3/2012 "Long Midang", PP 1992 "Kecamatan Kadur"
        words, categories = self._document("PKSN", "Long", "Midang", "dan")
        self.assertEqual(self.classify("Midang", words, 2, categories)["category"], td.PROPER_NAME_CATEGORY)
        words, categories = self._document("membentuk", "Kecamatan", "Kadur", "di")
        self.assertEqual(self.classify("Kadur", words, 2, categories)["category"], td.PROPER_NAME_CATEGORY)

    def test_typo_di_dalam_nama_tetap_typo(self):  # UU 1996 "Kotamadya Daserah", PP 1992 "Wilayah Kccamatan"
        for texts, index in ((("Kotamadya", "Daserah", "Tingkat", "II"), 1), (("Wilayah", "Kccamatan", "Pakem"), 1)):
            words, categories = self._document(*texts)
            result = self.classify(texts[index], words, index, categories)
            self.assertEqual(result["category"], "TYPO", texts)

    def test_typo_kata_umum_tidak_terkonfirmasi(self):  # UU 1997 "dnegan", UU 1999 "Thaun"
        words, categories = self._document("diancam", "dnegan", "pidana")
        result = self.classify("dnegan", words, 1, categories)
        self.assertEqual((result["category"], result["status"], result["suggestion"]), ("TYPO", "REVIEW", "dengan"))
        # berulang di dokumen (nama tempat di tabel) atau dokumen ejaan lama: tetap UNVERIFIED
        words, categories = self._document("Bontang", "Sangata", "Simpang", counts={"sangata": 12})
        self.assertEqual(self.classify("Sangata", words, 1, categories)["category"], td.UNVERIFIED_CATEGORY)
        words, categories = self._document("diancam", "dnegan", "pidana")
        result = self.classify("dnegan", words, 1, categories, historical_era=True)
        self.assertEqual(result["category"], td.UNVERIFIED_CATEGORY)

    # --- fase 5: ejaan lama ---

    def test_kepadatan_ejaan_lama(self):  # uu1-1945: 126 per 1.000 kata; salinan EYD: 0
        old = ["anggauta", "jang", "mendjadi", "rakjat", "daerah", "dan", "itu", "badan", "kepala", "pemerintah"] * 30
        density, count = td.historical_spelling_density([(1, [_word(t) for t in old], "native")],
                                                        self.dict_set, self.stemmer)
        self.assertEqual(count, 300)
        self.assertGreaterEqual(density, td.HISTORICAL_DENSITY_MIN)
        modern = [w.replace("jang", "yang").replace("mendjadi", "menjadi").replace("rakjat", "rakyat") for w in old]
        density, _ = td.historical_spelling_density([(1, [_word(t) for t in modern], "native")],
                                                    self.dict_set, self.stemmer)
        self.assertEqual(density, 0)

    def test_ejaan_belanda_di_dokumen_pra_eyd(self):  # uu1-1945 "legislatief", UU 1961 "personeel"
        for word, modern in (("legislatief", "legislatif"), ("personeel", "personel"), ("effektif", "efektif")):
            result = self.classify(word, historical_era=True)
            self.assertEqual((result["category"], result["suggestion"]), ("HISTORICAL_SPELLING", modern), word)
            self.assertNotEqual(self.classify(word)["category"], "HISTORICAL_SPELLING", word)
        # salah ketik huruf ganda tetap typo walaupun dokumennya pra-EYD
        for word in ("pembanngunan", "daari"):
            self.assertEqual(self.classify(word, historical_era=True)["category"], "TYPO", word)

    # --- fase 6: OCR ulang halaman ocr_layer ---

    def test_ocr_ulang_pilih_teks_terbaik(self):  # PP 32/2023: text layer JDIH "fresioen", "kmbaran"
        layer = [_word(t) for t in ("fresioen", "republik", "kmbaran", "negara")]
        ocr = [_word(t) for t in ("presiden", "republik", "lembaran", "negara")]
        words, source = td._better_ocr_text(layer, ocr, self.dict_set, self.stemmer, self.categories, False, "x")
        self.assertEqual((words, source), (ocr, "ocr"))
        # text layer yang lebih bersih dipertahankan
        words, source = td._better_ocr_text(ocr, layer, self.dict_set, self.stemmer, self.categories, False, "x")
        self.assertEqual((words, source), (ocr, "ocr_layer"))

    # --- fase 4: spasi kontekstual ---

    def _spacing(self, *texts):
        words = [_word(t, word=i) for i, t in enumerate(texts)]
        found = td.detect_context_spacing(words, 1, "x.pdf", self.dict_set, self.stemmer, self.categories)
        return [(c.original_word, c.suggestion, c.status, c.category) for c in found]

    def test_awalan_di_ditulis_terpisah(self):  # V0 section 22 "yang di maksud", UU 1945 "di berikan"
        self.assertEqual(self._spacing("yang", "di", "maksud", "dalam"), [("di maksud", "dimaksud", "HIGH", "SPACING")])
        self.assertEqual(self._spacing("Pasal", "ke", "empat")[0][1], "keempat")
        # bentuk terpisah yang sah, dan nama tempat
        for texts in (("di", "situ"), ("di", "sesuatu", "tempat"), ("di", "atas"), ("di", "Jakarta")):
            self.assertEqual(self._spacing(*texts), [], texts)

    def test_kata_depan_ditulis_serangkai(self):  # UU 1951 "didalam", UU 1948 "diatas"
        self.assertEqual(self._spacing("berada", "didalam", "ruang"), [("didalam", "di dalam", "REVIEW", "SPACING")])
        # kata kerja berawalan di- tidak ditandai
        for word in ("didata", "dicetak", "ditetapkan", "disamping"):
            self.assertEqual(self._spacing("yang", word), [], word)

    def test_kata_ulang_dan_kata_ganda(self):  # uu40-1999 "Bangsa Bangsa", PP 1994 "dalam dalam"
        self.assertEqual(self._spacing("batang", "masing", "masing", "terdiri"),
                         [("masing masing", "masing-masing", "HIGH", "SPACING")])
        self.assertEqual(self._spacing("Perserikatan", "Bangsa", "Bangsa")[0][1], "bangsa-bangsa")
        for texts in (("tinggi", "dalam", "dalam", "skala"), ("pasal", "2", "dan", "dan", "4")):
            self.assertEqual([c[2:] for c in self._spacing(*texts)], [("REVIEW", "TYPO")], texts)
        # nama tempat yang tercatat di korpus mendapat tanda hubung (Perpres 74/2008 "Kab. Tojo Una Una")
        self.assertEqual(self._spacing("Kab.", "Tojo", "Una", "Una")[0][1:3], ("una-una", "REVIEW"))
        # dipisah tanda baca, atau nama yang tidak dikenal
        for texts in (("oleh", "Pemerintah,", "pemerintah", "daerah"), ("Nusa", "Lembongan", "Lembongan")):
            self.assertEqual(self._spacing(*texts), [], texts)


class PrefixBeforeCapitalTest(unittest.TestCase):
    """Unsur terikat + kata berhuruf kapital diberi tanda hubung (EYD V)."""

    setUpClass = classmethod(KosakataV2Test.setUpClass.__func__)

    def check(self, word):
        return td.classify_word(word, self.dict_set, self.dict_list, self.stemmer, categories=self.categories)

    def test_sah(self):
        for word in ("pasca-Krisis", "Pasca-Krisis", "pra-Krisis,", "antar-Desa.", "non-Indonesia"):
            self.assertIsNone(self.check(word), word)

    def test_tetap_ditandai(self):
        for word in ("pasca-Krisiss", "Panca-Sila"):
            self.assertIsNotNone(self.check(word), word)


class RecallV26Test(unittest.TestCase):
    """Typo satu huruf yang di V2 terlewat (eval/nonword): skor fuzzy < 88, kata berimbuhan, stem, kata pendek."""

    setUpClass = classmethod(KosakataV2Test.setUpClass.__func__)
    classify = KosakataV2Test.classify
    _document = KosakataV2Test._document

    def assertTypo(self, raw_word, suggestion, **kwargs):
        result = self.classify(raw_word, **kwargs)
        self.assertIsNotNone(result, raw_word)
        self.assertEqual((result["category"], result["suggestion"]), ("TYPO", suggestion), raw_word)
        self.assertIn(result["status"], ("HIGH", "REVIEW"), raw_word)
        return result

    def test_substitusi_kata_5_sampai_8_huruf(self):
        # fuzz.ratio satu substitusi: 83,3 (6 huruf), 87,5 (8 huruf), di bawah REVIEW_THRESHOLD.
        for word, suggestion in (("dengsn", "dengan"), ("bebetapa", "beberapa")):
            self.assertEqual(self.assertTypo(word, suggestion)["status"], "REVIEW")
        # Saran yang bukan kata umum harus dipakai di dokumen yang sama.
        self.assertIsNone(self.classify("pejaknya"))
        words, categories = self._document("utang", "pejaknya", "pajaknya")
        self.assertTypo("pejaknya", "pajaknya", words=words, index=1, categories=categories)

    def test_transposisi_kata_pendek(self):
        for word, suggestion in (("adlaah", "adalah"), ("dlaam", "dalam")):
            self.assertTypo(word, suggestion)

    def test_typo_kata_berimbuhan_korpus(self):
        # Bentuk berimbuhan tidak ada di KBBI; sarannya dari leksikon korpus.
        for word, suggestion in (("dilakukn", "dilakukan"), ("diteetapkan", "ditetapkan"),
                                 ("diperkirakaxn", "diperkirakan")):
            self.assertTypo(word, suggestion)

    def test_lolos_stemmer_tetapi_tidak_lazim_di_korpus(self):
        for word, suggestion in (("memberikn", "memberikan"), ("seperi", "seperti"),
                                 ("transpotasi", "transportasi"), ("dangan", "dengan"), ("pemeritah", "pemerintah")):
            self.assertTypo(word, suggestion)

    def test_kata_pendek(self):
        for word, suggestion in (("yng", "yang"), ("untk", "untuk"), ("atua", "atau"), ("Dcsa", "desa")):
            self.assertTypo(word, suggestion)

    def test_judul_kapital(self):
        self.assertTypo("TENTNG", "tentang")

    def test_kata_sah_tidak_ditandai(self):
        for word in ("dll", "tsb", "BPK", "PIPPA", "xvi", "tegasnya", "dipasarkan", "sedalam",
                     "kejuangan", "fasa", "warganegara", "di.daerah"):
            self.assertIsNone(self.classify(word), word)

    def test_aturan_v3_mati_di_ejaan_lama_dan_ocr(self):
        for word in ("dengsn", "memberikn", "yng"):
            self.assertIsNone(self.classify(word, historical_era=True), word)
            self.assertIsNone(self.classify(word, ocr_page=True), word)

    def test_konteks_non_typo(self):
        words, categories = self._document("go", '"public"')
        self.assertIsNone(self.classify('"public"', words, 1, categories))
        words, categories = self._document("Kabupaten", "Hajati")
        self.assertIsNone(self.classify("Hajati", words, 1, categories))
        # Token yang berulang di dokumen lebih mungkin istilah/nama daripada typo.
        words, categories = self._document("utang", "pejaknya", counts={"utang": 1, "pejaknya": 5})
        self.assertIsNone(self.classify("pejaknya", words, 1, categories))

    def test_kolam_saran(self):
        pool = self.categories["suggestion_set"]
        self.assertIn("dilakukan", pool)
        for token in ("peratuan", "didaerah", "warga-negara"):  # typo korpus, kata depan serangkai, berhubung
            self.assertNotIn(token, pool, token)
        self.assertIn("ketentuan-ketentuan", self.categories["suggestion_list_hyphen"])


class RealWordTest(unittest.TestCase):
    """Typo yang berupa kata sah (REAL_WORD, n-gram korpus; eval/realword)."""

    setUpClass = classmethod(KosakataV2Test.setUpClass.__func__)

    def detect(self, sentence, **extra):
        words = [_word(t, word=i) for i, t in enumerate(sentence.split())]
        categories = {**self.categories, **extra}
        return [(c.original_word, c.suggestion) for c in td.detect_real_word(words, 1, "x.pdf", categories)]

    def test_model_dimuat(self):
        model = self.categories["realword"]
        self.assertIsNotNone(model)
        self.assertIn("kepada", model.partners["kepala"])

    def test_kata_sah_salah_konteks(self):
        for sentence, expected in (
            ("belanja desa uang diatur dengan peraturan", ("uang", "yang")),
            ("disampaikan kepala Menteri", ("kepala", "kepada")),
            ("lebih lanjut mengenal tata cara", ("mengenal", "mengenai")),
            ("berlaku surat sejak tanggal", ("surat", "surut")),
        ):
            self.assertEqual(self.detect(sentence), [expected], sentence)

    def test_kalimat_benar_tidak_ditandai(self):
        for sentence in ("ketentuan lebih lanjut mengenai pengawasan", "Pemerintah Daerah wajib menyusun rencana",
                         "dilaksanakan sesuai dengan peraturan perundang-undangan"):
            self.assertEqual(self.detect(sentence), [], sentence)

    def test_kolokasi_berulang_di_dokumen_dilewati(self):
        sentence = "dalam bentuk uang sesuai dengan"
        self.assertEqual(self.detect(sentence), [("uang", "yang")])
        bigrams = td.Counter({("bentuk", "uang"): 2})
        self.assertEqual(self.detect(sentence, document_bigrams=bigrams), [])

    def test_singkatan_dan_rangkaian_kapital_dilewati(self):
        self.assertEqual(self.detect("disampaikan Kepala Menteri"), [])
        self.assertEqual(self.detect("persetujuan DPRD atas pembiayaan"), [])

    def test_pasangan_dikecualikan(self):
        partners = self.categories["realword"].partners
        self.assertNotIn("ditetapkan", partners.get("diterapkan", []))  # sama-sama sah
        self.assertNotIn("izin", partners.get("ijin", []))  # varian ejaan


class EnglishTest(unittest.TestCase):
    """Dokumen terjemahan berbahasa Inggris (Peraturan_0911/TERJEMAHAN)."""

    @classmethod
    def setUpClass(cls):
        dictionary = ROOT / "dictionary"
        cls.dict_set, cls.dict_list, cls.categories = td.load_dictionary_with_categories(
            dictionary / "kbbi.csv", dictionary / "legal_terms.txt", dictionary
        )
        cls.stemmer = td.KbbiStemmer(cls.dict_set)

    def classify(self, raw_word, *vocabulary, italic=False):
        words = [_word(raw_word, italic=italic)]
        vocab = {td.normalize_word(w) for w in vocabulary} | {td.normalize_word(raw_word)}
        categories = {**self.categories, "document_vocabulary": vocab,
                      "document_dictionary_words": sorted(vocab & self.categories["english"]),
                      "document_token_counts": {w: 1 for w in vocab}}
        return td.classify_word_en(raw_word, self.dict_set, self.dict_list, self.stemmer, categories, words, 0)

    def test_bahasa_halaman(self):
        english = [_word(w) for w in ("the government shall establish regulations concerning national health "
                                      "services and the implementation thereof as referred to in article") .split() * 3]
        indonesian = [_word(w) for w in ("pemerintah menetapkan peraturan mengenai pelayanan kesehatan nasional dan "
                                         "pelaksanaannya sebagaimana dimaksud dalam pasal") .split() * 4]
        self.assertEqual(td.page_language(english, self.dict_set, self.stemmer, self.categories), "en")
        self.assertEqual(td.page_language(indonesian, self.dict_set, self.stemmer, self.categories), "id")
        self.assertIsNone(td.page_language(english[:10], self.dict_set, self.stemmer, self.categories))

    def test_kata_inggris_valid(self):  # istilah hukum, posesif, gabungan, istilah korpus terjemahan
        for word in ("hereinafter", "arbitral", "cadastre", "government’s", "arbitrator(s)", "state/local",
                     "socio-economic", "non-communicable", "post-mortem", "Staatsblad", "mutatis", "Jakarta"):
            self.assertIsNone(self.classify(word), word)

    def test_typo_inggris(self):  # uu-no-17-tahun-2023 "goverment", uu-no-4-tahun-2009 "adminstrations"
        result = self.classify("goverment", "government")
        self.assertEqual((result["category"], result["suggestion"]), ("TYPO", "government"))
        self.assertEqual(self.classify("adminstrations")["status"], "HIGH")
        self.assertEqual(self.classify("perfoming")["suggestion"], "performing")

    def test_spasi_hilang_inggris(self):  # "apartmentsbetween", "istransferred"
        self.assertEqual(self.classify("apartmentsbetween", "apartments", "between")["suggestion"], "apartments between")
        self.assertEqual(self.classify("istransferred", "is", "transferred")["suggestion"], "is transferred")

    def test_kata_indonesia_di_teks_inggris(self):
        self.assertEqual(self.classify("Rakyat")["category"], td.PROPER_NAME_CATEGORY)
        self.assertEqual(self.classify("dengan")["category"], td.UNTRANSLATED_CATEGORY)
        # istilah yang sengaja dipertahankan: daftar, dikutip, miring, atau istilah langka
        for word, italic in (("ulayat", False), ("“tanah”", False), ("rencana", True), ("eigendom", False)):
            self.assertEqual(self.classify(word, italic=italic)["category"], "FOREIGN_TERM", word)

    def test_kata_ganda_inggris(self):
        words = [_word(t, word=i) for i, t in enumerate(("in", "the", "the", "event", "he", "had", "had"))]
        found = td.detect_repeated_words_en(words, 1, "x.pdf")
        self.assertEqual([c.original_word for c in found], ["the the"])


def _page_from_lines(page_number, lines):
    """Halaman sintetis: satu baris teks per baris visual, kata berjarak normal."""
    words = []
    for row, line in enumerate(lines):
        x = 0.0
        for index, text in enumerate(line.split()):
            words.append(_word(text, block=row, line=0, word=index))
            words[-1]["bbox"] = (x, row * 15.0, x + 6.0 * len(text), row * 15.0 + 10.0)
            x += 6.0 * len(text) + 4.0
    return (page_number, words, "native")


_TITLE_LINES = [
    "UNDANG-UNDANG REPUBLIK INDONESIA",
    "NOMOR 10 TAHUN 1994",
    "TENTANG",
    "PERUBAHAN ATAS UNDANG-UNDANG NOMOR 7 TAHUN 1983",
    "PRESIDEN REPUBLIK INDONESIA,",
]


_EN_TITLE_LINES = [
    "- 1 -",
    "LAW OF THE REPUBLIC OF INDONESIA",
    "NUMBER 1 OF 2004",
    "ON",
    "STATE TREASURY",
    "BY THE BLESSINGS OF ALMIGHTY GOD",
    "PRESIDENT OF THE REPUBLIC OF INDONESIA,",
    "Considering : that the State Gazette Number 448 of 1925 is declared ineffective;",
]
_EN_SIGNATURE_LINES = [
    "Enacted in Jakarta",
    "on 14 January 2004",
    "PRESIDENT OF THE REPUBLIC OF INDONESIA,",
    "signed",
    "MEGAWATI SOEKARNO PUTRI",
    "Promulgated in Jakarta",
    "on 14 January 2004",
    "STATE SECRETARY OF THE REPUBLIC OF INDONESIA,",
    "signed",
    "BAMBANG KESOWO",
    "STATE GAZETTE OF THE REPUBLIC OF INDONESIA NUMBER 5 OF 2004",
]


class MetadataEnglishTest(unittest.TestCase):
    """Terjemahan resmi berbahasa Inggris (Peraturan_0911/TERJEMAHAN)."""

    def detect(self, *pages, filename="", source="native"):
        pages = [(number, _page_from_lines(number, lines)[1], source) for number, lines in enumerate(pages, 1)]
        fields = td.detect_metadata_en(pages, filename)
        return {f.field: f for f in fields if f.field != "mismatch"}, [f for f in fields if f.field == "mismatch"]

    def test_judul_dan_tanda_tangan(self):  # uu-no-1-tahun-2004
        fields, issues = self.detect(_EN_TITLE_LINES, _EN_SIGNATURE_LINES, ["SUPPLEMENT TO THE STATE GAZETTE OF THE REPUBLIC OF INDONESIA", "NUMBER 4355"])
        expected = {
            "jenis": "LAW OF THE REPUBLIC OF INDONESIA", "nomor": "1", "tahun": "2004", "tentang": "STATE TREASURY",
            "tempat_penetapan": "Jakarta", "tanggal_penetapan": "14 January 2004",
            "pejabat_penetapan": "PRESIDENT OF THE REPUBLIC OF INDONESIA / MEGAWATI SOEKARNO PUTRI",
            "pejabat_pengundangan": "STATE SECRETARY OF THE REPUBLIC OF INDONESIA / BAMBANG KESOWO",
            "nomor_ln": "5", "nomor_tln": "4355",
        }
        for key, value in expected.items():
            self.assertEqual(fields[key].value, value, key)
        self.assertEqual(fields["jenis"].normalized, "UU")
        self.assertEqual(fields["tanggal_penetapan"].normalized, "2004-01-14")
        self.assertEqual(fields["tahun_pengundangan"].value, "2004")
        self.assertEqual(issues, [])

    def test_variasi_baris_ln(self):  # uu-no-16-tahun-2025, uu-no-4-tahun-2011
        for line, nomor, tahun in (
            ("STATE GAZETTE OF THE REPUBLIC OF INDONESIA YEAR 2004 NUMBER 162", "162", "2004"),
            ("STATE GAZETTE OF THE REPUBLIC OF INDONESIA OF 2004 NUMBER 49", "49", "2004"),
        ):
            fields, _ = self.detect(_EN_TITLE_LINES, _EN_SIGNATURE_LINES[:-1] + [line])
            self.assertEqual((fields["nomor_ln"].value, fields["tahun_pengundangan"].value), (nomor, tahun), line)

    def test_sitasi_batang_tubuh_bukan_ln(self):
        fields, _ = self.detect(_EN_TITLE_LINES, ["Law Number 9 of 1968 (State Gazette of the Republic of Indonesia Number 53 of 1968)."])
        self.assertEqual(fields["nomor_ln"].category, td.METADATA_MISSING)
        self.assertEqual(fields["nomor_tln"].category, td.METADATA_MISSING)

    def test_stempel_hasil_scan_rusak(self):  # uu-no-1-tahun-2004 "2OA4", uu-no-45-tahun-2009 "in.Ia,karta"
        lines = list(_EN_SIGNATURE_LINES)
        lines[0], lines[1], lines[5], lines[6] = "Enacted in.Ia,karta", "on 14 January 2OA4", "Promulgated in Jaka-rta", "an 14 January 2AO4"
        lines[10] = "STATE GAZET\"E OF THE REPUBLIC OF INDONESIA OF 2OO4 NUMBER 5"
        fields, issues = self.detect(_EN_TITLE_LINES, lines, source="ocr_layer")
        self.assertEqual(fields["tanggal_penetapan"].normalized, "2004-01-14")
        self.assertEqual(fields["tanggal_pengundangan"].normalized, "2004-01-14")
        self.assertEqual(fields["tempat_penetapan"].normalized, "Jakarta")
        self.assertEqual(fields["tahun_pengundangan"].normalized, "2004")
        self.assertEqual(issues, [])

    def test_varian_issued(self):  # uu-no-16-tahun-2011
        lines = ["Issued in Jakarta"] + _EN_SIGNATURE_LINES[1:]
        fields, _ = self.detect(_EN_TITLE_LINES, lines)
        self.assertEqual(fields["tanggal_penetapan"].value, "14 January 2004")

    def test_contoh_format_dilewati(self):  # Lampiran UU 13/2022: "Enacted in Jakarta / on ..."
        template = ["Enacted in Jakarta", "on ...", "PRESIDENT OF THE REPUBLIC OF INDONESIA,", "signed", "JOKO WIDODO",
                    "STATE GAZETTE OF THE REPUBLIC OF INDONESIA OF ... NUMBER ..."]
        fields, _ = self.detect(_EN_TITLE_LINES, template)
        self.assertEqual(fields["tanggal_penetapan"].category, td.METADATA_MISSING)
        self.assertEqual(fields["nomor_ln"].category, td.METADATA_MISSING)

    def test_cek_konsistensi(self):
        lines = list(_EN_SIGNATURE_LINES)
        lines[1] = "on 14 January 2003"  # tahun penetapan beda judul, pengundangan tetap 2004
        lines[6] = "on 2 January 2003"   # pengundangan sebelum penetapan; tahun LN beda
        elucidation = ["ELUCIDATION", "OF", "LAW OF THE REPUBLIC OF INDONESIA", "NUMBER 1 OF 2005", "ON", "STATE TREASURY"]
        _, issues = self.detect(_EN_TITLE_LINES, lines, elucidation)
        self.assertEqual({f.label for f in issues},
                         {"Tahun penetapan", "Tanggal pengundangan", "Tahun Lembaran Negara", "Tahun (Penjelasan)"})
        self.assertEqual({f.status for f in issues}, {"HIGH"})

    def test_contoh_judul_di_lampiran_bukan_mismatch(self):  # Lampiran UU 13/2022 memuat contoh judul UU lain
        example = ["ELUCIDATION", "OF", "LAW OF THE REPUBLIC OF INDONESIA", "NUMBER 3 OF 2011", "ON", "FUND TRANSFERS"]
        actual = ["ELUCIDATION", "OF", "LAW OF THE REPUBLIC OF INDONESIA", "NUMBER 1 OF 2004", "ON", "STATE TREASURY"]
        _, issues = self.detect(_EN_TITLE_LINES, _EN_SIGNATURE_LINES, example, actual)
        self.assertEqual(issues, [])

    def test_nama_file_beda_dengan_judul(self):  # uu-no-15-tahun-2011_terjemah.pdf berisi UU 15/2019
        _, issues = self.detect(_EN_TITLE_LINES, _EN_SIGNATURE_LINES, filename="uu-no-1-tahun-2011_terjemah.pdf")
        self.assertEqual([(f.label, f.status, f.normalized) for f in issues], [("Nama file", "REVIEW", "nomor 1 tahun 2004")])

    def test_halaman_gambar_disebut_saat_hilang(self):  # stempel tanda tangan gambar murni, server tanpa OCR
        article = "Article 1 This Law comes into force on the date of its promulgation."
        pages = [(1, _page_from_lines(1, _EN_TITLE_LINES)[1], "native"), (3, _page_from_lines(3, [article])[1], "native")]
        fields = {f.field: f for f in td.detect_metadata_en(pages)}
        self.assertEqual(fields["tanggal_penetapan"].status, "REVIEW")
        self.assertIn("hal. 2", fields["tanggal_penetapan"].detail)
        # Halaman stempel yang hanya memuat nomor halaman juga dihitung halaman gambar (UU 21/2014).
        pages.insert(1, (2, _page_from_lines(2, ["- 2 -"])[1], "native"))
        fields = {f.field: f for f in td.detect_metadata_en(pages)}
        self.assertIn("hal. 2", fields["tanggal_penetapan"].detail)


class MetadataTest(unittest.TestCase):
    @staticmethod
    def detect(*pages):
        fields = td.detect_metadata([_page_from_lines(n, lines) for n, lines in enumerate(pages, start=1)])
        found = {f.field: f for f in fields if f.category.startswith("META_")}
        return found, fields

    @staticmethod
    def issues(fields, category):
        return [f for f in fields if f.category == category]

    def test_parse_tanggal(self):  # UU 10/1994: ejaan lama "Nopember"
        self.assertEqual(td._parse_tanggal("9 Nopember 1994"), td.date(1994, 11, 9))
        self.assertEqual(td._parse_tanggal("15 Februari 2022,"), td.date(2022, 2, 15))
        self.assertIsNone(td._parse_tanggal("31 Pebruari 1990"))
        self.assertIsNone(td._parse_tanggal("1 Brumaire 1990"))

    def test_blok_judul_dan_tanda_tangan(self):
        found, fields = self.detect(
            _TITLE_LINES,
            [
                "Disahkan di Jakarta",
                "pada tanggal 9 Nopember 1994",
                "PRESIDEN REPUBLIK INDONESIA,",
                "ttd",
                "SOEHARTO",
                "Diundangkan di Jakarta",
                "pada tanggal 9 Nopember 1994",
                "MENTERI NEGARA SEKRETARIS NEGARA",
                "REPUBLIK INDONESIA,",
                "ttd",
                "MOERDIONO",
                "LEMBARAN NEGARA REPUBLIK INDONESIA TAHUN 1994 NOMOR 60",
            ],
        )
        self.assertEqual(found["jenis"].normalized, "UU")
        self.assertEqual((found["nomor"].value, found["tahun"].value), ("10", "1994"))
        self.assertEqual(found["tentang"].value, "PERUBAHAN ATAS UNDANG-UNDANG NOMOR 7 TAHUN 1983")
        self.assertEqual(found["tanggal_penetapan"].normalized, "1994-11-09")
        self.assertEqual(found["pejabat_penetapan"].value, "PRESIDEN REPUBLIK INDONESIA / SOEHARTO")
        self.assertEqual(
            found["pejabat_pengundangan"].value, "MENTERI NEGARA SEKRETARIS NEGARA REPUBLIK INDONESIA / MOERDIONO"
        )
        self.assertEqual((found["nomor_ln"].value, found["tahun_pengundangan"].value), ("60", "1994"))
        self.assertEqual(found["nomor_ln"].page, 2)
        self.assertEqual(self.issues(fields, td.METADATA_MISMATCH), [])
        # Tidak ada TLN: hanya tercatat (INFO), bukan masalah yang di-label.
        missing = self.issues(fields, td.METADATA_MISSING)
        self.assertEqual([(f.field, f.status) for f in missing], [("nomor_tln", "INFO")])

    def test_judul_satu_baris(self):  # uu15-1946 (djpp): "UNDANG-UNDANG 1946 NOMOR 15"
        cases = {
            "UNDANG-UNDANG 1946 NOMOR 15": ("UU", "15", "1946"),
            "UNDANG-UNDANG (UU) 1946 No. 18 (18/1946)": ("UU", "18", "1946"),
            "PERATURAN PEMERINTAH NOMOR 7 TAHUN 1950": ("PP", "7", "1950"),
        }
        for row, (kode, nomor, tahun) in cases.items():
            found, _ = self.detect([row, "TENTANG", "TAMBAHAN POKOK PAJAK BUMI", "PRESIDEN REPUBLIK INDONESIA,"])
            self.assertEqual(
                (found["jenis"].normalized, found["nomor"].value, found["tahun"].value), (kode, nomor, tahun), row
            )
            self.assertEqual(found["tentang"].value, "TAMBAHAN POKOK PAJAK BUMI", row)
        # TENTANG di baris yang sama
        found, _ = self.detect(["UNDANG-UNDANG NOMOR 15 TAHUN 1946 TENTANG PAJAK BUMI", "PRESIDEN REPUBLIK INDONESIA,"])
        self.assertEqual(found["tentang"].value, "PAJAK BUMI")

    def test_judul_toleran_spasi_dan_ocr(self):
        cases = {
            ("UNDANG -UNDANG REPUBLIK INDONESIA", "NOMOR 15 TAHUN 2012"): ("UU", "15", "2012"),  # UU 15/2012
            ("PERATURANPRESIDENREPUBLIKINDONESIA", "NOMOR 175TAHUN 2014"): ("PERPRES", "175", "2014"),
            ("PERATURAN MENTERI PERHUBUNGAN REPUBLIK INDONESIA", "NOMOR PM 16 TAHUN 2024"): ("PERMEN", "PM 16", "2024"),
            ("PERATURAN PEMERNTAH REPUBLIK INDONESIA", "NOMOR 13 TAHUN 1996"): ("", "13", "1996"),  # salah baca OCR
            ("PERATURAN PEMERINTAHAN NOMOR 16 TAHUN 1949",): ("PP", "16", "1949"),
        }
        for rows, (kode, nomor, tahun) in cases.items():
            found, _ = self.detect(["PRESIDEN", *rows, "TENTANG", "PAJAK", "PRESIDEN REPUBLIK INDONESIA,"])
            self.assertEqual((found["nomor"].value, found["tahun"].value), (nomor, tahun), rows)
            self.assertEqual(found["jenis"].normalized, kode, rows)
            self.assertEqual(found["tentang"].value, "PAJAK", rows)

    def test_tanggal_toleran(self):
        self.assertEqual(td._parse_tanggal("16 Maart 1946"), td.date(1946, 3, 16))  # uu2-1946
        self.assertEqual(td._parse_tanggal("7 Maret,1978"), td.date(1978, 3, 7))  # UU 1/1978
        self.assertEqual(td._parse_tanggal("13 Januari2O23", ocr=True), td.date(2023, 1, 13))
        self.assertEqual(td._parse_tanggal("lO September 2025", ocr=True), td.date(2025, 9, 10))
        self.assertIsNone(td._parse_tanggal("13 Januari2O23"))  # di halaman native tetap tidak valid
        self.assertIsNone(td._parse_tanggal("13 Januari2O2S", ocr=True))

    def test_mismatch_di_halaman_ocr_jadi_review(self):  # SALINAN 2019-2025 berlapis teks OCR
        page = _page_from_lines(1, _TITLE_LINES + ["Disahkan di Jakarta", "pada tanggal 9 Nopember 2O2S", "PRESIDEN,", "X"])
        fields = td.detect_metadata([(1, page[1], "ocr_layer")])
        mismatch = next(f for f in fields if f.category == td.METADATA_MISMATCH)
        self.assertEqual(mismatch.status, "REVIEW")
        self.assertIn("OCR", mismatch.detail)

    def test_blok_tanda_tangan_varian(self):
        # anchor dan tanggal satu baris + jabatan dalam kurung (UU 12/1950); "Di" kapital (hukumonline)
        found, _ = self.detect(
            _TITLE_LINES,
            [
                "Disahkan Di Jakarta,",
                "Pada Tanggal 9 Nopember 1994",
                "PRESIDEN REPUBLIK INDONESIA,",
                "(PEMANGKU DJABATAN SEMENTARA)",
                "ASSAAT",
                "Diundangkan pada tanggal 9 Nopember 1994",
                "PRESIDIUM KABINET AMPERA,",
                "SEKRETARIS,",
                "Ttd.",
                "SUDHARMONO S.H.",
            ],
        )
        self.assertEqual(found["tempat_penetapan"].value, "Jakarta")
        self.assertEqual(found["pejabat_penetapan"].value, "PRESIDEN REPUBLIK INDONESIA, (PEMANGKU DJABATAN SEMENTARA) / ASSAAT")
        self.assertEqual(found["tanggal_pengundangan"].normalized, "1994-11-09")
        self.assertEqual(found["pejabat_pengundangan"].value, "PRESIDIUM KABINET AMPERA, SEKRETARIS / SUDHARMONO S.H")

    def test_tanggal_placeholder_tanda_tangan_elektronik(self):  # Permen 2024-2025
        found, fields = self.detect(
            _TITLE_LINES,
            [
                "Diundangkan di Jakarta",
                "pada tanggal",
                "Д",
                "DIREKTUR JENDERAL",
                "PERATURAN PERUNDANG-UNDANGAN",
                "KEMENTERIAN HUKUM REPUBLIK INDONESIA,",
                "Ѽ",
                "DHAHANA PUTRA",
                "BERITA NEGARA REPUBLIK INDONESIA TAHUN 2025 NOMOR 12",
            ],
        )
        self.assertTrue(found["pejabat_pengundangan"].value.endswith("/ DHAHANA PUTRA"))
        self.assertEqual(found["nomor_ln"].value, "12")  # Berita Negara
        tanggal = next(f for f in fields if f.field == "tanggal_pengundangan")
        self.assertEqual((tanggal.category, tanggal.status), (td.METADATA_MISSING, "REVIEW"))

    def test_dokumen_penjelasan_saja(self):  # uu3-2020pjl.pdf
        found, fields = self.detect(
            [
                "TAMBAHAN",
                "LEMBARAN NEGARA",
                "No. 6525",
                "(Penjelasan atas Lembaran Negara Republik Indonesia",
                "Tahun 2020 Nomor 147)",
                "PENJELASAN",
                "ATAS",
                "UNDANG-UNDANG REPUBLIK INDONESIA",
                "NOMOR 3 TAHUN 2020",
                "TENTANG",
                "PERTAMBANGAN",
                "I. UMUM",
            ]
        )
        self.assertEqual((found["nomor_tln"].value, found["nomor_ln"].value), ("6525", "147"))
        statuses = {f.field: f.status for f in fields if f.category == td.METADATA_MISSING}
        self.assertEqual(statuses["tanggal_penetapan"], "INFO")
        self.assertEqual(statuses["pejabat_pengundangan"], "INFO")

    def test_uu_penetapan_perpu(self):  # UU 7/2023: sah tanpa tanda tangan, Perpu di Lampiran
        found, fields = self.detect(
            [
                "UNDANG-UNDANG REPUBLIK INDONESIA",
                "NOMOR 7 TAHUN 2023",
                "TENTANG",
                "PENETAPAN PERATURAN PEMERINTAH PENGGANTI UNDANG-UNDANG",
                "NOMOR 1 TAHUN 2022 TENTANG PEMILU MENJADI UNDANG-UNDANG",
                "PRESIDEN REPUBLIK INDONESIA,",
            ],
            [
                "Diundangkan di Jakarta",
                "pada tanggal 4 Mei 2023",
                "MENTERI SEKRETARIS NEGARA,",
                "PRATIKNO",
                "Undang-Undang ini dinyatakan sah berdasarkan ketentuan Pasal 20 ayat (5)",
            ],
            [
                "PENJELASAN",
                "ATAS",
                "PERATURAN PEMERINTAH PENGGANTI UNDANG-UNDANG REPUBLIK INDONESIA",
                "NOMOR 1 TAHUN 2022",
                "Ditetapkan di Jakarta",
                "pada tanggal 12 Desember 2022",
                "PRESIDEN REPUBLIK INDONESIA,",
                "JOKO WIDODO",
            ],
        )
        self.assertNotIn("tanggal_penetapan", found)
        self.assertEqual(self.issues(fields, td.METADATA_MISMATCH), [])
        statuses = {f.field: (f.status, f.detail) for f in fields if f.category == td.METADATA_MISSING}
        self.assertEqual(statuses["tanggal_penetapan"][0], "INFO")
        self.assertIn("Pasal 20 ayat (5)", statuses["tanggal_penetapan"][1])

    def test_contoh_penjelasan_di_lampiran_diabaikan(self):  # UU 12/2011
        _, fields = self.detect(
            _TITLE_LINES,
            ["Contoh:", "PENJELASAN", "ATAS", "UNDANG-UNDANG REPUBLIK INDONESIA", "NOMOR 3 TAHUN 2011"],
        )
        self.assertEqual(self.issues(fields, td.METADATA_MISMATCH), [])

    def test_nama_dipisah_ruang_tanda_tangan(self):  # uu15-1946: jabatan tanpa "," dan tanpa "ttd."
        found, _ = self.detect(
            _TITLE_LINES,
            ["Diumumkan", "pada tanggal 21 September 1946.", "SEKRETARIS NEGARA", "", "A.G. PRINGGODIGDO."],
        )
        self.assertEqual(found["pejabat_pengundangan"].value, "SEKRETARIS NEGARA / A.G. PRINGGODIGDO")

    def test_watermark_diagonal_diabaikan(self):  # uu15-1946: "ditjen Peraturan Perundang-undangan"
        page = _page_from_lines(1, ["SEKRETARIS NEGARA", "A.G. PRINGGODIGDO."])
        page[1].append(_word("Perundang-undangan"))
        page[1][-1]["bbox"] = (5.0, 0.0, 66.0, 61.0)  # bbox kata miring 45 derajat: hampir persegi
        rows = [" ".join(w["text"] for w in row) for row in td._visual_rows(page[1])]
        self.assertEqual(rows, ["SEKRETARIS NEGARA", "A.G. PRINGGODIGDO."])

    def test_ln_di_judul_dan_mengingat_bukan_metadata(self):  # uu4-1955, UU 10/2010
        found, fields = self.detect(
            [
                "UNDANG-UNDANG REPUBLIK INDONESIA",
                "NOMOR 4 TAHUN 1955",
                "TENTANG",
                "PENETAPAN UNDANG-UNDANG DARURAT (LEMBARAN-",
                "NEGARA NO. 59 TAHUN 1952)",
                "PRESIDEN REPUBLIK INDONESIA,",
                "Mengingat : Undang-Undang Nomor 1 (Lembaran Negara Republik Indonesia Tahun 2004 Nomor 53);",
                "LEMBARAN NEGARA REPUBLIK INDONESIA TAHUN 2004 NOMOR 99",
                "Pasal 1 Peraturan ini ditetapkan di Jakarta pada tanggal 1 Januari 1955.",
            ]
        )
        self.assertNotIn("nomor_ln", found)
        self.assertNotIn("tanggal_penetapan", found)
        self.assertIn("LEMBARAN-NEGARA NO. 59", found["tentang"].value)
        missing = {f.field: f.status for f in self.issues(fields, td.METADATA_MISSING)}
        self.assertEqual(missing["tanggal_penetapan"], "REVIEW")
        self.assertEqual(missing["nomor_ln"], "INFO")

    def test_mismatch_judul_penjelasan(self):  # uu4-1955: Penjelasan "NOMOR 4 TAHUN 1995"
        _, fields = self.detect(
            _TITLE_LINES,
            ["PENJELASAN", "ATAS", "UNDANG-UNDANG REPUBLIK INDONESIA", "NOMOR 10 TAHUN 1995", "TENTANG"],
        )
        mismatches = self.issues(fields, td.METADATA_MISMATCH)
        self.assertEqual([(f.label, f.value, f.normalized) for f in mismatches], [("Tahun (Penjelasan)", "1995", "1994")])
        self.assertEqual(mismatches[0].page, 2)

    def test_mismatch_tanggal_dan_tahun(self):
        _, fields = self.detect(
            _TITLE_LINES,
            [
                "Disahkan di Jakarta",
                "pada tanggal 9 Nopember 1995",
                "PRESIDEN REPUBLIK INDONESIA,",
                "SOEHARTO",
                "Diundangkan di Jakarta",
                "pada tanggal 8 Nopember 1995",
                "MENTERI NEGARA SEKRETARIS NEGARA,",
                "MOERDIONO",
                "LEMBARAN NEGARA REPUBLIK INDONESIA TAHUN 1996 NOMOR 60",
            ],
        )
        labels = {f.label for f in self.issues(fields, td.METADATA_MISMATCH)}
        self.assertEqual(labels, {"Tahun penetapan", "Tanggal pengundangan", "Tahun Lembaran Negara"})

    def test_kandidat_metadata_untuk_pdf(self):
        _, fields = self.detect(["UNDANG-UNDANG REPUBLIK INDONESIA", "NOMOR 10 TAHUN 1994", "TENTANG", "PAJAK"])
        candidates = td.metadata_candidates(fields, "x.pdf")
        missing = [c for c in candidates if c.category == td.METADATA_MISSING]
        # Field wajib yang hilang diberi label di halaman judul; opsional tidak.
        self.assertIn("Tanggal penetapan", {c.field_label for c in missing})
        self.assertNotIn("Nomor Tambahan LN", {c.field_label for c in missing})
        self.assertTrue(all(c.page == 1 for c in missing))
        header, body = td._note_lines(next(c for c in candidates if c.field_label == "Nomor"))
        self.assertEqual((header, body), ("IDENTITAS: Nomor", "10"))

    def test_scan_tanpa_teks_satu_keterangan(self):  # UU 6/1997: 32 halaman gambar, 0 karakter
        fields = td.detect_metadata([], page_total=3)
        missing = [f for f in fields if f.category == td.METADATA_MISSING and f.status == "REVIEW"]
        self.assertTrue(missing)
        self.assertTrue(all(f.detail == td.IMAGE_ONLY_DETAIL for f in missing))
        candidates = td.metadata_candidates(fields, "x.pdf")
        self.assertEqual(len(candidates), 1)
        self.assertEqual((candidates[0].field_label, candidates[0].detail), ("Metadata", td.IMAGE_ONLY_DETAIL))

    def test_sebagian_halaman_gambar(self):  # judul terbaca, blok tanda tangan di halaman gambar
        pages = [_page_from_lines(1, _TITLE_LINES)]
        fields = {f.field: f for f in td.detect_metadata(pages, page_total=3)}
        self.assertEqual(fields["nomor"].value, "10")
        self.assertEqual(fields["tanggal_penetapan"].status, "REVIEW")
        self.assertIn("halaman gambar tanpa teks", fields["tanggal_penetapan"].detail)
        self.assertIn("hal. 2, 3", fields["tanggal_penetapan"].detail)
        candidates = td.metadata_candidates(list(fields.values()), "x.pdf")
        self.assertGreater(len([c for c in candidates if c.category == td.METADATA_MISSING]), 1)

    def test_alasan_spesifik_tetap_menang(self):  # placeholder tanda tangan elektronik
        pages = [_page_from_lines(1, _TITLE_LINES + ["Ditetapkan di Jakarta", "pada tanggal Д",
                                                     "PRESIDEN REPUBLIK INDONESIA,", "ttd", "JOKO WIDODO"])]
        fields = {f.field: f for f in td.detect_metadata(pages, page_total=2)}
        self.assertIn("tanpa tanggal", fields["tanggal_penetapan"].detail)


class MetadataDocumentTest(unittest.TestCase):
    """Metadata dari PDF nyata di input/ (nilai diverifikasi manual)."""

    @classmethod
    def setUpClass(cls):
        dictionary = ROOT / "dictionary"
        cls.dict_set, _, _ = td.load_dictionary_with_categories(
            dictionary / "kbbi.csv", dictionary / "legal_terms.txt", dictionary
        )
        cls.stemmer = td.KbbiStemmer(cls.dict_set)

    def detect(self, filename):
        path = ROOT / "input" / filename
        if not path.exists():
            self.skipTest(f"{filename} tidak ada")
        with td.fitz.open(path) as doc:
            pages = [(n, td.extract_words(page), "native") for n, page in enumerate(doc, start=1)]
        pages = [page for page in pages if page[1]]
        fixes = td.learn_encoding_fixes(pages, self.dict_set, self.stemmer)
        td.apply_encoding_fixes(pages, fixes, filename, self.dict_set, self.stemmer)
        fields = td.detect_metadata(pages)
        values = {f.field: f.normalized or f.value for f in fields if f.category.startswith("META_")}
        mismatches = [(f.label, f.value, f.normalized) for f in fields if f.category == td.METADATA_MISMATCH]
        return values, mismatches

    def assert_metadata(self, filename, expected, mismatches=()):
        values, found_mismatches = self.detect(filename)
        for key, value in expected.items():
            self.assertEqual(values.get(key), value, f"{filename}: {key}")
        self.assertEqual(found_mismatches, list(mismatches), filename)

    def test_uu4_1955(self):
        self.assert_metadata(
            "uu4-1955.pdf",
            {
                "jenis": "UU", "nomor": "4", "tahun": "1955", "tempat_penetapan": "Jakarta",
                "tanggal_penetapan": "1955-03-29", "pejabat_penetapan": "Presiden Republik Indonesia / SOEKARNO",
                "tanggal_pengundangan": "1955-04-07", "pejabat_pengundangan": "Menteri Kehakiman / DJODY GONDOKUSUMO",
                "nomor_ln": "19", "tahun_pengundangan": "1955", "nomor_tln": "785",
            },
            [("Tahun (Penjelasan)", "1995", "1955")],
        )

    def test_uu18_1946_blok_tanda_tangan_lintas_halaman(self):
        self.assert_metadata(
            "uu18-1946.pdf",
            {
                "jenis": "UU", "nomor": "18", "tahun": "1946", "tempat_penetapan": "Yogyakarta",
                "tanggal_penetapan": "1946-10-01", "pejabat_penetapan": "PRESIDEN REPUBLIK INDONESIA / SOEKARNO",
                "tanggal_pengundangan": "1946-10-01", "pejabat_pengundangan": "Sekretaris Negara / A.G. PRINGGODIGDO",
                "nomor_ln": None, "nomor_tln": None,
            },
        )

    def test_uu10_1994(self):
        self.assert_metadata(
            "UU 10 Tahun 1994.pdf",
            {
                "nomor": "10", "tahun": "1994", "tanggal_penetapan": "1994-11-09",
                "pejabat_penetapan": "PRESIDEN REPUBLIK INDONESIA / SOEHARTO", "tanggal_pengundangan": "1994-11-09",
                "nomor_ln": "60", "tahun_pengundangan": "1994", "nomor_tln": "3567",
            },
        )

    def test_uu10_2010(self):
        self.assert_metadata(
            "UU+Nomor++10+Tahun+2010.pdf",
            {
                "nomor": "10", "tahun": "2010", "tanggal_penetapan": "2010-11-19",
                "pejabat_penetapan": "PRESIDEN REPUBLIK INDONESIA / DR. H. SUSILO BAMBANG YUDHOYONO",
                "pejabat_pengundangan": "MENTERI HUKUM DAN HAK ASASI MANUSIA REPUBLIK INDONESIA / PATRIALIS AKBAR",
                "nomor_ln": "126", "tahun_pengundangan": "2010", "nomor_tln": "5167",
            },
        )

    def test_uu3_2022_header_lembaran_negara(self):
        self.assert_metadata(
            "UU Nomor 3 Tahun 2022-pjl.pdf",
            {
                "nomor": "3", "tahun": "2022", "tentang": "IBU KOTA NEGARA", "tanggal_penetapan": "2022-02-15",
                "pejabat_penetapan": "PRESIDEN REPUBLIK INDONESIA / JOKO WIDODO",
                "pejabat_pengundangan": "MENTERI HUKUM DAN HAK ASASI MANUSIA REPUBLIK INDONESIA / YASONNA H. LAOLY",
                "nomor_ln": "41", "tahun_pengundangan": "2022", "nomor_tln": "6766",
            },
        )


class SuggestionIndexTest(unittest.TestCase):
    """V2.8 tahap 1: indeks symmetric delete menggantikan pemindaian seluruh kolam saran."""

    setUpClass = classmethod(TypoDetectorTest.setUpClass.__func__)
    classify = TypoDetectorTest.classify

    TYPOS = (
        "dilakukn", "pemerintahh", "penyelengaraan", "pembanngunan", "ekslusif", "sebagairnana", "indonsia",
        "kewengan", "perudnangan", "pertanggungjwaban", "melaksankan", "keuagan",
    )

    def test_indeks_menemukan_semua_kata_berjarak_dua(self):
        words = self.categories["suggestion_list_hyphen"]
        index = self.categories["suggestion_index"]
        for token in self.TYPOS:
            expected = {w for w in words if td.OSA.distance(token, w, score_cutoff=2) <= 2}
            self.assertEqual({w for w, _ in index.lookup(token)}, expected, token)

    def test_skor_tertinggi_sama_dengan_pemindaian_penuh(self):
        words, allowed = self.categories["suggestion_list"], self.categories["suggestion_set"]
        for token in self.TYPOS + ("dipersuahaanperusahaan",):
            full = td.process.extractOne(token, words, scorer=td.fuzz.ratio)[1]
            best, _ = td._suggestion_matches(token, words, self.categories["suggestion_index"], allowed, self.categories)
            if full >= td.REVIEW_THRESHOLD:
                self.assertAlmostEqual(best, full, msg=token)
            else:
                self.assertLess(best, td.REVIEW_THRESHOLD, token)

    def test_saran_mengikuti_frekuensi_korpus(self):
        self.assertEqual(self.classify("myasarakat")["suggestion"], "masyarakat")

    def test_token_pendek_dan_kosong_tidak_error(self):
        for token in ("", "a", "zz", "qqqqqqqqqqqqqqqqqqqq"):
            self.assertIsInstance(self.categories["suggestion_index"].lookup(token), list)


class RareKbbiTest(unittest.TestCase):
    """V2.8 tahap 2: typo yang kebetulan sama dengan entri KBBI yang tidak pernah dipakai di korpus."""

    setUpClass = classmethod(TypoDetectorTest.setUpClass.__func__)
    classify = TypoDetectorTest.classify

    def test_entri_kbbi_langka_ditandai_review(self):
        for typo, expected in (("berlau", "berlaku"), ("entang", "tentang")):
            self.assertIn(typo, self.dict_set)
            result = self.classify(typo)
            self.assertIsNotNone(result, typo)
            self.assertEqual((result["suggestion"], result["status"], result["category"]), (expected, "REVIEW", "TYPO"))

    def test_kata_langka_terdaftar_dan_kata_lazim_tetap_sah(self):
        for word in ("senang", "penyusuan", "rerata", "bahas", "minuta", "pembayaran", "angsa"):
            self.assertIsNone(self.classify(word), word)

    def test_dimatikan_di_luar_jenis_korpus(self):
        categories = {**self.categories, "check_rare_kbbi": False}
        self.assertIsNone(td.classify_word("berlau", self.dict_set, self.dict_list, self.stemmer, categories))

    def test_jenis_dibaca_dari_metadata(self):
        for judul, flagged in (("PERATURAN PEMERINTAH", True), ("PERATURAN MENTERI PERDAGANGAN", False)):
            doc = td.fitz.open()
            page = doc.new_page()
            for i, text in enumerate((
                f"{judul} REPUBLIK INDONESIA", "NOMOR 1 TAHUN 2000", "TENTANG", "PAJAK DAERAH",
                "Peraturan ini mulai berlau pada tanggal diundangkan.",
            )):
                page.insert_text((72, 100 + 24 * i), text, fontsize=11)
            analysis = td.analyze_pdf(
                doc, Path("uji.pdf"), self.dict_set, self.dict_list, self.stemmer, self.categories, ocr_enabled=False
            )
            self.assertEqual("berlau" in [c.original_word for c in analysis.candidates], flagged, judul)


class RetypedOldDocumentTest(unittest.TestCase):
    """V2.8 tahap 3: dokumen pra-1972 yang sudah diketik ulang dengan EYD diperiksa seperti dokumen modern."""

    setUpClass = classmethod(TypoDetectorTest.setUpClass.__func__)
    classify = TypoDetectorTest.classify

    def test_aturan_typo_lemah_berlaku(self):
        for typo, expected in (("dengsn", "dengan"), ("yag", "yang"), ("seperi", "seperti"), ("negarra", "negara")):
            result = self.classify(typo, historical_era=True, historical_document=False)
            self.assertIsNotNone(result, typo)
            self.assertEqual((result["suggestion"], result["category"]), (expected, "TYPO"), typo)

    def test_dokumen_asli_berejaan_lama_tidak_berubah(self):
        for typo in ("dengsn", "yag", "seperi"):
            self.assertIsNone(self.classify(typo, historical_era=True, historical_document=True), typo)
            self.assertIsNone(self.classify(typo, historical_era=True), typo)

    def test_ejaan_lama_bukan_typo(self):
        for word, modern in (("fihak", "pihak"), ("anggauta", "anggota"), ("fungsionil", "fungsional"), ("effektif", "efektif")):
            result = self.classify(word, historical_era=True, historical_document=False)
            self.assertEqual((result["suggestion"], result["category"]), (modern, "HISTORICAL_SPELLING"), word)
        self.assertFalse(self.classify("fihak")["highlight"])

    def test_akhiran_produktif_sah(self):
        for word in ("laporkan", "hubungkan", "kakinya"):
            self.assertIsNone(self.classify(word), word)
        self.assertEqual(self.classify("demikan")["suggestion"], "demikian")


class ParallelOcrTest(unittest.TestCase):
    """V2.8 tahap 4: Tesseract paralel per halaman, urutan dan hasil sama dengan pemrosesan berurutan."""

    setUpClass = classmethod(TypoDetectorTest.setUpClass.__func__)

    def setUp(self):
        self._saved = td.ocr_image, td.OCR_WORKERS
        self.calls = []

    def tearDown(self):
        td.ocr_image, td.OCR_WORKERS = self._saved

    def _document(self, pages=9):
        doc = td.fitz.open()
        for number in range(pages):
            page = doc.new_page(width=100 + number, height=100)  # lebar = penanda halaman
            if number == 3:
                page.insert_text((5, 50), "halaman ini berteks asli tanpa pindaian", fontsize=5)
        return doc

    def _fake_ocr(self, image, zoom, lang):
        number = round(image.width / zoom) - 100
        self.calls.append(number)
        time.sleep(0.02 * (number % 3))  # selesai tidak berurutan
        if number == 5:
            raise RuntimeError("OCR gagal")
        return [_word(f"halaman{number}")]

    def _extract(self, doc, workers, ocr_pages=None, progress=None):
        td.ocr_image, td.OCR_WORKERS = self._fake_ocr, workers
        return td._extract_pages(
            doc, "x.pdf", self.dict_set, self.stemmer, self.categories, False, True, progress, ocr_pages
        )

    def test_urutan_dan_hasil_sama_dengan_berurutan(self):
        doc = self._document()
        sequential, parallel = self._extract(doc, 1), self._extract(doc, 4)
        self.assertEqual(sequential, parallel)
        self.assertEqual([number for number, _, _ in parallel], list(range(1, 10)))
        self.assertEqual([source for _, _, source in parallel], ["ocr"] * 3 + ["native"] + ["ocr"] * 5)
        self.assertEqual(parallel[5][1], [])  # OCR gagal = halaman kosong, bukan error

    def test_progres_tidak_pernah_mundur(self):
        seen = []
        self._extract(self._document(), 3, progress=lambda stage, done, total, note: seen.append((done, total)))
        self.assertEqual(seen, sorted(seen))
        self.assertEqual(seen[-1], (9, 9))

    def test_hasil_ocr_dipakai_ulang(self):
        doc, cache = self._document(), {}
        first = self._extract(doc, 3, cache)
        self.assertEqual(sorted(cache), [1, 2, 3, 5, 7, 8, 9])
        first[0][1][0]["text"] = "diubah"  # perbaikan encoding mengubah kata di tempat
        self.calls.clear()
        second = self._extract(doc, 3, cache)
        self.assertEqual(self.calls, [5])  # hanya halaman yang tadi gagal
        self.assertEqual(second[0][1][0]["text"], "halaman0")


class OcrCacheTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("typo_check_api", ROOT / "api" / "check.py")
        cls.check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.check)

    def test_sekali_ambil(self):
        cache = self.check.OcrCache()
        cache.put(b"a", {1: [_word("satu")]})
        self.assertEqual(cache.take(b"b"), {})
        self.assertEqual(cache.take(b"a"), {1: [_word("satu")]})
        self.assertEqual(cache.take(b"a"), {})

    def test_batas_halaman_dan_umur(self):
        cache = self.check.OcrCache(max_pages=2)
        for key in (b"a", b"b", b"c"):
            cache.put(key, {1: [_word("x")]})
        self.assertEqual(cache.take(b"a"), {})
        self.assertTrue(cache.take(b"c"))
        expired = self.check.OcrCache(max_age=-1)
        expired.put(b"a", {1: [_word("x")]})
        self.assertEqual(expired.take(b"a"), {})


if __name__ == "__main__":
    unittest.main()
