"""
Eksperimen kata-sah-tapi-salah (bagian B), langkah 4-5: bandingkan tiga metode
pada benchmark sintetis.

- trigram     : tandai kalau skor n-gram korpus alternatif terbaik >= skor kata
                yang tampil + theta;
- trigram+bert: kandidat trigram (threshold longgar) diverifikasi IndoBERT;
- bert        : IndoBERT saja pada semua posisi confusion set.

Threshold dipilih pada split A (dokumen genap) supaya alarm palsu <= target
per 1.000 kata, lalu recall dan alarm palsu dilaporkan pada split B. Alarm
palsu per 1.000 kata = laju tanda pada butir negatif x posisi confusion set per
1.000 kata (dari benchmark_stats.json).

    .venv\\Scripts\\python eval\\realword\\run.py
    .venv\\Scripts\\python eval\\realword\\run.py --compact   # model dictionary/ yang dipakai detektor

--compact menilai benchmark dengan RealWordModel dari typoDetectorV0.0.py
(model ringkas hasil build_ngrams.py --export), sehingga threshold yang
dikalibrasi sama persis dengan yang dipakai detektor (REAL_WORD_THRESHOLD).
"""

import argparse
import importlib.util
import json
import math
import pickle
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TARGETS = (2.0, 0.5, 0.1)  # alarm palsu per 1.000 kata
LAMBDA = 0.3
BERT_RANDOM_NEGATIVES = 4000


def trigram_scorer(ngrams: dict):
    unigram, bigram, trigram = ngrams["unigram"], ngrams["bigram"], ngrams["trigram"]

    def score(left: str, word: str, right: str) -> float:
        # Trigram persis, ditambah perkiraan dari dua bigram (kiri dan kanan).
        tri = trigram.get((left, word, right), 0)
        back = (bigram.get((left, word), 0) + 0.5) * (bigram.get((word, right), 0) + 0.5) / (unigram.get(word, 0) + 1)
        return math.log(tri + LAMBDA * back + 1e-3)

    return score


def margin(scores: dict, shown: str, alternatives: list) -> tuple:
    """(skor alternatif terbaik - skor kata yang tampil, alternatif terbaik)."""
    if not alternatives:
        return -math.inf, ""
    best = max(alternatives, key=lambda alt: scores[alt])
    return scores[best] - scores[shown], best


def evaluate(items: list, flag, positions_per_1000: float) -> dict:
    positives = [item for item in items if item["label"]]
    negatives = [item for item in items if not item["label"]]
    hits = [item for item in positives if flag(item)]
    false = sum(1 for item in negatives if flag(item))
    return {
        "recall": len(hits) / max(len(positives), 1),
        "correct_suggestion": sum(item["best"] == item["original"] for item in hits) / max(len(hits), 1),
        "false_alarm_per_1000": false / max(len(negatives), 1) * positions_per_1000,
        "flags_negative": false,
        "n_pos": len(positives),
        "n_neg": len(negatives),
    }


