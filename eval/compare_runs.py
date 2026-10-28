"""
Bandingkan dua hasil eval/scan_typo.py: jumlah per kategori/status yang
di-highlight, lalu token yang berpindah kategori.

    .venv\\Scripts\\python eval\\compare_runs.py tmp\\runs\\baseline tmp\\runs\\fase1 [--moves 40]
"""

import argparse
import sys
from pathlib import Path

import pandas as pd


def _load(run: Path) -> pd.DataFrame:
    df = pd.read_csv(run / "candidates.csv", dtype=str, keep_default_na=False)
    df["key"] = df.file + "|" + df.page + "|" + df.word
    # Kata yang sama bisa muncul beberapa kali di satu halaman: beri nomor urut.
    df["key"] = df.key + "|" + df.groupby("key").cumcount().astype(str)
    return df


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--moves", type=int, default=40, help="Jumlah contoh perpindahan per pasangan kategori")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    before, after = _load(args.before), _load(args.after)
    table = pd.DataFrame(
        {
            "before": before.groupby(["category", "status", "highlighted"]).size(),
            "after": after.groupby(["category", "status", "highlighted"]).size(),
        }
    ).fillna(0).astype(int)
    table["delta"] = table.after - table.before
    print(table.to_string())
    for name, df in (("before", before), ("after", after)):
        print(f"{name}: {len(df)} kandidat, {(df.highlighted == '1').sum()} di-highlight")

    merged = before.merge(after, on="key", how="outer", suffixes=("_b", "_a"), indicator=True)
    merged["_merge"] = merged["_merge"].astype(str)
    merged = merged.fillna("")
    merged["from"] = merged.category_b.where(merged._merge != "right_only", "-") + "/" + merged.status_b
    merged["to"] = merged.category_a.where(merged._merge != "left_only", "-") + "/" + merged.status_a
    moved = merged[merged["from"] != merged["to"]]
    print(f"\n{len(moved)} kandidat berubah kategori/status")
    for (src, dst), group in moved.groupby(["from", "to"]):
        words = group.word_b.where(group.word_b != "", group.word_a).str.lower()
        sample = ", ".join(words.value_counts().head(args.moves).index)
        print(f"\n{src} -> {dst} ({len(group)}): {sample}")


if __name__ == "__main__":
    main()
