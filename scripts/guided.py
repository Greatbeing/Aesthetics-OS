#!/usr/bin/env python3
"""
guided.py — 欧拉先验在环里，指导生成（不再是事后筛选）

对照实验：
  A 盲采样：每代都随机采样，不看先验
  B 引导生成：先验指出哪一项不合格 → 按规则调对应的参数 → 下一代

如果先验真的能"指导"，B 的通过率应该显著高于 A。

规则表（这就是手写的"梯度"，替掉扩散模型里训练出来的 score 网络）：

  失败项            诊断                    该往哪调
  pc_kurtosis 低    结构弥散、没焦点        降抖动、降转向、加感知距离
  anisotropy 低     没有方向性（噪声/糊）    加感知距离、降转向、提速度
  anisotropy 高     过于平滑（塑料）        加抖动、加转向
  entropy 低        纹理太规整（塑料）      加抖动、加转向
  entropy 高        混沌无主                降抖动、降转向、加感知距离

用法：
  python scripts/guided.py --out guided-out --pop 12 --gens 4
"""
from __future__ import annotations
import argparse, json, random, subprocess, sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import euler_prior as EP

RANGES = {
    "sAngle": (0.20, 1.00),
    "sDist":  (2.0, 20.0),
    "turn":   (0.05, 1.00),
    "speed":  (1.00, 1.60),
    "dep":    (0.12, 0.50),
    "decay":  (0.860, 0.960),
    "jitter": (0.010, 0.350),
    "biasK":  (0.00, 0.70),
    # 机制维
    "mTangential": (0.00, 0.40),
    "mRadial":     (-0.50, 0.50),
    "mRepel":      (0.00, 1.00),
    "mAniso":      (0.00, 0.70),
    "mMod":        (0.00, 0.90),
}
MECH_KEYS = ["mTangential", "mRadial", "mRepel", "mAniso", "mMod"]
BIASES = ["none", "spiral", "quant"]
QS = [3.141592653589793 / 6, 3.141592653589793 / 4, 3.141592653589793 / 3]
ANCHORS = ["palette", "spectrum", "pc", "spiral", "gabor"]


def clamp(k, v):
    lo, hi = RANGES[k]
    return max(lo, min(hi, v))


def sample(rng: random.Random) -> dict:
    t = {
        **{k: rng.uniform(*RANGES[k]) for k in RANGES if k not in MECH_KEYS},
        "bias": rng.choice(BIASES),
        "q": rng.choice(QS),
        "anchor": rng.choice(ANCHORS),
        "hueOffset": rng.uniform(-10, 10),
        "lowSat": False,
    }
    # 机制稀疏：一半概率关掉，避免全开变一锅粥
    for k in MECH_KEYS:
        t[k] = 0.0 if rng.random() < 0.5 else rng.uniform(*RANGES[k])
    return t


# 每项失败 → (参数, 归一化步长) 的调整表；正负号表示加或减
# 步长以"参数取值范围的比例"计，便于各维可比
RULES = {
    # 结构弥散、没焦点 → 加"造焦点"的力（切向让粒子聚成漩涡、径向让它们朝中心收）
    "pc_kurtosis": {"jitter": -0.10, "turn": -0.10, "sDist": +0.12,
                    "mTangential": +0.18, "mRadial": +0.12},
    # 没方向性 → 各向异性扩散直接把晕染拉成笔触
    "anisotropy":  {"sDist": +0.12, "turn": -0.08, "speed": +0.06, "mAniso": +0.16},
    # 太规整（塑料） → 调制场和排斥都能打破规整
    "entropy":     {"jitter": +0.08, "turn": +0.08, "sDist": -0.06,
                    "mMod": +0.15, "mRepel": +0.12},
}
# 反向失败（超上界）要反向调
REVERSE = {
    "anisotropy":  {"jitter": +0.12, "turn": +0.10, "sDist": -0.10, "mAniso": -0.20},
    "entropy":     {"jitter": -0.12, "turn": -0.10, "sDist": +0.10,
                    "mMod": -0.15, "mRepel": -0.15},
    "pc_kurtosis": {"jitter": +0.08, "turn": +0.06,
                    "mTangential": -0.12, "mRadial": -0.10},
}

