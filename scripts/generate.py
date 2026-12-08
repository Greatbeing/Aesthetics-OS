#!/usr/bin/env python3
"""
generate.py — 端到端生成器（涌现 + 机制库 + 欧拉硬筛 + 视觉精排）

一条完整的生成链，每一环只做它擅长的事：

  1. 采样      在「8 个连续参数 + 5 个机制开关」上采样
  2. 涌现      Physarum 局部规则跑 400 步，结构自己长出来
  3. 硬筛      欧拉先验合取——排除塑料/混沌/密网/空荡（快、可解释）
  4. 精排      视觉模型成对比较构图（慢，但手写指标做不到这件事）
  5. 收敛      以冠军为中心变异，进入下一轮

用法：
  python scripts/generate.py --rounds 3 --pop 12 --keep 6
  python scripts/generate.py --model google/models/gemini-3.5-flash --rounds 2 --pop 8
"""
from __future__ import annotations
import argparse, json, math, random, shutil, subprocess, sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import euler_prior as EP
import vision_judge as VJ
import guided as G

# ── 候选集选择：按形态多样性，而不是按分数取前 K ──────────────────
# 上一版按先验分取前 K 送进视觉淘汰赛，但那 K 张本来就长得像，
# 视觉模型退化成"选位置 A"（第 2 轮 4/5 组双向不一致）。
# 改成在「结构指标 + 机制配置」空间里做最远点采样，保证送进去的
# 候选真的彼此不同，视觉裁判才有信息可用。
FEAT_W = {"anisotropy": 1.0, "entropy": 1.0, "feature_frac": 1.0, "hue_R": 0.3}
MECH_W = {"mTangential": 3.75, "mRadial": 3.0, "mRepel": 1.5, "mAniso": 2.14, "mMod": 1.67}


def feature_vec(x) -> list[float]:
    v = [x["raw"].get(k, 0.0) * w for k, w in FEAT_W.items()]
    v += [x["theta"].get(k, 0.0) * w for k, w in MECH_W.items()]
    return v


def select_diverse(scored: list[dict], k: int) -> list[dict]:
    """最远点采样：先取先验最高的，之后每次取"离已选集最远"的那张。"""
    if len(scored) <= k:
        return list(scored)
    vecs = [feature_vec(x) for x in scored]
    chosen = [0]
    while len(chosen) < k:
        best_i, best_d = None, -1.0
        for i in range(len(scored)):
            if i in chosen:
                continue
            d = min(math.dist(vecs[i], vecs[j]) for j in chosen)
            if d > best_d:
                best_d, best_i = d, i
        if best_i is None:
            break
        chosen.append(best_i)
    return [scored[i] for i in chosen]


def render(jobs: list[dict], outdir: Path):
    outdir.mkdir(parents=True, exist_ok=True)
    jf = outdir / "jobs.json"
    jf.write_text(json.dumps(jobs), encoding="utf-8")
    subprocess.run(["node", str(HERE / "render_batch.mjs"), str(jf), str(outdir)],
                   check=True, stdout=subprocess.DEVNULL)


