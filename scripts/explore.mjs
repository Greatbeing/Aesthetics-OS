#!/usr/bin/env node
/* ──────────────────────────────────────────────────────────────────────
   explore.mjs — 让首屏流场自己探索

   借图像生成模型的那套骨架，换掉它训练出来的那部分：

     扩散模型                          这里
     ─────────────────────────────────────────────────────
     z ~ N(0,I) 采样隐向量        →   在参数空间采样 θ
     迭代去噪 / 解码 x0 = D(z)    →   跑 Physarum 模拟，长成图案
     学到的 score 网络引导         →   项目自己的结构测量当打分器
     best-of-N / CFG 温度         →   保留精英 + 变异，逐代收敛

   所以这不是"假装一个扩散模型"，是把能迁移的那一半真正实现：
   采样 → 解码 → 评估 → 保留 → 变异。

   用法：
     node scripts/explore.mjs --out explore-out --pop 24 --gens 4
     node scripts/explore.mjs --presets          # 只渲染五个预设做对照
     node scripts/explore.mjs --time             # 只测一次耗时
   ────────────────────────────────────────────────────────────────────── */

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  createField, measure, renderOut, mulberry32, encodePNG,
  BRAND, HCOMP
} from "../lib/field.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));

/* ── 命令行 ─────────────────────────────────────────────────────────── */
const argv = process.argv.slice(2);
const arg = (name, def) => {
  const i = argv.indexOf("--" + name);
  return i >= 0 && argv[i+1] && !argv[i+1].startsWith("--") ? argv[i+1] : def;
};
const flag = (name) => argv.includes("--" + name);

const OUT      = path.resolve(arg("out", path.join(__dirname, "..", "explore-out")));
const POP      = parseInt(arg("pop", "24"), 10);
const GENS     = parseInt(arg("gens", "4"), 10);
const KEEP     = parseInt(arg("keep", "8"), 10);
const GW       = parseInt(arg("gw", "320"), 10);
const GH       = parseInt(arg("gh", "180"), 10);
const SCALE    = parseInt(arg("scale", "4"), 10);
const STEPS    = parseInt(arg("steps", "300"), 10);
/* 粒子密度对齐首屏：页面 N = clamp(cw*ch/45, 6000, 26000)，
   网格 cw/CS × ch/CS（CS=4）→ 密度约 0.32 粒子/格。
   密度低会让枝干变粗（粒子全挤进少数几条路），画面就失真了。 */
const AGENTS   = parseInt(arg("agents", String(Math.round(0.32 * GW * GH))), 10);
/* 快照时刻：页面是连续运行的，静帧取哪一刻决定形态。
   700 步≈12 秒已过度生长（网络变粗、覆盖过高），400 步≈7 秒更接近
   页面上看到的"细密网络 / 稀疏粗动脉"。 */
const FINAL_STEPS = parseInt(arg("final-steps", "400"), 10);

/* ── 潜空间定义 ─────────────────────────────────────────────────────── */

const RANGES = {
  sAngle: [0.20, 1.00],
  sDist:  [2.0, 20.0],
  turn:   [0.05, 1.00],
  speed:  [1.00, 1.60],
  dep:    [0.12, 0.50],
  decay:  [0.860, 0.960],
  jitter: [0.010, 0.350],
  biasK:  [0.00, 0.70],
  /* 机制维：调度实验证明 8 个连续参数只是在同一吸引子内挪动，
     要新形态必须加"力"。实测 2 类 → 6 类（胞网/漩涡/辐条/爆发/地衣/晶格） */
  mTangential: [0.00, 0.40],
  mRadial:     [-0.50, 0.50],
  mRepel:      [0.00, 1.00],
  mAniso:      [0.00, 0.70],
  mMod:        [0.00, 0.90]
};
const MECH_KEYS = ["mTangential", "mRadial", "mRepel", "mAniso", "mMod"];
const BIASES = ["none", "spiral", "quant"];
const QS = [Math.PI/6, Math.PI/4, Math.PI/3];
const ANCHORS = Object.keys(BRAND);   // palette/spectrum/pc/spiral/gabor

