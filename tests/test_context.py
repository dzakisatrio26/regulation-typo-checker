"""
Pemeriksa konteks (V3) dengan layanan tiruan: tidak ada permintaan ke internet.

    .\\.venv\\Scripts\\python -m unittest tests.test_context -v
"""

import importlib.util
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


td = _load("typo_detector_context_test", "typoDetectorV0.0.py")
cc = _load("typo_context_check_test", "contextCheck.py")


def _words(sentence):
    return [{"text": t, "bbox": (0, 0, 10, 10), "block": 1, "line": 1, "word": i} for i, t in enumerate(sentence.split())]


def _candidate(words, index, suggestion, status="REVIEW", category="TYPO", length=1, detail="asal"):
    return td.TypoCandidate(
        file="rahasia.pdf", page=1, original_word=" ".join(w["text"] for w in words[index:index + length]),
        suggestion=suggestion, similarity=90, bbox=(0, 0, 10, 10), block=1, line=1, word=index, status=status,
        source="native", category=category, context="", detail=detail,
    )


def _answer(rows):
    return {"status": "completed", "steps": [
        {"type": "thought", "content": [{"type": "text", "text": "abaikan"}]},
        {"type": "model_output", "content": [{"type": "text", "text": json.dumps({"hasil": rows})}]},
    ], "usage": {"total_input_tokens": 10, "total_output_tokens": 5}}


def _row(number, value, fix="", reason="alasan"):
    return {"id": number, "alasan": reason, "nilai": value, "perbaikan": fix}


class FakeService:
    """post() tiruan: menjawab dari daftar berurutan (dict = jawaban, Exception = galat)."""

    def __init__(self, *answers):
        self.answers, self.payloads, self.slept = list(answers), [], []

    def post(self, payload, api_key, timeout):
        self.payloads.append(payload)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def checker(self, **kwargs):
        return cc.GeminiContext("kunci", ("utama", "cadangan"), post=self.post, sleep=self.slept.append, **kwargs)


ITEM = {"kalimat": "berlaku «surat» sejak", "kata": "surat", "saran": "surut"}


