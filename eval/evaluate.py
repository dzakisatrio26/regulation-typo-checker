"""
Hitung metrik sebuah run terhadap gold set yang sudah dianotasi.

eval/gold.csv adalah candidates.csv dari run baseline untuk subset dokumen,
dengan kolom `label` diisi manual:
- typo : kesalahan penulisan dokumen yang memang harus ditandai;
- fp   : bukan kesalahan (nama diri, istilah, ejaan lama yang wajar, dst.);
- ocr  : salah baca OCR (bukan kesalahan dokumen);
- kosong: belum dinilai (diabaikan).
Typo yang terlewat oleh baseline boleh ditambahkan sebagai baris baru
(file, page, word, label=typo).

    .venv\\Scripts\\python eval\\evaluate.py --gold eval\\gold.csv --run tmp\\runs\\fase1
"""

import argparse
import sys
from pathlib import Path

import pandas as pd

ISSUE_CATEGORIES = {"TYPO", "SPACING", "OCR_REVIEW"}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--gold", type=Path, required=True)
    parser.add_argument("--run", type=Path, required=True)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    gold = pd.read_csv(args.gold, dtype=str, keep_default_na=False)
    gold = gold[gold.label != ""]
    if gold.empty:
        print("Gold set belum dianotasi (kolom label kosong semua).")
        return
    run = pd.read_csv(args.run / "candidates.csv", dtype=str, keep_default_na=False)
    run = run[run.file.isin(set(gold.file))]
    flagged = run[(run.highlighted == "1") & run.category.isin(ISSUE_CATEGORIES)]
    flagged_keys = set(zip(flagged.file, flagged.page, flagged.word))

    typos = gold[gold.label == "typo"]
    hit = sum((f, p, w) in flagged_keys for f, p, w in zip(typos.file, typos.page, typos.word))
    labels = dict(zip(zip(gold.file, gold.page, gold.word), gold.label))
    judged = [labels[k] for k in flagged_keys if k in labels]
    true_pos = judged.count("typo")

    print(f"Dokumen: {gold.file.nunique()}, typo di gold: {len(typos)}")
    print(f"Recall typo  : {hit}/{len(typos)} = {hit / max(len(typos), 1):.1%}")
    print(f"Precision    : {true_pos}/{len(judged)} = {true_pos / max(len(judged), 1):.1%} (kandidat ternilai)")
    print(f"Tanda isu    : {len(flagged)} ({len(flagged) - len(judged)} belum dinilai)")
    missed = typos[[(f, p, w) not in flagged_keys for f, p, w in zip(typos.file, typos.page, typos.word)]]
    if len(missed):
        print("\nTypo terlewat:")
        print(missed[["file", "page", "word"]].to_string(index=False))


if __name__ == "__main__":
    main()
