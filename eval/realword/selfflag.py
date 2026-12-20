"""
Laju "menandai diri sendiri" per pasangan confusion set pada korpus latih
(ngrams.pkl, sampel eval tidak ikut): bagian kemunculan kata di korpus yang
sudah ditandai REAL_WORD pada threshold tertentu. Laju tinggi berarti kedua kata
sama-sama lazim di konteks yang sama (kandidat dictionary/realword_exclude.txt),
atau korpus memang memuat typo itu. Hasil ke tmp/realword/selfflag.tsv.

    .venv\\Scripts\\python eval\\realword\\selfflag.py [THRESHOLD]
"""
import collections
import importlib.util
import pickle
import sys
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")
sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("td", ROOT / "typoDetectorV0.0.py")
td = importlib.util.module_from_spec(spec)
spec.loader.exec_module(td)
model = td.RealWordModel.load(ROOT / "dictionary")
theta = float(sys.argv[1]) if len(sys.argv) > 1 else td.REAL_WORD_THRESHOLD
with open(ROOT / "tmp" / "realword" / "ngrams.pkl", "rb") as fh:
    trigram = pickle.load(fh)["trigram"]

entries = [(key, count) for key, count in trigram.items() if key[1] in model.partners]
tokens, positions = [], []
for (l, w, r), _ in entries:
    positions.append(len(tokens) + 1)
    tokens += [l, w, r]
flagged = collections.Counter()
total = collections.Counter()
examples = collections.defaultdict(list)
for ((l, w, r), count), (_, best, margin) in zip(entries, model.margins(tokens, positions)):
    total[w] += count
    if margin >= theta:
        flagged[(w, best)] += count
        if len(examples[(w, best)]) < 3:
            examples[(w, best)].append(f"{l} [{w}] {r}")
all_flagged = sum(flagged.values())
print(f"theta {theta}: {all_flagged} dari {sum(total.values())} kemunculan korpus ditandai")
with open(ROOT / "tmp" / "realword" / "selfflag.tsv", "w", encoding="utf-8") as out:
    out.write("word\tbest\tflagged\ttotal\trate\texamples\n")
    for (w, best), n in flagged.most_common():
        out.write(f"{w}\t{best}\t{n}\t{total[w]}\t{n / total[w]:.4f}\t{' | '.join(examples[(w, best)])}\n")
for (w, best), n in flagged.most_common(70):
    print(f"{w:>14} -> {best:<14} {n:6} / {total[w]:7} ({n / total[w]:6.2%})  {examples[(w, best)][0]}")