class JudgeTest(unittest.TestCase):
    def test_jawaban_lengkap(self):
        service = FakeService(_answer([_row(1, "typo", "surut"), _row(2, "benar")]))
        result = service.checker().judge([ITEM, ITEM])
        self.assertEqual([v.value for v in result.verdicts], ["typo", "benar"])
        self.assertEqual((result.note, result.models, result.usage["requests"]), ("", ["utama"], 1))

    def test_isi_permintaan(self):
        service = FakeService(_answer([_row(1, "ragu")]))
        service.checker().judge([ITEM])
        payload = service.payloads[0]
        self.assertIs(payload["store"], False)
        self.assertEqual(json.loads(payload["input"]), [{"id": 1, **ITEM}])
        self.assertNotIn("kunci", json.dumps(payload))

    def test_id_hilang_dan_nilai_aneh(self):
        service = FakeService(_answer([_row(1, "typo"), _row(9, "typo"), _row(2, "entah"), {"id": "3"}, "x"]))
        result = service.checker().judge([ITEM] * 3)
        self.assertEqual([v and v.value for v in result.verdicts], ["typo", None, None])
        self.assertIn("2 dari 3", result.note)

    def test_jawaban_rusak_diulang_lalu_model_cadangan(self):
        broken = {"steps": [{"type": "model_output", "content": [{"type": "text", "text": "{terpotong"}]}]}
        service = FakeService(broken, broken, _answer([_row(1, "benar")]))
        result = service.checker().judge([ITEM])
        self.assertEqual([p["model"] for p in service.payloads], ["utama", "utama", "cadangan"])
        self.assertEqual((result.verdicts[0].value, result.models, result.note), ("benar", ["cadangan"], ""))

    def test_kuota_habis_pindah_model_dan_diingat(self):
        quota = cc.ServiceError("kuota habis", retry_after=3600, quota=True)
        service = FakeService(quota, _answer([_row(1, "benar")]), _answer([_row(1, "benar")]))
        checker = service.checker()
        checker.judge([ITEM])
        checker.judge([ITEM])
        self.assertEqual([p["model"] for p in service.payloads], ["utama", "cadangan", "cadangan"])

    def test_galat_sementara_model_dilewati_di_kelompok_berikutnya(self):
        busy = cc.ServiceError("layanan menjawab HTTP 503")
        service = FakeService(busy, busy, _answer([_row(1, "benar")]), _answer([_row(1, "benar")]))
        service.checker().judge([ITEM] * (cc.BATCH_SIZE + 1))
        self.assertEqual([p["model"] for p in service.payloads], ["utama", "utama", "cadangan", "cadangan"])

    def test_batas_per_menit_ditunggu(self):
        service = FakeService(cc.ServiceError("kuota habis", retry_after=5, quota=True), _answer([_row(1, "benar")]))
        result = service.checker().judge([ITEM])
        self.assertEqual((service.slept, result.models), ([5.5], ["utama"]))

    def test_semua_gagal_kembali_tanpa_nilai(self):
        quota = cc.ServiceError("kuota habis", quota=True)
        result = FakeService(quota, quota).checker().judge([ITEM] * 50)
        self.assertEqual(result.verdicts, [None] * 50)
        self.assertIn("50 dari 50 tanda tidak sempat dinilai (kuota habis)", result.note)

    def test_api_key_ditolak_tidak_mencoba_model_lain(self):
        service = FakeService(cc.ServiceError("API key ditolak", fatal=True))
        self.assertIn("API key ditolak", service.checker().judge([ITEM]).note)
        self.assertEqual(len(service.payloads), 1)

    def test_batas_waktu(self):
        service = FakeService()
        result = service.checker(total_timeout=0).judge([ITEM])
        self.assertEqual((result.verdicts, service.payloads), ([None], []))
        self.assertIn("waktu", result.note)

    def test_kelompok(self):
        service = FakeService(_answer([_row(n, "benar") for n in range(1, 21)]), _answer([_row(1, "typo")]))
        seen = []
        result = service.checker().judge([ITEM] * 21, lambda done, total: seen.append((done, total)))
        self.assertEqual(result.verdicts[20].value, "typo")
        self.assertEqual(seen, [(0, 21), (20, 21), (21, 21)])

    def test_tanpa_api_key_fitur_mati(self):
        self.assertIsNone(cc.from_settings(" "))
        self.assertEqual(cc.from_settings("k", "a, b,").models, ("a", "b"))
        self.assertEqual(cc.from_settings("k").models, cc.DEFAULT_MODELS)


