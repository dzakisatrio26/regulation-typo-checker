"""
Ukur pemeriksa konteks (V3) terhadap V2.8 pada butir berlabel
(tmp/context/sheet.csv dari make_sheet.py + eval/context/labels.csv).

    .venv\\Scripts\\python eval\\context\\run.py --split setel          # kirim yang belum dijawab, lalu ukur
    .venv\\Scripts\\python eval\\context\\run.py --split uji --report   # ukur dari cache saja

API key dibaca dari environment atau berkas .env di root repo (GEMINI_API_KEY).
Jawaban disimpan di tmp/context/answers/<model>-<versi prompt>.json, jadi pengukuran
yang terhenti karena kuota harian bisa dilanjutkan. Set "uji" tidak boleh dipakai
untuk menyusun prompt: ubah prompt hanya berdasarkan hasil set "setel".

Labelnya dibuat dua AI yang bekerja terpisah, bukan manusia; "ragu" dilaporkan terpisah.
"""

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "eval")]
import contextCheck as cc  # noqa: E402
import scan_typo  # noqa: E402

DATA = ROOT / "tmp" / "context"
TARGETS = {"typo tetap terlihat": 0.97, "fp tersembunyi": 0.60, "tambahan memang typo": 0.70}


def load_env() -> None:
    path = ROOT / ".env"
    for line in path.read_text(encoding="utf-8-sig").splitlines() if path.exists() else []:
        name, sep, value = line.partition("=")
        if sep and not name.lstrip().startswith("#"):
            os.environ.setdefault(name.strip(), value.strip().strip("\"'"))


def load_items(split: str) -> pd.DataFrame:
    sheet = pd.read_csv(DATA / "sheet.csv", encoding="utf-8-sig", keep_default_na=False)
    labels = pd.read_csv(Path(__file__).with_name("labels.csv"), keep_default_na=False)
    data = sheet.merge(labels, on="id", how="left", validate="one_to_one")
    if data.label.isna().any():
        sys.exit(f"{data.label.isna().sum()} butir belum berlabel: sheet.csv tidak cocok dengan labels.csv")
    td, _ = scan_typo._load()
    used = (data.kind == "tanda") | (pd.to_numeric(data.margin, errors="coerce") >= td.CONTEXT_EXTRA_THRESHOLD)
    return data[used] if split == "semua" else data[used & (data.split == split)]


def cache_path(model: str, thinking: str) -> Path:
    version = hashlib.sha1((cc.SYSTEM_PROMPT + json.dumps(cc.RESPONSE_SCHEMA) + thinking).encode("utf-8")).hexdigest()[:8]
    return DATA / "answers" / f"{model}-{version}.json"


def ask(data: pd.DataFrame, model: str, path: Path, batch: int, pause: float) -> dict:
    answers = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    todo = [r for r in data.itertuples() if r.id not in answers]
    print(f"{model}: {len(data) - len(todo)} dari cache, {len(todo)} dikirim")
    checker = cc.from_settings(os.environ.get("GEMINI_API_KEY", ""), model) if todo else None
    if checker is not None:  # pengukuran boleh menunggu lebih lama daripada halaman web
        checker.request_timeout, checker.total_timeout = 120.0, 300.0
    if todo and checker is None:
        sys.exit("GEMINI_API_KEY belum diisi (environment atau .env di root repo)")
    path.parent.mkdir(parents=True, exist_ok=True)
    for start in range(0, len(todo), batch):
        part = todo[start:start + batch]
        began = time.time()
        result = checker.judge([
            {"kalimat": r.sentence, "kata": r.sentence.partition("«")[2].partition("»")[0], "saran": r.suggestion}
            for r in part
        ])
        for r, verdict in zip(part, result.verdicts):
            if verdict is not None:
                answers[r.id] = [verdict.value, verdict.suggestion, verdict.reason]
        path.write_text(json.dumps(answers, ensure_ascii=False, indent=0), encoding="utf-8")
        print(f"  {start + len(part)}/{len(todo)} {time.time() - began:.1f} dtk {result.usage} {result.note}", flush=True)
        if result.note and all(verdict is None for verdict in result.verdicts):
            print("Berhenti; jalankan lagi nanti untuk melanjutkan.")
            break
        time.sleep(pause)
    return answers


