"""
Endpoint web typo checker: POST /api/check dengan body = isi file PDF mentah
(Content-Type: application/pdf, nama file di header X-Filename, URL-encoded).

Response JSON:
    {
      "file": "<nama file>",
      "ocr_enabled": bool,
      "summary": {...}            # ringkasan dari process_pdf()
      "rows": [...],              # isi <stem>_typos.csv (termasuk kolom "highlighted")
      "summary_rows": [...],      # isi <stem>_summary.csv
      "metadata": [...],          # isi <stem>_metadata.csv (judul, penetapan, pengundangan, LN/TLN)
      "checked_pdf": "<base64>"   # PDF dengan highlight + catatan margin
    }

Dengan header `X-Progress: 1`, response berupa NDJSON (satu objek JSON per
baris) yang dikirim bertahap: {"type": "progress", "stage", "done", "total",
"note"} selama pemeriksaan, lalu {"type": "result", ...objek di atas} atau
{"type": "error", "error"}. Halaman web memakainya untuk progress bar. Tanpa
header itu, response tetap satu objek JSON seperti di atas.

Header tambahan untuk file besar yang diperiksa per bagian (halaman web):
- X-Mode: ocr-signatures -> hanya analisis, response {"ocr_signatures": {token:
  [[op, a, b], ...]}, "min_tokens"} tanpa PDF;
- X-OCR-Confusions: JSON [[op, a, b], ...] -> pola salah baca OCR tingkat
  dokumen yang dipakai bersama pola dari bagian itu sendiri.

Header `X-Context: 1` menjalankan pemeriksa konteks (contextCheck.py): kalimat yang
dicurigai dikirim ke Gemini API. Hanya tersedia kalau env GEMINI_API_KEY terisi
(opsional: TYPO_CONTEXT_MODELS dipisah koma, TYPO_CONTEXT_TIMEOUT dalam detik).
Jangan mengisinya di server publik: siapa pun bisa menghabiskan kuotanya.

GET /api/check mengembalikan konfigurasi server: {"ocr_enabled", "max_upload_mb", "context_available"}.

Dipakai sebagai Vercel Python Function (class `handler`), atau dijalankan
langsung untuk uji lokal - menyajikan web di public/ (index.html, typo.html, tabel.html) di http://localhost:8000:

    .\\.venv\\Scripts\\python api\\check.py
"""

import base64
import hashlib
import importlib.util
import json
import os
import pickle
import re
import sys
import tempfile
import time
import zlib
from collections import OrderedDict
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parent.parent

# Vercel membatasi body request DAN response ~4.5 MB. Response memuat PDF hasil
# (sedikit lebih besar dari input) dalam base64 (+33%), jadi input dibatasi 3 MB.
# Untuk uji lokal batas ini bisa dinaikkan lewat env TYPO_MAX_UPLOAD_MB.
MAX_UPLOAD_BYTES = int(float(os.environ.get("TYPO_MAX_UPLOAD_MB", "3")) * 1024 * 1024)
_UNSAFE_FILENAME_CHARS = re.compile(r"[^\w .+()-]")


