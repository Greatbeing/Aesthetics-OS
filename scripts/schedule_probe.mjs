#!/usr/bin/env node
/* ──────────────────────────────────────────────────────────────────────
   schedule_probe.mjs — 验证「过程」这一根支柱

   假设：现在所有图都是同一个形态吸引子（胞状网络），因为"一组参数跑到底"。
   如果让参数随步数演化（退火 / 由粗到细 / 先自由后约束），应该会出现
   固定参数下根本长不出来的形态。

   对照：固定参数（当前做法） vs 七种调度。
   ────────────────────────────────────────────────────────────────────── */

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createField, measure, renderOut, encodePNG, BRAND, HCOMP } from "../lib/field.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const OUT = path.resolve(arg("out", path.join(__dirname, "..", "explore-out", "schedule")));
const GW = 320, GH = 180, SCALE = 4, STEPS = 400;
const AGENTS = Math.round(0.32 * GW * GH);

function arg(name, def){
  const i = process.argv.indexOf("--" + name);
  return i >= 0 && process.argv[i+1] ? process.argv[i+1] : def;
}

const base = {
  sAngle:0.70, sDist:9.0, turn:0.45, speed:1.00, dep:0.34, decay:0.940, jitter:0.08,
  bias:"none", biasK:0, q:Math.PI/3,
  hue:BRAND.palette, hueComp:HCOMP.palette, lowSat:false, agents:AGENTS
};

/* 七个调度：每个只改"起点 → 终点"，结构仍是同一套规则 */
const CASES = [
  { id:"A-fixed",        note:"固定参数（当前做法）",              end:null },
  { id:"B-anneal",       note:"退火：抖动 0.35→0.02、转向 0.80→0.20",
    end:{ jitter:0.02, turn:0.20 } },
  { id:"C-coarse2fine",  note:"由粗到细：感知距离 20→3、速度 1.5→1.0",
    end:{ sDist:3.0, speed:1.00 } },
  { id:"D-free2spiral",  note:"先自由后螺线：biasK 0→0.60",
    end:{ biasK:0.60, bias:"spiral" } },
  { id:"E-free2quant",   note:"先自由后量化：biasK 0→0.70、q=π/4",
    end:{ biasK:0.70, bias:"quant", q:Math.PI/4 } },
  { id:"F-fast2slow",    note:"先快衰后慢衰：decay 0.86→0.96、沉积 0.50→0.20",
    end:{ decay:0.960, dep:0.20 } },
  { id:"G-chaos2order",  note:"混沌到秩序：抖动 0.45→0.01、感知 14→6、转向 0.9→0.15",
    end:{ jitter:0.01, sDist:6.0, turn:0.15 } },
  { id:"H-order2chaos",  note:"秩序到混沌（反向）：抖动 0.01→0.35",
    end:{ jitter:0.35 } }
];

const START_OVERRIDES = {
  "B-anneal":      { jitter:0.35, turn:0.80 },
  "C-coarse2fine": { sDist:20.0, speed:1.50 },
  "D-free2spiral": { biasK:0.0 },
  "E-free2quant":  { biasK:0.0 },
  "F-fast2slow":   { decay:0.860, dep:0.50 },
  "G-chaos2order": { jitter:0.45, sDist:14.0, turn:0.90 },
  "H-order2chaos": { jitter:0.01 }
};

fs.mkdirSync(OUT, { recursive: true });
const rows = [];

for (const c of CASES){
  const start = Object.assign({}, base, START_OVERRIDES[c.id] || {});
  const end = c.end ? Object.assign({}, base, c.end) : null;
  const f = createField({ gw:GW, gh:GH, seed:20261207, params:start, paramsEnd:end });
  f.steps(STEPS);
  const m = measure(f);
  const rgba = renderOut(f, SCALE);
  const file = `${c.id}.png`;
  fs.writeFileSync(path.join(OUT, file), encodePNG(rgba, GW*SCALE, GH*SCALE));
  rows.push({ id:c.id, note:c.note, file, metrics:m });
  console.log(`${c.id.padEnd(15)} lit=${m.lit.toFixed(3)} edge=${m.edge.toFixed(3)} coh=${m.coherence.toFixed(3)} spread=${m.spread.toFixed(2)}  ${c.note}`);
}

fs.writeFileSync(path.join(OUT, "manifest.json"), JSON.stringify(rows, null, 2));
console.log(`\n输出：${OUT}`);
