"""
Eksperimen kata-sah-tapi-salah (bagian B), langkah 4b: skor IndoBERT untuk
setiap butir benchmark. Dijalankan di venv terpisah (PyTorch CPU + transformers,
bukan dependensi proyek):

    tmp\\bertvenv\\Scripts\\python eval\\realword\\bert_score.py

Skor kandidat = pseudo-log-likelihood (PLL): jumlah log-probabilitas setiap
subtoken kandidat saat subtoken itu di-mask, dengan konteks +-12 kata. Untuk
setiap butir dihitung PLL kata yang tampil dan semua alternatifnya.
Model: indolem/indobert-base-uncased (lisensi MIT), disimpan di tmp/models.
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("HF_HOME", str(ROOT / "tmp" / "models"))

import torch  # noqa: E402
from transformers import AutoModelForMaskedLM, AutoTokenizer  # noqa: E402

# IndoLEM IndoBERT (MIT, fill-mask). indobenchmark/indobert-base-p1 tidak bisa dipakai:
# checkpoint-nya tanpa head masked-LM.
MODEL = "indolem/indobert-base-uncased"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=ROOT / "tmp" / "realword")
    parser.add_argument("--batch", type=int, default=64)
    parser.add_argument("--threads", type=int, default=8)
    parser.add_argument("--model", default=MODEL)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    torch.set_num_threads(args.threads)

    tokenizer = AutoTokenizer.from_pretrained(args.model)
    model, info = AutoModelForMaskedLM.from_pretrained(args.model, output_loading_info=True)
    # indobenchmark/indobert-base-p1 tidak menyertakan head MLM (cls.predictions.*
    # diinisialisasi acak), sehingga skornya tidak bermakna. Hentikan, jangan diam-diam.
    missing = [key for key in info["missing_keys"] if key.startswith("cls.predictions")]
    if missing:
        sys.exit(f"{args.model} tidak menyertakan head masked-LM ({', '.join(missing[:3])}...); pakai model fill-mask.")
    model.eval()
    items = [json.loads(line) for line in (args.data / "benchmark.jsonl").read_text(encoding="utf-8").splitlines()]
    ids_path = args.data / "bert_ids.json"  # dari run.py --write-bert-ids
    if ids_path.exists():
        wanted = set(json.loads(ids_path.read_text(encoding="utf-8"))["ids"])
        items = [item for item in items if item["id"] in wanted]

    # Satu urutan per (butir, kandidat, subtoken yang di-mask).
    encode = lambda words: tokenizer(" ".join(words), add_special_tokens=False)["input_ids"] if words else []
    jobs = []  # (item_id, candidate, input_ids, mask_position, true_id)
    for item in items:
        left, right = encode(item["context_left"]), encode(item["context_right"])
        for candidate in [item["shown"]] + item["alternatives"]:
            pieces = encode([candidate])
            ids = [tokenizer.cls_token_id] + left + pieces + right + [tokenizer.sep_token_id]
            start = 1 + len(left)
            for offset, true_id in enumerate(pieces):
                masked = list(ids)
                masked[start + offset] = tokenizer.mask_token_id
                jobs.append((item["id"], candidate, masked, start + offset, true_id))

    scores = {}
    started = time.time()
    with torch.no_grad():
        for begin in range(0, len(jobs), args.batch):
            batch = jobs[begin:begin + args.batch]
            width = max(len(job[2]) for job in batch)
            input_ids = torch.full((len(batch), width), tokenizer.pad_token_id)
            attention = torch.zeros((len(batch), width), dtype=torch.long)
            for row, job in enumerate(batch):
                input_ids[row, :len(job[2])] = torch.tensor(job[2])
                attention[row, :len(job[2])] = 1
            logits = model(input_ids=input_ids, attention_mask=attention).logits
            log_probs = torch.log_softmax(logits, dim=-1)
            for row, (item_id, candidate, _, position, true_id) in enumerate(batch):
                key = (item_id, candidate)
                scores[key] = scores.get(key, 0.0) + float(log_probs[row, position, true_id])
            if (begin // args.batch) % 20 == 0:
                print(f"{begin}/{len(jobs)} urutan, {time.time() - started:.0f} dtk", flush=True)
    elapsed = time.time() - started

    with open(args.data / "bert_scores.jsonl", "w", encoding="utf-8") as fh:
        for item in items:
            candidates = [item["shown"]] + item["alternatives"]
            fh.write(json.dumps({"id": item["id"], "pll": {c: scores[(item["id"], c)] for c in candidates}}) + "\n")
    timing = {"items": len(items), "forward_sequences": len(jobs), "seconds": round(elapsed, 1),
              "seconds_per_item": round(elapsed / len(items), 4), "threads": args.threads, "model": args.model}
    (args.data / "bert_timing.json").write_text(json.dumps(timing, indent=1), encoding="utf-8")
    print(timing)


if __name__ == "__main__":
    main()