function sampleTheta(rng){
  const lerp = ([a,b]) => a + rng()*(b-a);
  const anchorName = ANCHORS[(rng()*ANCHORS.length)|0];
  const t = {
    sAngle: lerp(RANGES.sAngle),
    sDist:  lerp(RANGES.sDist),
    turn:   lerp(RANGES.turn),
    speed:  lerp(RANGES.speed),
    dep:    lerp(RANGES.dep),
    decay:  lerp(RANGES.decay),
    jitter: lerp(RANGES.jitter),
    bias:   BIASES[(rng()*BIASES.length)|0],
    biasK:  lerp(RANGES.biasK),
    q:      QS[(rng()*QS.length)|0],
    anchor: anchorName,
    hueOffset: (rng()*20 - 10),
    lowSat: anchorName === "gabor",
    agents: AGENTS
  };
  /* 机制稀疏采样：一半概率关掉，避免所有机制同时半开变成一锅粥 */
  for (const k of MECH_KEYS) t[k] = rng() < 0.5 ? 0 : lerp(RANGES[k]);
  return t;
}

/* 变异：以精英为中心做高斯扰动（等价于潜空间里的局部游走） */
function mutate(theta, rng, sigma=0.28){
  if (!theta || typeof theta.sAngle !== "number" || !Number.isFinite(theta.sAngle)){
    throw new Error("mutate 收到无效 theta —— 检查记录里是否把参数存成了 params 而非 theta");
  }
  const g = () => (rng()+rng()+rng()-1.5) / 1.5;   // 近似 N(0,1) 截断
  const t = Object.assign({}, theta);
  for (const k of Object.keys(RANGES)){
    const [a,b] = RANGES[k];
    t[k] = Math.min(b, Math.max(a, t[k] + g()*(b-a)*sigma));
  }
  if (rng() < 0.18) t.bias = BIASES[(rng()*BIASES.length)|0];
  if (rng() < 0.12) t.q = QS[(rng()*QS.length)|0];
  if (rng() < 0.14) t.anchor = ANCHORS[(rng()*ANCHORS.length)|0];
  if (rng() < 0.25) t.hueOffset = Math.min(10, Math.max(-10, t.hueOffset + g()*6));
  // 机制开关也可以变异：从关到开、从开到关，才可能跨形态家族
  for (const k of MECH_KEYS){
    if (rng() < 0.15) t[k] = 0;
    else if (rng() < 0.12) t[k] = RANGES[k][0] + rng()*(RANGES[k][1]-RANGES[k][0]);
  }
  t.lowSat = t.anchor === "gabor";
  return t;
}

/* ── 打分器 ─────────────────────────────────────────────────────────── */

const gauss = (x, mu, sd) => Math.exp(-((x-mu)*(x-mu))/(2*sd*sd));

/* 覆盖门：太暗（没结构）和太满（糊成一团）都直接判死。
   用乘法而不是加法惩罚——加法会被 spread/entropy 这类项盖过去，
   实测 lit=0.73 的糊画面仍能拿到 3.0 分，乘法门不会。 */
function coverageGate(lit){
  const up   = Math.min(1, lit / 0.03);                       // <0.03 几乎没画面
  const down = Math.min(1, Math.max(0, (0.75 - lit) / 0.35)); // >0.40 开始关闭，0.75 归零
  return up * down;
}

function score(m){
  const gate = coverageGate(m.lit);
  const contrast = m.mean > 1e-6 ? m.max / m.mean : 0;
  const quality =
      1.6 * Math.tanh(m.edge / 0.30)          // 结构密度
    + 1.2 * Math.max(m.coherence, m.entropy)  // 强方向 或 丰富纹理
    + 0.8 * Math.tanh(contrast / 6)           // 亮芯暗底的层次
    + 0.6 * m.spread;                         // 铺满画面
  return gate * quality;
}