def _load_module(name: str, filename: str):
    """Muat file di ROOT (nama typoDetectorV0.0.py bertitik, tidak bisa di-import biasa)."""
    spec = importlib.util.spec_from_file_location(name, ROOT / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


td = _load_module("typo_detector", "typoDetectorV0.0.py")
context_check = _load_module("typo_context_check", "contextCheck.py")


class OcrCache:
    """
    Hasil OCR tahap 1 (ocr_signatures) untuk dipakai tahap 2 (check_pdf) atas
    bagian PDF yang sama: tanpa ini, dokumen scan besar di-OCR dua kali. Hanya di
    memori (tidak ditulis ke disk), dikunci hash isi PDF, sekali ambil langsung
    dihapus, dan dibatasi umur serta jumlah halaman.
    """

    def __init__(self, max_pages: int = 2000, max_age: float = 3600):
        self.max_pages, self.max_age = max_pages, max_age
        self._items = OrderedDict()  # hash -> (waktu, jumlah halaman, data terkompresi)

    def _evict(self) -> None:
        oldest = time.monotonic() - self.max_age
        while self._items:
            stored, _, _ = next(iter(self._items.values()))
            if stored >= oldest and sum(item[1] for item in self._items.values()) <= self.max_pages:
                return
            self._items.popitem(last=False)

    def put(self, data: bytes, pages: dict) -> None:
        if pages:
            key = hashlib.sha256(data).digest()
            self._items.pop(key, None)
            self._items[key] = (time.monotonic(), len(pages), zlib.compress(pickle.dumps(pages)))
        self._evict()

    def take(self, data: bytes) -> dict:
        self._evict()
        if not self._items:
            return {}
        item = self._items.pop(hashlib.sha256(data).digest(), None)
        return pickle.loads(zlib.decompress(item[2])) if item else {}


ocr_cache = OcrCache()


@lru_cache(maxsize=1)
def _resources():
    """
    Dictionary + stemmer dimuat sekali per instance (beberapa detik); instance
    serverless yang masih hangat memakai ulang hasilnya. OCR hanya aktif kalau
    binary Tesseract tersedia - tidak ada di Vercel, ada di mesin lokal.
    """
    dictionary = ROOT / "dictionary"
    dict_set, dict_list, categories = td.load_dictionary_with_categories(
        dictionary / "kbbi.csv", dictionary / "legal_terms.txt", dictionary
    )
    stemmer = td.KbbiStemmer(dict_set)
    return dict_set, dict_list, categories, stemmer, _ocr_available()


@lru_cache(maxsize=1)
def _ocr_available() -> bool:
    """Binary Tesseract tersedia? TYPO_DISABLE_OCR=1 mensimulasikan Vercel saat uji lokal."""
    if os.environ.get("TYPO_DISABLE_OCR"):
        return False
    try:
        td.pytesseract.get_tesseract_version()
    except Exception:
        return False
    return True


@lru_cache(maxsize=1)
def _context():
    """Pemeriksa konteks dari environment; None = tidak tersedia."""
    return context_check.from_settings(
        os.environ.get("GEMINI_API_KEY", ""), os.environ.get("TYPO_CONTEXT_MODELS", ""),
        float(os.environ.get("TYPO_CONTEXT_TIMEOUT") or 0),
    )


def _safe_filename(raw: str) -> str:
    name = Path(raw.replace("\\", "/")).name or "dokumen.pdf"
    name = _UNSAFE_FILENAME_CHARS.sub("_", name)[:120]
    return name if name.lower().endswith(".pdf") else f"{name}.pdf"


def ocr_signatures(filename: str, data: bytes, progress=None) -> dict:
    """
    Tahap 1 pemeriksaan per bagian (file besar di halaman web): analisis tanpa
    menulis PDF, hanya mengembalikan operasi edit per token OCR. Halaman web
    menggabungkannya dari semua bagian, menghitung pola salah baca tingkat
    dokumen, lalu mengirimnya kembali lewat header X-OCR-Confusions.
    """
    if progress is not None:
        progress("load", 0, 1, "")
    dict_set, dict_list, categories, stemmer, ocr_enabled = _resources()
    ocr_pages = {}
    with tempfile.TemporaryDirectory() as tmp:
        pdf_path = Path(tmp) / filename
        pdf_path.write_bytes(data)
        with td.fitz.open(pdf_path) as doc:
            analysis = td.analyze_pdf(
                doc, pdf_path, dict_set, dict_list, stemmer, categories, ocr_enabled=ocr_enabled, progress=progress,
                ocr_pages=ocr_pages,
            )
    ocr_cache.put(data, ocr_pages)
    return {
        "file": filename,
        "ocr_signatures": analysis.ocr_signatures,
        "min_tokens": td.OCR_CONFUSION_MIN_TOKENS,
    }


def _parse_confusions(raw: str):
    """Header X-OCR-Confusions: JSON [[op, a, b?], ...] -> set tuple, atau None."""
    if not raw:
        return None
    return {tuple(item) for item in json.loads(raw)}


def check_pdf(filename: str, data: bytes, progress=None, ocr_confusions=None, context=None) -> dict:
    """
    Jalankan typo checker pada satu PDF (di folder sementara) dan kemas hasilnya.
    progress(stage, done, total, note) diteruskan ke process_pdf. ocr_confusions:
    pola salah baca OCR dari seluruh dokumen (lihat ocr_signatures). context:
    pemeriksa konteks (contextCheck.GeminiContext); None = tidak dijalankan.
    """
    if progress is not None:
        progress("load", 0, 1, "")
    dict_set, dict_list, categories, stemmer, ocr_enabled = _resources()
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        pdf_path = tmp_dir / filename
        pdf_path.write_bytes(data)
        output_dir = tmp_dir / "output"
        output_dir.mkdir()
        summary = td.process_pdf(
            pdf_path, output_dir, dict_set, dict_list, stemmer, categories, ocr_enabled=ocr_enabled, progress=progress,
            ocr_confusions=ocr_confusions, ocr_pages=ocr_cache.take(data), context=context,
        )
        stem = pdf_path.stem
        rows = td.pd.read_csv(output_dir / f"{stem}_typos.csv", encoding="utf-8-sig").fillna("")
        # Kolom highlighted ditulis detektor (_is_highlighted), termasuk aturan V2:
        # PROPER_NAME, istilah asing berulang, ejaan lama di dokumen berejaan lama.
        rows["highlighted"] = rows["highlighted"].astype(str).eq("True")
        summary_rows = td.pd.read_csv(output_dir / f"{stem}_summary.csv", encoding="utf-8-sig").fillna("")
        # dtype=str: nomor seperti "0785" atau tanggal ISO tidak boleh diubah jadi angka.
        metadata = td.pd.read_csv(
            output_dir / f"{stem}_metadata.csv", encoding="utf-8-sig", dtype=str, keep_default_na=False
        )
        checked_pdf = (output_dir / f"{stem}_checked.pdf").read_bytes()
    return {
        "file": filename,
        "ocr_enabled": ocr_enabled,
        "summary": summary,
        "rows": rows.to_dict("records"),
        "summary_rows": summary_rows.to_dict("records"),
        "metadata": metadata.to_dict("records"),
        "checked_pdf": base64.b64encode(checked_pdf).decode("ascii"),
    }


class handler(BaseHTTPRequestHandler):
    """Vercel Python Function: nama class `handler` wajib persis seperti ini."""

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return self._send_json(400, {"error": "Body kosong: kirim isi file PDF."})
        if length > MAX_UPLOAD_BYTES:
            # Habiskan body dulu (kalau masih wajar) supaya klien menerima pesan
            # 413, bukan koneksi yang diputus di tengah upload.
            if length <= 64 * 1024 * 1024:
                self.rfile.read(length)
            limit_mb = MAX_UPLOAD_BYTES / 1024 / 1024
            return self._send_json(413, {"error": f"File terlalu besar (maks {limit_mb:g} MB)."})
        data = self.rfile.read(length)
        if not data.startswith(b"%PDF-"):
            return self._send_json(400, {"error": "File bukan PDF."})
        filename = _safe_filename(unquote(self.headers.get("X-Filename", "dokumen.pdf")))
        try:
            confusions = _parse_confusions(self.headers.get("X-OCR-Confusions", ""))
        except (ValueError, TypeError):
            return self._send_json(400, {"error": "Header X-OCR-Confusions tidak valid."})
        if self.headers.get("X-Mode") == "ocr-signatures":
            job = lambda progress=None: ocr_signatures(filename, data, progress)
        else:
            context = _context() if self.headers.get("X-Context") == "1" else None
            job = lambda progress=None: check_pdf(filename, data, progress, confusions, context)
        if self.headers.get("X-Progress") == "1":
            return self._stream_check(job)
        try:
            result = job()
        except Exception as exc:
            return self._send_json(500, {"error": f"Gagal memproses PDF: {exc}"})
        self._send_json(200, result)

    def do_GET(self):
        self._send_json(200, {
            "ocr_enabled": _ocr_available(), "max_upload_mb": MAX_UPLOAD_BYTES / 1024 / 1024,
            "context_available": _context() is not None,
        })

    def _stream_check(self, job) -> None:
        """
        NDJSON bertahap: progress per halaman lalu hasil. Tanpa Content-Length
        (HTTP/1.0), body berakhir saat koneksi ditutup. Platform yang menahan
        response sampai selesai (mungkin Vercel) tetap benar: semua baris tiba
        sekaligus, dan halaman web memakai progress perkiraan sampai saat itu.
        """
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        self.close_connection = True
        last = {"stage": None, "time": 0.0}

        def emit(payload: dict) -> None:
            self.wfile.write((json.dumps(payload, ensure_ascii=False, default=str) + "\n").encode("utf-8"))
            self.wfile.flush()

        def progress(stage: str, done: int, total: int, note: str) -> None:
            # Batasi ±5 baris per detik, kecuali pergantian tahap dan awal OCR.
            now = time.monotonic()
            if stage == last["stage"] and note != "ocr" and done < total and now - last["time"] < 0.2:
                return
            last.update(stage=stage, time=now)
            emit({"type": "progress", "stage": stage, "done": done, "total": total, "note": note})

        try:
            result = job(progress)
        except Exception as exc:
            emit({"type": "error", "error": f"Gagal memproses PDF: {exc}"})
            return
        emit({"type": "result", **result})

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


class LocalHandler(handler):
    """Server uji lokal: GET / -> public/index.html (pilihan alat), typo.html, tabel.html, release-notes.md;
    POST /api/check -> typo checker."""

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/check":
            return super().do_GET()
        # File statis di public/ (Vercel menyajikannya otomatis).
        static = {"/": "index.html", "/index.html": "index.html", "/typo.html": "typo.html",
                  "/tabel.html": "tabel.html", "/release-notes.md": "release-notes.md"}
        if path not in static:
            self.send_error(404)
            return
        body = (ROOT / "public" / static[path]).read_bytes()
        content_type = "text/markdown" if path.endswith(".md") else "text/html"
        self.send_response(200)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if urlparse(self.path).path != "/api/check":
            self.send_error(404)
            return
        super().do_POST()


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    port = int(os.environ.get("PORT", "8000"))
    _resources()  # muat dictionary sebelum request pertama
    print(f"Typo checker lokal: http://localhost:{port}  (OCR: {'aktif' if _resources()[4] else 'tidak tersedia'})")
    ThreadingHTTPServer(("127.0.0.1", port), LocalHandler).serve_forever()