def calibrate(items: list, key: str, target: float, positions_per_1000: float, extra=lambda item: True):
    """Threshold terkecil pada split A yang alarm palsunya <= target."""
    candidates = sorted({item[key] for item in items if key in item and math.isfinite(item[key])})
    for threshold in candidates:
        result = evaluate(items, lambda item: extra(item) and item.get(key, -math.inf) >= threshold, positions_per_1000)
        if result["false_alarm_per_1000"] <= target:
            return threshold
    return math.inf


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=ROOT / "tmp" / "realword")
    parser.add_argument("--report", type=Path, default=ROOT / "tmp" / "realword" / "results.json")
    parser.add_argument("--write-bert-ids", action="store_true", help="Tulis bert_ids.json untuk bert_score.py lalu keluar")
    parser.add_argument("--compact", action="store_true", help="pakai model ringkas dictionary/ (RealWordModel)")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    items = [json.loads(line) for line in (args.data / "benchmark.jsonl").read_text(encoding="utf-8").splitlines()]
    stats = json.loads((args.data / "benchmark_stats.json").read_text(encoding="utf-8"))
    per_1000 = stats["positions_per_1000_words"]
    model = None
    if args.compact:
        spec = importlib.util.spec_from_file_location("typo_detector", ROOT / "typoDetectorV0.0.py")
        td = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(td)
        model = td.RealWordModel.load(ROOT / "dictionary")
    else:
        with open(args.data / "ngrams.pkl", "rb") as fh:
            score = trigram_scorer(pickle.load(fh))
    bert_path = args.data / "bert_scores.jsonl"
    bert, bert_random = {}, set()
    if (args.data / "bert_ids.json").exists():
        bert_random = set(json.loads((args.data / "bert_ids.json").read_text(encoding="utf-8"))["random_negatives"])
    if bert_path.exists() and not args.write_bert_ids:
        bert = {row["id"]: row["pll"] for row in map(json.loads, bert_path.read_text(encoding="utf-8").splitlines())}

    for item in items:
        if model is not None:
            if item["shown"] in model.partners:
                _, item["best"], item["tri"] = model.margins([item["left"], item["shown"], item["right"]], [1])[0]
            else:
                item["tri"], item["best"] = -math.inf, ""
        else:
            candidates = [item["shown"]] + item["alternatives"]
            trigram_scores = {c: score(item["left"], c, item["right"]) for c in candidates}
            item["tri"], item["best"] = margin(trigram_scores, item["shown"], item["alternatives"])
        if item["id"] in bert:
            item["bert"], item["bert_best"] = margin(bert[item["id"]], item["shown"], item["alternatives"])
    split_a = [item for item in items if item["split"] == "A"]
    split_b = [item for item in items if item["split"] == "B"]

    if args.write_bert_ids:
        # IndoBERT mahal: nilai semua positif, semua butir yang lolos saringan trigram
        # longgar, dan BERT_RANDOM_NEGATIVES negatif acak (untuk mengukur IndoBERT saja).
        loose = calibrate(split_a, "tri", max(TARGETS) * 10, per_1000)
        negatives = [item for item in items if not item["label"]]
        random_ids = {item["id"] for item in negatives[:BERT_RANDOM_NEGATIVES]}  # benchmark sudah diacak
        ids = sorted(item["id"] for item in items
                     if item["label"] or item["tri"] >= loose or item["id"] in random_ids)
        (args.data / "bert_ids.json").write_text(json.dumps({"ids": ids, "random_negatives": sorted(random_ids),
                                                              "loose_threshold": loose}), encoding="utf-8")
        print(f"{len(ids)} butir untuk IndoBERT (saringan trigram longgar >= {loose:.2f})")
        return

    results = []
    for target in TARGETS:
        theta = calibrate(split_a, "tri", target, per_1000)
        row = {"method": "trigram", "target": target, "threshold": theta,
               **evaluate(split_b, lambda item, t=theta: item["tri"] >= t, per_1000)}
        results.append(row)
        if bert:
            # IndoBERT saja: hanya positif + negatif acak (negatif lain tidak dinilai IndoBERT).
            sampled = lambda rows: [item for item in rows if item["label"] or item["id"] in bert_random]
            tau = calibrate(sampled(split_a), "bert", target, per_1000)
            results.append({"method": "bert", "target": target, "threshold": tau,
                            **evaluate(sampled(split_b), lambda item, t=tau: item.get("bert", -math.inf) >= t, per_1000)})
            # Saringan trigram longgar (target 10x), IndoBERT memutuskan; semua butir yang lolos saringan dinilai.
            loose = calibrate(split_a, "tri", target * 10, per_1000)
            gate = lambda item, t=loose: item["tri"] >= t
            tau2 = calibrate(split_a, "bert", target, per_1000, extra=gate)
            share = sum(gate(item) for item in items) / len(items)
            results.append({"method": "trigram+bert", "target": target, "threshold": [loose, tau2],
                            "bert_share": round(share, 3),
                            **evaluate(split_b, lambda item, t=tau2: gate(item) and item.get("bert", -math.inf) >= t,
                                       per_1000)})

    print(f"benchmark: {stats}")
    print(f"{'metode':14} {'target':>6} {'recall':>7} {'saran benar':>12} {'alarm palsu/1000':>17} {'n+':>4} {'n-':>4}")
    for row in results:
        print(f"{row['method']:14} {row['target']:>6} {row['recall']:>7.1%} {row['correct_suggestion']:>12.1%} "
              f"{row['false_alarm_per_1000']:>17.2f} {row['n_pos']:>4} {row['n_neg']:>4}")

    # Contoh untuk penilaian manual (target tengah).
    theta = next(row["threshold"] for row in results if row["method"] == "trigram" and row["target"] == TARGETS[1])
    hits = [item for item in split_b if item["label"] and item["tri"] >= theta][:12]
    misses = [item for item in split_b if item["label"] and item["tri"] < theta][:12]
    false = [item for item in split_b if not item["label"] and item["tri"] >= theta][:12]
    show = lambda item: f"...{' '.join(item['context_left'][-4:])} [{item['shown']}->{item['best']}] {' '.join(item['context_right'][:4])}..."
    examples = {"hits": [show(i) for i in hits], "misses": [show(i) for i in misses], "false_alarms": [show(i) for i in false]}
    for name, rows in examples.items():
        print(f"\n{name}:")
        for line in rows:
            print("  ", line)
    args.report.write_text(json.dumps({"stats": stats, "results": results, "examples": examples}, indent=1,
                                      ensure_ascii=False, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