def measure(data: pd.DataFrame, answers: dict) -> None:
    data = data.copy()
    td, (dict_set, _, stemmer, _) = scan_typo._load()
    valid = lambda word: td._is_dictionary_valid(word, dict_set, stemmer)
    data["nilai"] = [answers.get(i, [""])[0] for i in data.id]
    data["saran_llm"] = [answers.get(i, ["", ""])[1] for i in data.id]
    flags, extras = data[data.kind == "tanda"], data[data.kind == "tambahan"]
    print(f"\n{data.file.nunique()} dokumen, {len(flags)} tanda, {len(extras)} tambahan, "
          f"{(data.nilai == '').sum()} belum dinilai")
    print(pd.crosstab([data.kind, data.status, data.label], data.nilai).to_string())
    hidden = (flags.nilai == "benar") & (flags.status == "REVIEW")
    # Aturan yang sama dengan apply_context: tambahan perlu perbaikan yang sah dan ejaannya dekat.
    fits = [td.usable_fix(r.word, r.saran_llm, valid) for r in extras.itertuples()]
    added = extras[(extras.nilai == "typo") & fits]
    typo, fp = flags.label == "typo", flags.label == "fp"
    sure = added[added.label != "ragu"]
    rows = [
        ("typo tetap terlihat", (~hidden[typo]).sum(), typo.sum()),
        ("fp tersembunyi", hidden[fp].sum(), fp.sum()),
        ("  fp REVIEW tersembunyi", hidden[fp & (flags.status == "REVIEW")].sum(), (fp & (flags.status == "REVIEW")).sum()),
        ("tambahan memang typo", (sure.label == "typo").sum(), len(sure)),
        ("typo di antara tambahan yang ditemukan", (added.label == "typo").sum(), (extras.label == "typo").sum()),
        ("ragu tersembunyi (terpisah)", hidden[flags.label == "ragu"].sum(), (flags.label == "ragu").sum()),
    ]
    print()
    for name, good, total in rows:
        target = TARGETS.get(name.strip()) if not name.startswith(" ") else None
        share = good / total if total else float("nan")
        verdict = "" if target is None else f"  syarat >= {target:.0%}: {'LULUS' if total and share >= target else 'BELUM'}"
        print(f"{name:42} {good:4}/{total:<4} {share:6.1%}{verdict}")
    before = flags.label.value_counts()
    after = pd.concat([flags[~hidden], added]).label.value_counts()
    for name, counts in (("V2.8", before), ("V3.0", after)):
        sure_total = counts.get("typo", 0) + counts.get("fp", 0)
        print(f"{name}: {counts.sum()} tanda terlihat, presisi {counts.get('typo', 0) / sure_total:.1%} "
              f"(typo {counts.get('typo', 0)}, fp {counts.get('fp', 0)}, ragu {counts.get('ragu', 0)})")
    for title, wrong in (("typo yang tersembunyi", flags[hidden & typo]), ("fp yang bertahan", flags[~hidden & fp]),
                         ("tambahan keliru", added[added.label == "fp"])):
        print(f"\n== {title} ({len(wrong)})")
        for r in wrong.itertuples():
            around = r.sentence.partition("«")
            print(f"  {r.status:6} ...{around[0][-50:]}«{around[2][:55]}... | {r.suggestion} | {answers.get(r.id, ['', '', ''])[2]}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=("setel", "uji", "semua"), default="setel")
    parser.add_argument("--model", default=cc.DEFAULT_MODELS[0])
    parser.add_argument("--report", action="store_true", help="Ukur dari cache saja, tanpa permintaan")
    parser.add_argument("--batch", type=int, default=cc.BATCH_SIZE)
    parser.add_argument("--pause", type=float, default=6.0, help="Jeda antarpermintaan (batas per menit tingkat gratis)")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    load_env()
    data, path = load_items(args.split), cache_path(args.model, cc.THINKING_LEVEL)
    if args.report:
        answers = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    else:
        answers = ask(data, args.model, path, args.batch, args.pause)
    measure(data, answers)


if __name__ == "__main__":
    main()
