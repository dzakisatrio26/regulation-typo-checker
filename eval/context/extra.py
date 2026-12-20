"""
Seberapa sering pemeriksa konteks menemukan kembali typo kata sah yang dilewati
V2.8: butir positif benchmark sintetis (eval/realword, dokumen set "setel") yang
selisih skornya di antara LOWEST dan REAL_WORD_THRESHOLD.

    .venv\\Scripts\\python eval\\context\\extra.py [--limit 120]

Dipakai bersama angka tanda keliru alami dari run.py untuk memilih ambang kandidat
tambahan. Jawaban disimpan di cache yang sama dengan run.py.
"""

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run  # noqa: E402
from make_sheet import split_of  # noqa: E402

LOWEST = 1.0  # selisih skor terendah yang dicoba


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=120)
    parser.add_argument("--model", default=run.cc.DEFAULT_MODELS[0])
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    run.load_env()
    td, (dict_set, _, stemmer, _) = run.scan_typo._load()
    model = td.RealWordModel.load(ROOT / "dictionary")
    lines = (ROOT / "tmp" / "realword" / "benchmark.jsonl").read_text(encoding="utf-8").splitlines()
    found, zones = [], {"tertangkap V2.8": 0, "zona tambahan": 0, "di bawah ambang": 0}
    for item in map(json.loads, lines):
        if not item["label"] or split_of(item["doc"]) != "setel" or item["shown"] not in model.partners:
            continue
        _, best, margin = model.margins([item["left"], item["shown"], item["right"]], [1])[0]
        zone = ("tertangkap V2.8" if margin >= td.REAL_WORD_THRESHOLD else
                "zona tambahan" if margin >= LOWEST else "di bawah ambang")
        zones[zone] += 1
        if zone == "zona tambahan":
            sentence = " ".join(item["context_left"] + [f"«{item['shown']}»"] + item["context_right"])
            found.append({"id": f"sintetis-{item['id']}", "sentence": sentence, "word": item["shown"], "suggestion": best,
                          "margin": margin, "original": item["original"]})
    print(zones)
    data = pd.DataFrame(found[:args.limit])
    answers = run.ask(data, args.model, run.cache_path(args.model, run.cc.THINKING_LEVEL), run.cc.BATCH_SIZE, 6.0)
    valid = lambda word: td._is_dictionary_valid(word, dict_set, stemmer)
    data["muncul"] = [answers.get(r.id, [""])[0] == "typo" and td.usable_fix(r.word, answers[r.id][1], valid)
                      for r in data.itertuples()]
    data["tepat"] = [bool(r.muncul) and answers[r.id][1].lower() == r.original for r in data.itertuples()]
    for low in (1.0, 1.5, 2.0, 2.5, 3.0):
        part = data[data.margin >= low]
        print(f"selisih >= {low}: {len(part)} butir, ditemukan {part.muncul.mean():.1%}, perbaikan tepat {part.tepat.sum()}")


if __name__ == "__main__":
    main()
