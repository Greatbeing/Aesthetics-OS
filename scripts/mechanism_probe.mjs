#!/usr/bin/env node
/* mechanism_probe.mjs — 机制库对照实验
   假设：加"力"能张开形态空间，调参数不能（已由 schedule_probe 证明）。
   这里每个机制单独开一次，再加三组组合，看是否出现新形态。 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createField, measure, renderOut, encodePNG, BRAND, HCOMP } from "../lib/field.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const OUT = path.resolve(__dirname, "..", "explore-out", "mechanism");
const GW = 320, GH = 180, SCALE = 4, STEPS = 400;
const AGENTS = Math.round(0.32 * GW * GH);

const base = {
  sAngle:0.70, sDist:9.0, turn:0.45, speed:1.00, dep:0.30, decay:0.940, jitter:0.08,
  bias:"none", biasK:0, q:Math.PI/3,
  hue:BRAND.palette, hueComp:HCOMP.palette, lowSat:false, agents:AGENTS,
  mRadial:0, mRepel:0, mAniso:0, mMod:0, mTangential:0
};

const CASES = [
  ["M0-none",     "无机制（基准）",                 {}],
  ["M1-tangent",  "切向力 .30 → 螺线",              { mTangential:0.30 }],
  ["M2-radialOut","径向外推 +.40 → 放射/星爆",       { mRadial:0.40 }],
  ["M3-radialIn", "径向内吸 -.40 → 汇聚/涡核",       { mRadial:-0.40 }],
  ["M4-repel",    "排斥 1.0 → 反黏菌/排异区",        { mRepel:1.0 }],
  ["M5-aniso",    "各向异性扩散 .55 → 笔触/流纹",    { mAniso:0.55 }],
  ["M6-mod",      "参数调制 .85 → 有机不规则",       { mMod:0.85 }],
  ["M7-tan+aniso","切向 .25 + 各向 .40",            { mTangential:0.25, mAniso:0.40 }],
  ["M8-rad+rep",  "内吸 -.30 + 排斥 .70",           { mRadial:-0.30, mRepel:0.70 }],
  ["M9-triple",   "调制 .60 + 切向 .20 + 各向 .30",  { mMod:0.60, mTangential:0.20, mAniso:0.30 }]
];

fs.mkdirSync(OUT, { recursive: true });
const rows = [];

for (const [id, note, mech] of CASES){
  const params = Object.assign({}, base, mech);
  const f = createField({ gw:GW, gh:GH, seed:20261208, params });
  f.steps(STEPS);
  const m = measure(f);
  const rgba = renderOut(f, SCALE);
  const file = `${id}.png`;
  fs.writeFileSync(path.join(OUT, file), encodePNG(rgba, GW*SCALE, GH*SCALE));
  rows.push({ id, note, file, metrics:m, mech });
  console.log(`${id.padEnd(13)} lit=${m.lit.toFixed(3)} edge=${m.edge.toFixed(3)} coh=${m.coherence.toFixed(3)}  ${note}`);
}

fs.writeFileSync(path.join(OUT, "manifest.json"), JSON.stringify(rows, null, 2));
console.log(`\n输出：${OUT}`);