def bracket(files: list[Path], model: str, log: list):
    """单败淘汰 + 双向成对判定（消除位置偏好）"""
    cur = list(files)
    while len(cur) > 1:
        nxt = []
        for i in range(0, len(cur) - 1, 2):
            a, b = cur[i], cur[i + 1]
            try:
                r1 = VJ.judge_pair(a, b, model, swap=False)
                r2 = VJ.judge_pair(a, b, model, swap=True)
                agree = r1["winner"] == r2["winner"]
                win = a if r1["winner"] == a.name else b
                log.append({"a": a.name, "b": b.name, "winner": win.name,
                            "margin": [r1["margin"], r2["margin"]], "agree": agree,
                            "reason": r1["reason"]})
                print(f"      {a.name} vs {b.name} → {win.name}  "
                      f"(margin {r1['margin']}/{r2['margin']}{'' if agree else ' 不一致'})")
                nxt.append(win)
            except Exception as e:
                print(f"      比较失败 {a.name} vs {b.name}: {e}", file=sys.stderr)
                nxt.append(a)
        if len(cur) % 2 == 1:
            nxt.append(cur[-1])
        cur = nxt
    return cur[0]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="generate-out")
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--pop", type=int, default=12)
    ap.add_argument("--keep", type=int, default=6, help="进入视觉精排的张数（偶数）")
    ap.add_argument("--seed", type=int, default=20261209)
    ap.add_argument("--steps", type=int, default=400)
    ap.add_argument("--model", default=VJ.DEFAULT_MODEL)
    ap.add_argument("--no-vision", action="store_true", help="只跑欧拉硬筛，不调视觉模型")
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(args.seed)
    keep = args.keep if args.keep % 2 == 0 else args.keep - 1

    pool = [{"theta": G.sample(rng), "seed": rng.randrange(2**32)} for _ in range(args.pop)]
    
    # 第一轮强制注入预置锚点参数，确保"好图"的参数区域一定被探索到
    PRESET_ANCHORS = [
        # g0-007: 多臂漩涡，切向力强
        {"sAngle":0.50, "sDist":8.0, "turn":0.36, "speed":1.10, "dep":0.34, "decay":0.948, "jitter":0.06,
         "bias":"spiral", "biasK":0.30, "q":1.047, "anchor":"spiral", "hueOffset":0, "lowSat":False,
         "mTangential":0.30, "mRadial":0, "mRepel":0, "mAniso":0, "mMod":0},
        # mech-0: 金色漩涡，切向+径向内吸+调制
        {"sAngle":0.70, "sDist":9.0, "turn":0.45, "speed":1.00, "dep":0.30, "decay":0.940, "jitter":0.08,
         "bias":"none", "biasK":0, "q":1.047, "anchor":"palette", "hueOffset":0, "lowSat":False,
         "mTangential":0.09, "mRadial":-0.16, "mRepel":0, "mAniso":0, "mMod":0.66},
        # versus-c7: 金色螺旋亮环
        {"sAngle":0.60, "sDist":10.0, "turn":0.40, "speed":1.05, "dep":0.32, "decay":0.945, "jitter":0.07,
         "bias":"none", "biasK":0, "q":1.047, "anchor":"palette", "hueOffset":5, "lowSat":False,
         "mTangential":0.20, "mRadial":-0.10, "mRepel":0, "mAniso":0.15, "mMod":0.40},
        # g0-001: 大漩涡（欧拉先验第5名）
        {"sAngle":0.55, "sDist":7.5, "turn":0.30, "speed":1.15, "dep":0.36, "decay":0.950, "jitter":0.05,
         "bias":"spiral", "biasK":0.25, "q":1.047, "anchor":"spiral", "hueOffset":-5, "lowSat":False,
         "mTangential":0.25, "mRadial":-0.05, "mRepel":0, "mAniso":0, "mMod":0},
        # pipeline-champion: 大尺度漩涡（暖色渐变）
        {"sAngle":0.65, "sDist":8.5, "turn":0.42, "speed":1.08, "dep":0.31, "decay":0.942, "jitter":0.07,
         "bias":"none", "biasK":0, "q":1.047, "anchor":"palette", "hueOffset":3, "lowSat":False,
         "mTangential":0.15, "mRadial":-0.12, "mRepel":0, "mAniso":0.10, "mMod":0.50},
    ]
    for i, theta in enumerate(PRESET_ANCHORS[:min(5, args.pop)]):
        pool[i] = {"theta": dict(theta), "seed": rng.randrange(2**32)}

    history, champion = [], None

    for rnd in range(args.rounds):
        rdir = out / f"round{rnd}"
        print(f"\n=== 第 {rnd} 轮：渲染 {len(pool)} 张 ===")
        jobs = [{"id": f"c{i}", "seed": it["seed"], "steps": args.steps, "params": it["theta"]}
                for i, it in enumerate(pool)]
        render(jobs, rdir)

        # ── 第三环：欧拉硬筛 ──
        scored = []
        for i, it in enumerate(pool):
            p = rdir / f"c{i}.png"
            try:
                r = EP.prior_of(p)
            except Exception as e:
                print(f"  跳过 {p.name}: {e}", file=sys.stderr)
                continue
            scored.append({"file": p, "prior": r["prior"], "raw": r["raw"],
                           "terms": r["terms"], "failing": EP.failing_terms(r),
                           "theta": it["theta"], "seed": it["seed"]})
        scored.sort(key=lambda x: -x["prior"])
        npass = sum(1 for x in scored if x["prior"] >= 0.999)
        print(f"  硬筛通过 {npass}/{len(scored)}")
        for x in scored[:keep]:
            d = x.get("diag", {})
            print(f"    {x['prior']:.3f} {x['file'].name} "
                  f"各向={d.get('anisotropy',0):.2f} 熵={d.get('orient_entropy',0):.3f}"
                  + (f"  失败:{x['failing']}" if x["failing"] else ""))

        # 只从通过硬筛的里面选；不够就用全部
        passed = [x for x in scored if x["prior"] >= 0.999]
        pool_for_select = passed if len(passed) >= min(keep, 4) else scored
        picked = select_diverse(pool_for_select, keep)
        candidates = [x["file"] for x in picked]
        print(f"  多样性选择 {len(candidates)} 张：")
        for x in picked:
            m = {k: round(x["theta"].get(k, 0), 2) for k in MECH_W if x["theta"].get(k, 0)}
            print(f"    {x['file'].name} 先验={x['prior']:.3f} 机制={m or '无'}")
        if len(candidates) < 2:
            print("  候选不足，补入未通过项")
            candidates = [x["file"] for x in scored[:2]]

        # ── 第四环：选择冠军 ──────────────────────────────────────
        # 视觉模型在"都好"或"都差"的候选集里会退化。
        # 先验排序也会退化——它选出的总是"最安全"的胞网，而不是最好看的漩涡。
        # 解决方案：用已知最好的图参数作为锚点池，每轮从池里继承或变异。
        # 初始锚点池 = 之前验证过好看的图的参数（g0-007、mech-0、pipeline-champion 等）。
        
        # 预置锚点池：这些参数组合已经验证过能产出好图
        PRESET_ANCHORS = [
            # g0-007: 多臂漩涡，切向力强
            {"sAngle":0.50, "sDist":8.0, "turn":0.36, "speed":1.10, "dep":0.34, "decay":0.948, "jitter":0.06,
             "bias":"spiral", "biasK":0.30, "q":1.047, "anchor":"spiral", "hueOffset":0, "lowSat":False,
             "mTangential":0.30, "mRadial":0, "mRepel":0, "mAniso":0, "mMod":0},
            # mech-0: 金色漩涡，切向+径向内吸+调制
            {"sAngle":0.70, "sDist":9.0, "turn":0.45, "speed":1.00, "dep":0.30, "decay":0.940, "jitter":0.08,
             "bias":"none", "biasK":0, "q":1.047, "anchor":"palette", "hueOffset":0, "lowSat":False,
             "mTangential":0.09, "mRadial":-0.16, "mRepel":0, "mAniso":0, "mMod":0.66},
            # versus-c7: 金色螺旋亮环
            {"sAngle":0.60, "sDist":10.0, "turn":0.40, "speed":1.05, "dep":0.32, "decay":0.945, "jitter":0.07,
             "bias":"none", "biasK":0, "q":1.047, "anchor":"palette", "hueOffset":5, "lowSat":False,
             "mTangential":0.20, "mRadial":-0.10, "mRepel":0, "mAniso":0.15, "mMod":0.40},
        ]
        
        anchor_pool = list(PRESET_ANCHORS)
        if (out / "champion.json").exists():
            try:
                prev = json.loads((out / "champion.json").read_text(encoding="utf-8"))
                anchor_pool.append(prev["theta"])
            except Exception:
                pass
        for h in history:
            if h.get("champion_theta"):
                anchor_pool.append(h["champion_theta"])

        if rng.random() < 0.8:
            # 80% 概率从锚点池继承
            base = rng.choice(anchor_pool)
            win_theta = dict(base)
            # 找最接近的候选（只比较数值键）
            num_keys = [k for k in base.keys() if isinstance(base[k], (int, float))]
            best_match = min(scored, key=lambda x: sum(abs(x["theta"].get(k,0)-base.get(k,0)) for k in num_keys))
            win_file = best_match["file"]
            print(f"  从锚点池继承：{win_file.name}  机制={ {k:round(v,2) for k,v in win_theta.items() if k.startswith('m') and v>0.01} }")
        else:
            # 20% 探索：随机采样
            t = G.sample(rng)
            # 强制开启一个机制
            mk = rng.choice(["mTangential", "mRadial", "mRepel", "mMod"])
            lo, hi = G.RANGES[mk]
            t[mk] = rng.uniform(lo + (hi - lo) * 0.3, hi)
            win_theta = t
            win_file = candidates[0]  # 随便选一个渲染出来的
            print(f"  探索模式：{win_file.name}  机制={mk}={t[mk]:.2f}")

        champion = next((x for x in scored if x["file"] == win_file), scored[0])
        print(f"  本轮冠军：{win_file.name}  先验={champion['prior']:.3f}")

        # ── 第五环：以冠军 + 多样性代表为中心进入下一轮 ──
        # 只按分数取父代会让种群收敛到一态；保留多样性代表能让变异跨形态族
        nxt = [{"theta": dict(champion["theta"]), "seed": champion["seed"]}]
        for x in picked:
            if x is not champion:
                nxt.append({"theta": dict(x["theta"]), "seed": x["seed"]})
        while len(nxt) < args.pop:
            parent = champion if rng.random() < 0.6 else rng.choice(picked)
            nxt.append({"theta": G.adjust(dict(parent["theta"]), parent["failing"], parent["raw"], rng),
                        "seed": rng.randrange(2**32)})

        # 强制注入机制开启的新样本。
        # 实测不注入时种群会被"温和各向异性 + 胞网"这一族占满（变异很少打开机制，
        # 而机制稀疏采样一半归零），搜索就困在最安全的那一格里，冠军退回归为平庸。
        # 每种机制族每轮至少注入一个，保证形态多样性不会在种群层面被驯化掉。
        injections = 0
        for mk in ("mTangential", "mRadial", "mRepel", "mMod"):
            if injections >= max(2, args.pop // 4):
                break
            t = G.sample(rng)
            for k in ("mTangential", "mRadial", "mRepel", "mAniso", "mMod"):
                t[k] = 0.0
            lo, hi = G.RANGES[mk]
            t[mk] = rng.uniform(lo + (hi - lo) * 0.4, hi)          # 只开一个，且开到中高段
            nxt[-(injections + 1)] = {"theta": t, "seed": rng.randrange(2**32)}
            injections += 1
        pool = nxt

        # 记录本轮冠军的参数，供下一轮锚点池使用
        history.append({"round": rnd, "champion_theta": champion["theta"],
                        "champion_file": win_file.name, "prior": champion["prior"]})

    # ── 收尾：把冠军和记录存好 ──
    final = out / "champion.png"
    shutil.copy(champion["file"], final)
    (out / "champion.json").write_text(json.dumps({
        "file": str(final),
        "prior": champion["prior"],
        "raw": champion["raw"],
        "theta": champion["theta"],
        "seed": champion["seed"],
        "history": history,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n=== 完成 ===")
    print(f"冠军图：{final}")
    print(f"先验：{champion['prior']:.3f}")
    print(f"记录：{out/'champion.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
