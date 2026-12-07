#!/usr/bin/env python3
"""
tournament.py — 两段式选择：欧拉先验硬筛 + 视觉模型成对精排

分工：
  · 欧拉先验（快、局部、可解释）负责**硬筛**——排除塑料/混沌/密网/空荡。
    它测的是局部纹理统计，够快，适合大批量过。
  · 视觉模型（慢、全局）负责**精排**——成对比较构图。
    绝对打分会被压缩（实测三张不同质量的图都给 0.63），但成对比较判别力强。

为什么需要两段：先验的合取乘积在单项轻微出界时仍给 0.9 分，排序分辨率不够；
而视觉模型逐对调用太慢，不能拿来筛全部候选。两段刚好互补。

用法：
  python scripts/tournament.py guided-out/B-guided-g3/*.png
  python scripts/tournament.py --top 8 --model google/models/gemini-3.5-flash *.png
"""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import euler_prior as EP
import vision_judge as VJ


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("images", nargs="+")
    ap.add_argument("--top", type=int, default=8, help="先验硬筛后进入淘汰赛的张数")
    ap.add_argument("--model", default=VJ.DEFAULT_MODEL)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    files = [Path(p) for p in args.images if Path(p).is_file()]
    if len(files) < 2:
        print("至少需要 2 张图", file=sys.stderr)
        return 1

    # ── 第一段：欧拉先验硬筛 ──────────────────────────────────────
    print(f"第一段：欧拉先验筛 {len(files)} 张 ...")
    scored = []
    for f in files:
        try:
            r = EP.prior_of(f)
            scored.append((r["prior"], f, r))
        except Exception as e:
            print(f"  跳过 {f.name}: {e}", file=sys.stderr)
    scored.sort(key=lambda t: -t[0])
    n_pass = sum(1 for s, _, _ in scored if s >= 0.999)
    print(f"  通过全部约束 {n_pass}/{len(scored)}")
    for s, f, r in scored[:args.top]:
        print(f"    {s:.3f}  {f.name}  峰度={r['raw']['pc_kurtosis']:.1f} "
              f"各向={r['raw']['anisotropy']:.2f} 熵={r['raw']['entropy']:.3f}")

    bracket = [f for _, f, _ in scored[:args.top]]

    # ── 第二段：视觉模型成对淘汰赛 ────────────────────────────────
    print(f"\n第二段：视觉模型成对精排 {len(bracket)} 张 ...")
    log = []
    rnd = 0
    while len(bracket) > 1:
        rnd += 1
        nxt = []
        print(f"  第 {rnd} 轮（{len(bracket)} 张）")
        for i in range(0, len(bracket) - 1, 2):
            a, b = bracket[i], bracket[i+1]
            try:
                r1 = VJ.judge_pair(a, b, args.model, swap=False)
                r2 = VJ.judge_pair(a, b, args.model, swap=True)
                agree = r1["winner"] == r2["winner"]
                win = a if r1["winner"] == a.name else b
                if not agree:
                    # 位置偏好或真的接近 → 用 margin 之和判，仍不一致则保留先验分高的
                    pa = next(s for s, f, _ in scored if f == a)
                    pb = next(s for s, f, _ in scored if f == b)
                    win = a if pa >= pb else b
                print(f"    {a.name} vs {b.name} → {win.name}"
                      f"  (margin {r1['margin']}/{r2['margin']}{'' if agree else ' 不一致'})")
                log.append({"a": a.name, "b": b.name, "winner": win.name,
                            "margin": [r1["margin"], r2["margin"]], "agree": agree,
                            "reason": r1["reason"]})
                nxt.append(win)
            except Exception as e:
                print(f"    比较失败 {a.name} vs {b.name}: {e}", file=sys.stderr)
                nxt.append(a)
        if len(bracket) % 2 == 1:
            nxt.append(bracket[-1])
        bracket = nxt

    champion = bracket[0]
    print(f"\n冠军：{champion.name}")

    if args.out:
        Path(args.out).write_text(json.dumps({
            "prior_stage": [{"file": f.name, "prior": s} for s, f, _ in scored],
            "bracket": log, "champion": champion.name,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"记录：{args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