class ApplyTest(unittest.TestCase):
    """Tabel penilaian: typo / benar / ragu terhadap REVIEW, HIGH, dan kandidat tambahan."""

    def setUp(self):
        self.words = _words("peraturan ini mulai berlaku surat sejak tanggal di maksud pada ayat")

    def apply(self, candidates, extras, *rows, valid=lambda word: True):
        self.service = FakeService(_answer(list(rows)))
        pages = [(1, self.words, "native")]
        return td.apply_context(candidates, extras, pages, self.service.checker(), valid)

    def test_review(self):
        for value, highlight, hidden in (("typo", True, 0), ("ragu", True, 0), ("benar", False, 1)):
            c = _candidate(self.words, 4, "surut")
            summary = self.apply([c], [], _row(1, value))
            self.assertEqual((c.highlight, c.context_verdict, summary["hidden"]), (highlight, value, hidden), value)
        self.assertIn("disaring konteks: alasan", c.detail)

    def test_high_tidak_pernah_disaring(self):
        c = _candidate(self.words, 4, "surut", status="HIGH")
        self.apply([c], [], _row(1, "benar"))
        self.assertTrue(c.highlight)
        self.assertIn("mungkin benar", c.detail)

    def test_tambahan_hanya_kalau_typo(self):
        for value, count in (("typo", 1), ("ragu", 0), ("benar", 0)):
            candidates, extra = [], _candidate(self.words, 4, "surut", category=td.REAL_WORD_CATEGORY)
            summary = self.apply(candidates, [extra], _row(1, value, "surut" if value == "typo" else ""))
            self.assertEqual((len(candidates), summary["added"]), (count, count), value)
            if count:
                self.assertEqual((candidates[0].context_verdict, candidates[0].status), ("baru", "REVIEW"))

    def test_tidak_ternilai_tidak_berubah(self):
        c = _candidate(self.words, 4, "surut")
        summary = self.apply([c], [])
        self.assertEqual((c.highlight, c.context_verdict, c.detail), (True, "", "asal"))
        self.assertIn("1 dari 1", summary["note"])

    def test_tambahan_perlu_perbaikan_yang_masuk_akal(self):
        for fix, count in (("surut", 1), ("surat", 0), ("pemerintah", 0), ("", 0)):
            candidates, extra = [], _candidate(self.words, 4, "surut", category=td.REAL_WORD_CATEGORY)
            self.apply(candidates, [extra], _row(1, "typo", fix))
            self.assertEqual(len(candidates), count, fix)

    def test_tanda_baca_di_luar_tanda(self):
        self.assertEqual(td.marked_sentence(_words("makin terbuka (lebar.), pada era ini"), 2), "makin terbuka («lebar».), pada era ini")
        self.assertEqual(td.split_edges("--"), ("", "--", ""))

    def test_saran_diganti_hanya_kalau_sah_dan_mirip(self):
        for fix, valid, expected in (("surut", True, "surut"), ("surxt", False, "salah"), ("pemerintah", True, "salah"),
                                     ("surat", True, "salah"), ("", True, "salah")):
            c = _candidate(self.words, 4, "salah")
            self.apply([c], [], _row(1, "typo", fix), valid=lambda word, ok=valid: ok)
            self.assertEqual(c.suggestion, expected, fix)

    def test_kandidat_dua_kata_dan_tanpa_nama_berkas(self):
        c = _candidate(self.words, 7, "dimaksud", category="SPACING", length=2)
        self.apply([c], [], _row(1, "typo", "dimaksud"))
        sent = self.service.payloads[0]["input"]
        self.assertIn("tanggal «di maksud» pada", sent)
        self.assertNotIn("rahasia", json.dumps(self.service.payloads[0]))

    def test_butir_sama_dikirim_sekali(self):
        a, b = _candidate(self.words, 4, "surut"), _candidate(self.words, 4, "surut")
        self.assertEqual(self.apply([a, b], [], _row(1, "benar"))["checked"], 1)
        self.assertFalse(a.highlight or b.highlight)


class DocumentTest(unittest.TestCase):
    """Lewat analyze_pdf pada PDF buatan."""

    @classmethod
    def setUpClass(cls):
        d = ROOT / "dictionary"
        dict_set, dict_list, categories = td.load_dictionary_with_categories(d / "kbbi.csv", d / "legal_terms.txt", d)
        cls.resources = (dict_set, dict_list, td.KbbiStemmer(dict_set), categories)

    def analyze(self, context):
        doc = td.fitz.open()
        page = doc.new_page()
        lines = ("Peraturan ini dilaksanakan oleh Pemerintah Daerah sesuai dengan ketentuan yang berlaku.",
                 "Setiap orang wajib melaksanakan peratuaran yang ditetapkan oleh Menteri.",
                 "Ketentuan sebagaimana di maksud pada ayat (1) ditetapkan dengan Peraturan Menteri.")
        for n, text in enumerate(lines):
            page.insert_text((50, 80 + 20 * n), text, fontsize=10)
        return td.analyze_pdf(doc, Path("contoh.pdf"), *self.resources, ocr_enabled=False, context=context)

    def test_mati_secara_bawaan(self):
        analysis = self.analyze(None)
        self.assertIsNone(analysis.context)
        self.assertEqual({c.context_verdict for c in analysis.candidates}, {""})

    def test_semua_tanda_dinilai(self):
        plain = [c for c in self.analyze(None).candidates if c.category in td.CONTEXT_CATEGORIES and c.highlight]
        self.assertTrue(plain)

        class AllCorrect:
            def judge(self, items, progress=None):
                self.items = items
                return cc.ContextResult([cc.Verdict("benar", "", "uji")] * len(items))

        context = AllCorrect()
        analysis = self.analyze(context)
        self.assertEqual(analysis.context["checked"], len(context.items))
        self.assertGreaterEqual(len(context.items), len(plain))
        shown = [c for c in analysis.candidates if c.category in td.CONTEXT_CATEGORIES and c.highlight]
        self.assertEqual({c.status for c in shown} - {"HIGH"}, set())
        self.assertEqual(len(analysis.candidates), len(self.analyze(None).candidates))


if __name__ == "__main__":
    unittest.main()
