#!/usr/bin/env python3
"""
euler_prior.py — 欧拉先验：把「好不好」写成约束关系，而不是某一项的极值

背景：上一轮用 edge 密度打分，结果是密集黄网第一、好看的漩涡排不进前列。
根因不是指标算错了，是**最大化单一量**这件事本身就错——那会把画面推向
该项的极值（边缘越多越好 → 糊成细密网格）。

欧拉公式 e^(iθ)=cosθ+i·sinθ 给的是一组**关系**，不是一组成绩：
  1. 相位闭合：色相相位 R → 1（单一主导相位族，不是色彩混乱）
  2. 对偶：色相应落在锚点及其 +π 补色上（已在配色教义里）
  3. 谱律：1/f^α，但必须只在「有笔触的区域」上测（含留白则 α 失真）
  4. 相位一致性：结构要**集中**（峰度高）→ 构图成立；弥散 = 无焦点
  5. 方向谱：方向熵要落在**中段**——太低是塑料平滑，太高是混沌无主

第 4、5 条是这次的关键纠正：项目原来把「方向熵高 = 自然 = 好」当成判据，
但实测最好看的那张（漩涡）方向熵最低、PC 峰度最高。
熵高只是「纹理自然」，不等于「构图成立」。所以这两项都必须是**窗口**，
不是越大越好。

用法：
  python scripts/euler_prior.py explore-out
  python scripts/euler_prior.py explore-out --top 12
"""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import euler_lens as EL


def window(x: float, lo: float, hi: float, soft: float = 0.15) -> float:
    """软窗口：在 [lo,hi] 内为 1，两侧按 soft 平滑衰减到 0。"""
    if x is None:
        return 0.0
    if lo <= x <= hi:
        return 1.0
    if x < lo:
        return max(0.0, 1.0 - (lo - x) / soft)
    return max(0.0, 1.0 - (x - hi) / soft)


# ── 先验的各项约束（数值来自 72 张实测样本的分布） ──────────────────
# PC 峰度：4~5 = 结构弥散（密网）；8 = 有焦点（漩涡）。窗口取 6~14。
W_PC_KURT = (6.0, 14.0, 2.0)
# 各向异性：太低=无方向（噪声/糊），太高=单一平滑渐变（塑料）。取 0.35~0.85。
W_ANISO   = (0.35, 0.85, 0.20)
# 方向熵：太低=塑料平滑，太高=混沌无主。取 0.45~0.80。
W_ENTROPY = (0.45, 0.80, 0.20)
# 色相相位 R：相位闭合程度。取 0.85~1.0。
W_HUE_R   = (0.85, 1.0, 0.15)
# 谱 α：只在笔触区域测才有意义；当前测法被留白污染，仅作弱约束。
W_ALPHA   = (1.2, 3.0, 1.0)


def prior_of(path: Path) -> dict:
    pc = EL.phase_congruency(path)
    gb = EL.gabor_orientation(path)
    hu = EL.hue_phases(path)
    sp = EL.spectrum(path)

    terms = {
        "pc_kurtosis": (window(pc["kurtosis"], *W_PC_KURT), pc["kurtosis"]),
        "anisotropy":  (window(gb["anisotropy"], *W_ANISO),  gb["anisotropy"]),
        "entropy":     (window(gb["orient_entropy"], *W_ENTROPY), gb["orient_entropy"]),
        "hue_R":       (window(hu["R"], *W_HUE_R), hu["R"]),
        "alpha":       (window(sp["alpha"], *W_ALPHA), sp["alpha"]),
    }
    # 合取：任一项为 0 则整张不合格。这是"先验"该有的形状——
    # 它排除，而不是排名。
    score = 1.0
    for v, _ in terms.values():
        score *= v

    return {
        "file": path.name,
        "prior": round(score, 4),
        "terms": {k: round(v[0], 3) for k, v in terms.items()},
        "raw": {k: v[1] for k, v in terms.items()},
        "flat_frac": sp["flat_frac"],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    d = Path(args.dir)
    files = sorted(p for p in d.glob("*.png")
                   if not p.name.startswith(("contact", "families", "sheet", "final-")))
    if not files:
        print(f"⛔ {d} 里没有候选图", file=sys.stderr)
        return 1

    rows = []
    for i, p in enumerate(files):
        try:
            rows.append(prior_of(p))
        except Exception as e:
            print(f"  跳过 {p.name}: {e}", file=sys.stderr)
        if (i + 1) % 12 == 0:
            print(f"  ... {i+1}/{len(files)}", file=sys.stderr)

    rows.sort(key=lambda r: -r["prior"])

    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0

    print(f"\n共 {len(rows)} 张。先验分数（合取，任一项为 0 即不合格）")
    print(f'{"文件":14s} {"先验":>6s}  {"PC峰度":>7s} {"各向":>5s} {"方向熵":>6s} {"色相R":>6s} {"谱α":>5s}  各项通过情况')
    for r in rows[:args.top]:
        t = r["terms"]
        marks = "".join("✓" if v >= 0.999 else ("·" if v > 0 else "✗")
                        for v in (t["pc_kurtosis"], t["anisotropy"], t["entropy"], t["hue_R"], t["alpha"]))
        print(f'{r["file"]:14s} {r["prior"]:6.3f}  {r["raw"]["pc_kurtosis"]:7.1f} '
              f'{r["raw"]["anisotropy"]:5.2f} {r["raw"]["entropy"]:6.3f} {r["raw"]["hue_R"]:6.3f} '
              f'{r["raw"]["alpha"]:5.2f}  {marks}')

    n_pass = sum(1 for r in rows if r["prior"] > 0)
    print(f"\n通过全部约束：{n_pass}/{len(rows)} 张")
    print("（✓=在窗口内  ·=部分偏离  ✗=完全出界）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
