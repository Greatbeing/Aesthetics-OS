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


# ── 谱 α 的正确测法 ────────────────────────────────────────────────
# 全局 FFT 的问题：这类图 60~70% 是近乎纯黑的留白，功率谱被"大片平坦区"
# 主导，α 反映的是纸白而不是笔触（euler_lens.spectrum 自己的注释也承认）。
# 掩膜法也不行——掩膜边缘会引入自己的频谱。
# 正解：在**有结构的局部块**上逐块测，取中位数。块内不需要掩膜。

def alpha_local(path: Path, size: int = 512, patch: int = 96, n_patch: int = 16) -> dict:
    a = EL._load_gray(path, size)
    H, W = a.shape
    # 用局部方差挑"有东西"的块：平坦留白方差接近 0
    step = patch // 2
    cands = []
    for y in range(0, H - patch + 1, step):
        for x in range(0, W - patch + 1, step):
            p = a[y:y+patch, x:x+patch]
            cands.append((float(p.var()), y, x))
    if not cands:
        return {"alpha_local": None, "patches": 0, "coverage": 0.0}
    cands.sort(key=lambda t: -t[0])

    import numpy as _np
    win = _np.outer(_np.hanning(patch), _np.hanning(patch))
    slopes, used = [], 0
    for var, y, x in cands[:n_patch * 3]:
        if var <= 1e-6:
            break
        p = a[y:y+patch, x:x+patch] * win
        F = _np.fft.fftshift(_np.fft.fft2(p))
        P = _np.abs(F) ** 2
        cy, cx = patch // 2, patch // 2
        yy, xx = _np.mgrid[0:patch, 0:patch]
        r = _np.sqrt((yy - cy) ** 2 + (xx - cx) ** 2).astype(int)
        # 取中频带：太低是块内直流/大结构，太高是像素噪声
        lo, hi = max(3, patch // 16), patch // 3
        prof = _np.bincount(r.ravel(), weights=P.ravel(), minlength=r.max() + 1)
        cnt = _np.bincount(r.ravel(), minlength=r.max() + 1)
        prof = prof[:hi + 1] / _np.maximum(cnt[:hi + 1], 1)
        f = _np.arange(len(prof))
        m = (f >= lo) & (f <= hi) & (prof > 0)
        if m.sum() < 4:
            continue
        sl = _np.polyfit(_np.log10(f[m]), _np.log10(prof[m]), 1)[0]
        slopes.append(sl)
        used += 1
        if used >= n_patch:
            break

    if not slopes:
        return {"alpha_local": None, "patches": used, "coverage": 0.0}
    slopes.sort()
    med = slopes[len(slopes) // 2]
    return {
        "alpha_local": round(-float(med), 3),   # 取负，使 α 与 euler_lens 同号（越大越陡）
        "patches": used,
        "coverage": round(used * patch * patch / (H * W), 3),
        "alpha_spread": round(float(slopes[-1] - slopes[0]), 3),
    }


# ── 先验的各项约束（数值来自 72 张实测样本的分布） ──────────────────
# PC 峰度：4~5 = 结构弥散（密网）；8 = 有焦点（漩涡）。窗口取 6~14。
W_PC_KURT = (6.0, 14.0, 2.0)
# 各向异性：太低=无方向（噪声/糊），太高=单一平滑渐变（塑料）。取 0.35~0.85。
W_ANISO   = (0.35, 0.85, 0.20)
# 方向熵：太低=塑料平滑，太高=混沌无主。取 0.45~0.80。
W_ENTROPY = (0.45, 0.80, 0.20)
# 色相相位 R：相位闭合程度。取 0.85~1.0。
W_HUE_R   = (0.85, 1.0, 0.15)
# 结构实质量（PC 特征像素占比）。这是补漏——前四项都是"纹理统计"，
# 几根稀薄白线也能同时满足：各向异性高、熵适中、峰度接近下界。
# 实测引导回路最好的那张（先验0.90）视觉上只是几根细线。
# 取 0.14~0.34：太少=空荡，太多=糊成墙纸。
W_FEATURE = (0.14, 0.34, 0.10)
# 谱 α：实测结论是**不适合进先验**。72 张的 alpha_local 中位 5.00（自然图像≈2），
# 且 g0-007 与 g0-021（一张好一张差）α 完全相同（5.24）——没有区分力。
# 笔画类图像的功率谱本就比照片陡得多，1/f 律是摄影先验，不适用这一类。
# 保留测量作为诊断项输出，但不参与合取判定。
W_ALPHA   = None


def prior_of(path: Path) -> dict:
    pc = EL.phase_congruency(path)
    gb = EL.gabor_orientation(path)
    hu = EL.hue_phases(path)
    try:
        loc = alpha_local(path)
    except Exception:
        loc = {"alpha_local": None}

    # 硬筛只用"测得住"的量。pc_kurtosis 被拿掉：它被当成"焦点"代理，
    # 但环形焦点会把相位一致性摊在一个圆上，峰度天然低——实测把最好看的
    # 那张金色螺旋（峰度 4.7）判成第 7 名，而密网（峰度 4.0）也没被它拦住。
    # 焦点/构图交给视觉模型成对比较，见 scripts/vision_judge.py。
    checks = {
        "anisotropy":  (window(gb["anisotropy"], *W_ANISO),  gb["anisotropy"]),
        "entropy":     (window(gb["orient_entropy"], *W_ENTROPY), gb["orient_entropy"]),
        "hue_R":       (window(hu["R"], *W_HUE_R), hu["R"]),
        "feature_frac":(window(pc["feature_frac"], *W_FEATURE), pc["feature_frac"]),
    }
    # 合取：任一项为 0 则整张不合格。这是"先验"该有的形状——
    # 它排除，而不是排名。
    score = 1.0
    for v, _ in checks.values():
        score *= v

    return {
        "file": path.name,
        "prior": round(score, 4),
        "terms": {k: round(v[0], 3) for k, v in checks.items()},
        "raw": {k: v[1] for k, v in checks.items()},
        "diag": {"pc_kurtosis": pc["kurtosis"], "pc_mean": pc["pc_mean"],
                 "alpha_local": loc.get("alpha_local")},
    }


def failing_terms(r: dict) -> list[str]:
    """哪些约束没满足（引导回路用它决定往哪调）"""
    return [k for k, v in r["terms"].items() if v < 0.999]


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
    print(f'{"文件":14s} {"先验":>6s}  {"PC峰度":>7s} {"各向":>5s} {"方向熵":>6s} {"色相R":>6s}  通过情况')
    for r in rows[:args.top]:
        t, w = r["terms"], r["raw"]
        marks = "".join("✓" if t[k] >= 0.999 else ("·" if t[k] > 0 else "✗")
                        for k in ("pc_kurtosis", "anisotropy", "entropy", "hue_R"))
        print(f'{r["file"]:14s} {r["prior"]:6.3f}  {w["pc_kurtosis"]:7.1f} '
              f'{w["anisotropy"]:5.2f} {w["entropy"]:6.3f} {w["hue_R"]:6.3f}  {marks}')

    n_pass = sum(1 for r in rows if r["prior"] > 0)
    print(f"\n通过全部约束：{n_pass}/{len(rows)} 张")
    print("（✓=在窗口内  ·=部分偏离  ✗=完全出界）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