# 窗口上下界，用于判断是"太低"还是"太高"
WINDOWS = {
    "pc_kurtosis": EP.W_PC_KURT,
    "anisotropy":  EP.W_ANISO,
    "entropy":     EP.W_ENTROPY,
    "hue_R":       EP.W_HUE_R,
}


def adjust(theta: dict, failing: list[str], raw: dict, rng: random.Random) -> dict:
    t = dict(theta)
    for term in failing:
        if term not in RULES:
            continue
        lo, hi = WINDOWS[term][0], WINDOWS[term][1]
        val = raw.get(term)
        table = RULES[term] if (val is not None and val < lo) else REVERSE.get(term, RULES[term])
        for k, step in table.items():
            lo_k, hi_k = RANGES[k]
            t[k] = clamp(k, t[k] + step * (hi_k - lo_k) * rng.uniform(0.6, 1.4))
    return t


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="guided-out")
    ap.add_argument("--pop", type=int, default=12)
    ap.add_argument("--gens", type=int, default=4)
    ap.add_argument("--seed", type=int, default=20261208)
    ap.add_argument("--steps", type=int, default=400)
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(args.seed)

    # 两条线并行跑同一套参数空间，只差"看不看先验"。
    # 第 0 代必须共享参数**和种子**——只共享参数的话，种子不同就会出
    # 不同的图，起点差异是假差异（第一版就踩了这个坑：同参数却 1/10 vs 0/10）。
    initial = [{"theta": sample(rng), "seed": rng.randrange(2**32)} for _ in range(args.pop)]
    arms = {"A-blind": [dict(x) for x in initial], "B-guided": [dict(x) for x in initial]}

    history = {"A-blind": [], "B-guided": []}

    for gen in range(args.gens):
        for name, items in arms.items():
            gdir = out / f"{name}-g{gen}"
            jobs = [{"id": f"c{i}", "seed": it["seed"], "steps": args.steps, "params": it["theta"]}
                    for i, it in enumerate(items)]
            jobs_file = out / f"jobs-{name}-g{gen}.json"
            jobs_file.write_text(json.dumps(jobs), encoding="utf-8")
            subprocess.run(["node", str(HERE / "render_batch.mjs"), str(jobs_file), str(gdir)],
                           check=True, stdout=subprocess.DEVNULL)

            results = []
            for j in jobs:
                r = EP.prior_of(gdir / (j["id"] + ".png"))
                results.append({"theta": j["params"], "seed": j["seed"], "prior": r["prior"],
                                "terms": r["terms"], "raw": r["raw"],
                                "failing": EP.failing_terms(r)})
            passed = sum(1 for r in results if r["prior"] >= 0.999)
            mean = sum(r["prior"] for r in results) / len(results)
            history[name].append({"pass": passed, "n": len(results), "mean": round(mean, 3)})
            print(f"{name:9s} gen {gen}: 通过 {passed}/{len(results)}  平均先验 {mean:.3f}")

            if name == "B-guided":
                # 只保留最好的几个当父代，其余按失败项调整（手写的"梯度"）
                results.sort(key=lambda r: -r["prior"])
                elite = results[: max(2, args.pop // 3)]
                nxt = [{"theta": dict(e["theta"]), "seed": e["seed"]} for e in elite]
                while len(nxt) < args.pop:
                    ref = rng.choice(elite) if rng.random() < 0.6 else rng.choice(results)
                    nxt.append({"theta": adjust(ref["theta"], ref["failing"], ref["raw"], rng),
                                "seed": rng.randrange(2**32)})
                arms[name] = nxt
            else:
                arms[name] = [{"theta": sample(rng), "seed": rng.randrange(2**32)}
                              for _ in range(args.pop)]

    (out / "history.json").write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n===== 对照 =====")
    for name in ("A-blind", "B-guided"):
        h = history[name]
        first, last = h[0], h[-1]
        rate0 = first["pass"] / first["n"]
        rate1 = last["pass"] / last["n"]
        print(f"{name:9s} 首代通过率 {rate0:5.1%} → 末代 {rate1:5.1%}   "
              f"平均先验 {first['mean']:.3f} → {last['mean']:.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
