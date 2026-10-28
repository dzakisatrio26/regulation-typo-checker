"""
Regression test dari capture false detection di img_sample_test/ plus typo
asli yang harus tetap terdeteksi. Jalankan dari folder typo_detector:

    .\\.venv\\Scripts\\python -m unittest discover -s tests -v
"""

import importlib.util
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
        categories = self._document_categories("kutai", "kartanegara", "kabupaten", "dan")
        words = [_word(t, word=i) for i, t in enumerate(("Kabupaten", "Kutai", "Kartanegara", "dan"))]
        result = td.classify_word("Kartanegara", self.dict_set, self.dict_list, self.stemmer, categories, words, 2)
        self.assertEqual((result["category"], result["status"]), (td.UNVERIFIED_CATEGORY, "INFO"))
        candidate = td.TypoCandidate("x.pdf", 1, "Kartanegara", result["suggestion"], 90.9, (0, 0, 1, 1),
                                     1, 1, 2, result["status"], category=result["category"])
        self.assertFalse(td._is_highlighted(candidate, show_ocr_noise=False))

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


if __name__ == "__main__":
    unittest.main()
