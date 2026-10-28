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

Dipakai sebagai Vercel Python Function (class `handler`), atau dijalankan
langsung untuk uji lokal - menyajikan public/index.html di http://localhost:8000:

    .\\.venv\\Scripts\\python api\\check.py
"""

import base64
import importlib.util
import json
import os
import re
import sys
import tempfile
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


def _load_detector():
    """Muat typoDetectorV0.0.py (nama file bertitik tidak bisa di-import biasa)."""
    spec = importlib.util.spec_from_file_location("typo_detector", ROOT / "typoDetectorV0.0.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


td = _load_detector()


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
    # TYPO_DISABLE_OCR=1 mensimulasikan lingkungan Vercel (tanpa Tesseract) saat uji lokal.
    ocr_enabled = not os.environ.get("TYPO_DISABLE_OCR")
    if ocr_enabled:
        try:
            td.pytesseract.get_tesseract_version()
        except Exception:
            ocr_enabled = False
    return dict_set, dict_list, categories, stemmer, ocr_enabled


def _safe_filename(raw: str) -> str:
    name = Path(raw.replace("\\", "/")).name or "dokumen.pdf"
    name = _UNSAFE_FILENAME_CHARS.sub("_", name)[:120]
    return name if name.lower().endswith(".pdf") else f"{name}.pdf"


def check_pdf(filename: str, data: bytes) -> dict:
    """Jalankan typo checker pada satu PDF (di folder sementara) dan kemas hasilnya."""
    dict_set, dict_list, categories, stemmer, ocr_enabled = _resources()
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        pdf_path = tmp_dir / filename
        pdf_path.write_bytes(data)
        output_dir = tmp_dir / "output"
        output_dir.mkdir()
        summary = td.process_pdf(
            pdf_path, output_dir, dict_set, dict_list, stemmer, categories, ocr_enabled=ocr_enabled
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
            result = check_pdf(filename, data)
        except Exception as exc:
            return self._send_json(500, {"error": f"Gagal memproses PDF: {exc}"})
        self._send_json(200, result)

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


class LocalHandler(handler):
    """Server uji lokal: GET / -> public/index.html, POST /api/check -> typo checker."""

    def do_GET(self):
        if urlparse(self.path).path not in ("/", "/index.html"):
            self.send_error(404)
            return
        body = (ROOT / "public" / "index.html").read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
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
