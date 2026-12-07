#!/usr/bin/env python3
"""把 explore-out 里的候选拼成一张联络表（contact sheet），按分数排序。"""
import json, os, sys
from PIL import Image, ImageDraw

OUT = sys.argv[1] if len(sys.argv) > 1 else "explore-out"
COLS = int(sys.argv[2]) if len(sys.argv) > 2 else 8
THUMB_W = 320

man = json.load(open(os.path.join(OUT, "manifest.json"), encoding="utf-8"))
recs = sorted(man["all"], key=lambda r: -r["score"])

first = Image.open(os.path.join(OUT, recs[0]["file"]))
tw = THUMB_W
th = int(tw * first.height / first.width)
pad, label_h = 8, 26
rows = (len(recs) + COLS - 1) // COLS
sheet = Image.new("RGB", (COLS * (tw + pad) + pad, rows * (th + label_h + pad) + pad), (10, 10, 16))
draw = ImageDraw.Draw(sheet)

for i, r in enumerate(recs):
    p = os.path.join(OUT, r["file"])
    if not os.path.exists(p):
        continue
    im = Image.open(p).convert("RGB").resize((tw, th), Image.LANCZOS)
    cx = pad + (i % COLS) * (tw + pad)
    cy = pad + (i // COLS) * (th + label_h + pad)
    sheet.paste(im, (cx, cy))
    tag = f'{r["score"]:.2f}  {r["id"]}'
    draw.text((cx + 2, cy + th + 4), tag, fill=(200, 200, 210))

sheet_path = os.path.join(OUT, "contact-sheet.png")
sheet.save(sheet_path)
print(f"联络表：{sheet_path}  {sheet.width}x{sheet.height}  {len(recs)} 张")

# 分数分布，用来看搜索是否真的在爬坡
scores = [r["score"] for r in recs]
print(f"分数：最高 {max(scores):.3f}  中位 {scores[len(scores)//2]:.3f}  最低 {min(scores):.3f}")

# 按代看中位数
from collections import defaultdict
bygen = defaultdict(list)
for r in recs:
    bygen[r["gen"]].append(r["score"])
print("\n逐代（中位数 / 最高）：")
for g in sorted(bygen):
    s = sorted(bygen[g])
    print(f"  gen {g}: 中位 {s[len(s)//2]:.3f}  最高 {max(s):.3f}  样本 {len(s)}")

# 结构多样性：把指标做粗聚类，看搜索产出了几"种"图
def bucket(r):
    m = r["metrics"]
    return (round(m["lit"], 1), round(m["edge"], 1), round(m["coherence"], 1))
buckets = defaultdict(int)
for r in recs:
    buckets[bucket(r)] += 1
print(f"\n结构档位（lit/edge/coherence 粗分桶）：{len(buckets)} 种")
for k, v in sorted(buckets.items(), key=lambda x: -x[1])[:10]:
    print(f"  {k} -> {v} 张")