/* theta 用「锚点名 + 偏移」表达颜色（可读、可变异），
   但场只认 hue/hueComp —— 必须在这里换算，否则锚点形同虚设
   （第一版就漏了这步：72 张图颜色完全相同）。 */
function toParams(t){
  const anchor = BRAND[t.anchor] !== undefined ? t.anchor : "palette";
  return Object.assign({}, t, {
    hue: ((BRAND[anchor] + (t.hueOffset || 0)) % 360 + 360) % 360,
    hueComp: HCOMP[anchor],
    lowSat: anchor === "gabor"
  });
}

/* ── 渲染一个候选 ───────────────────────────────────────────────────── */

function renderCandidate(theta, seed, steps){
  const field = createField({ gw: GW, gh: GH, seed, params: toParams(theta) });
  field.steps(steps);
  const m = measure(field);
  const rgba = renderOut(field, SCALE);
  return { field, m, rgba, sc: score(m) };
}

/* ── 主流程 ─────────────────────────────────────────────────────────── */

function main(){
  fs.mkdirSync(OUT, { recursive: true });

  if (flag("time")){
    const t0 = Date.now();
    const th = sampleTheta(mulberry32(1));
    const r = renderCandidate(th, 12345, STEPS);
    const dt = Date.now() - t0;
    console.log(`一次渲染耗时 ${dt} ms  |  score=${r.sc.toFixed(3)}  lit=${r.m.lit.toFixed(3)} edge=${r.m.edge.toFixed(3)}`);
    return;
  }

  if (flag("presets")){
    const PRESETS = {
      palette:  { sAngle:0.70, sDist:9.0,  turn:0.45, speed:1.00, dep:0.34, decay:0.940, jitter:0.08,  bias:"none",   biasK:0,    q:Math.PI/3, anchor:"palette",  hueOffset:0, lowSat:false },
      spectrum: { sAngle:0.95, sDist:2.6,  turn:0.92, speed:1.25, dep:0.17, decay:0.868, jitter:0.34,  bias:"none",   biasK:0,    q:Math.PI/3, anchor:"spectrum", hueOffset:0, lowSat:false },
      pc:       { sAngle:0.45, sDist:18.0, turn:0.08, speed:1.50, dep:0.30, decay:0.952, jitter:0.012, bias:"none",   biasK:0,    q:Math.PI/3, anchor:"pc",       hueOffset:0, lowSat:false },
      spiral:   { sAngle:0.50, sDist:8.0,  turn:0.36, speed:1.10, dep:0.34, decay:0.948, jitter:0.06,  bias:"spiral", biasK:0.30, q:Math.PI/3, anchor:"spiral",   hueOffset:0, lowSat:false },
      gabor:    { sAngle:0.30, sDist:11.0, turn:0.62, speed:1.35, dep:0.42, decay:0.930, jitter:0.04,  bias:"quant",  biasK:0.62, q:Math.PI/4, anchor:"gabor",    hueOffset:0, lowSat:true  }
    };
    const manifest = [];
    for (const [name, th] of Object.entries(PRESETS)){
      const seed = 20261207;
      const r = renderCandidate(th, seed, FINAL_STEPS);
      const file = `preset-${name}.png`;
      fs.writeFileSync(path.join(OUT, file), encodePNG(r.rgba, GW*SCALE, GH*SCALE));
      manifest.push({ id:`preset-${name}`, file, params:th, seed, metrics:r.m, score:+r.sc.toFixed(4) });
      console.log(`${name.padEnd(9)} score=${r.sc.toFixed(3)} lit=${r.m.lit.toFixed(3)} edge=${r.m.edge.toFixed(3)} coh=${r.m.coherence.toFixed(3)} spread=${r.m.spread.toFixed(2)}`);
    }
    fs.writeFileSync(path.join(OUT, "manifest-presets.json"), JSON.stringify(manifest, null, 2));
    console.log(`\n输出目录：${OUT}`);
    return;
  }

  const rng = mulberry32(Number(arg("seed", "20261207")) >>> 0);
  const all = [];
  let population = [];

  const t0 = Date.now();

  for (let gen=0; gen<GENS; gen++){
    const batch = [];
    if (gen === 0){
      for (let i=0;i<POP;i++) batch.push({ theta: sampleTheta(rng), from: "random" });
    } else {
      // 精英原样保留（不重跑，直接用上次分数）
      for (const e of population.slice(0, KEEP)) batch.push({ theta: e.theta, from: "elite", cached: e });
      const children = POP - KEEP;
      for (let i=0;i<children;i++){
        const parent = population[(rng()*Math.min(KEEP, population.length))|0];
        batch.push({ theta: mutate(parent.theta, rng), from: "mutant" });
      }
    }

    for (let bi=0; bi<batch.length; bi++){
      const item = batch[bi];
      let rec;
      if (item.cached){
        rec = item.cached;
      } else {
        const seed = (rng()*0xFFFFFFFF)>>>0;
        const r = renderCandidate(item.theta, seed, STEPS);
        const id = `g${gen}-${all.length.toString().padStart(3,"0")}`;
        const file = `${id}.png`;
        fs.writeFileSync(path.join(OUT, file), encodePNG(r.rgba, GW*SCALE, GH*SCALE));
        rec = { id, file, gen, from:item.from, seed,
                theta:item.theta, params:item.theta,   // theta 供变异读取，params 供 manifest 阅读
                metrics:r.m, score:+r.sc.toFixed(4) };
        all.push(rec);
        if (!Number.isFinite(rec.score)){
          console.log(`  !! ${id} score 非有限`);
          console.log(`     metrics=${JSON.stringify(r.m)}`);
          console.log(`     params=${JSON.stringify(item.theta)}`);
          console.log(`     toParams=${JSON.stringify(toParams(item.theta))}`);
        }
      }
      batch[bi] = rec;
    }

    population = batch.slice().sort((a,b)=>b.score-a.score);
    console.log(`gen ${gen}: best=${population[0].score.toFixed(3)} median=${population[(population.length/2)|0].score.toFixed(3)}  (累计 ${all.length} 张)`);
  }

  const dt = Date.now()-t0;

  // 决赛：前 6 名一律用双倍网格、三倍粒子、更多步数重绘（不沿用低清版）
  const finalists = [];
  const top = population.slice(0, 6);
  for (let i=0;i<top.length;i++){
    const rec = top[i];
    const field = createField({ gw: GW*2, gh: GH*2, seed: rec.seed, params: toParams(Object.assign({}, rec.params, { agents: AGENTS*3 })) });
    field.steps(FINAL_STEPS);
    const m = measure(field);
    const FS = 2;   // 双倍网格 × 2 倍放大 = 1280×720，细节是候选图的两倍
    const rgba = renderOut(field, FS);
    const file = `final-${String(i).padStart(2,"0")}.png`;
    fs.writeFileSync(path.join(OUT, file), encodePNG(rgba, GW*2*FS, GH*2*FS));
    finalists.push(Object.assign({}, rec, { file, metrics:m, score:+score(m).toFixed(4), hiRes:true }));
    console.log(`  决赛 ${i}: ${file}  score=${score(m).toFixed(3)}`);
  }

  fs.writeFileSync(path.join(OUT, "manifest.json"), JSON.stringify({
    config: { POP, GENS, KEEP, GW, GH, SCALE, STEPS, AGENTS, FINAL_STEPS, total: all.length, ms: dt },
    all, finalists
  }, null, 2));

  console.log(`\n完成：${all.length} 张候选，耗时 ${(dt/1000).toFixed(1)}s`);
  console.log(`输出目录：${OUT}`);
  console.log("\n前 8 名：");
  for (const r of population.slice(0,8)){
    console.log(`  ${r.score.toFixed(3)}  ${r.id}  ${r.from.padEnd(6)} anchor=${r.params.anchor} bias=${r.params.bias} lit=${r.metrics.lit.toFixed(2)} edge=${r.metrics.edge.toFixed(3)}`);
  }
}

main();
