#!/usr/bin/env node
/* render_batch.mjs — 按 JSON 任务单批量渲染，供 Python 侧的引导回路调用 */
import fs from "node:fs";
import path from "node:path";
import { createField, renderOut, encodePNG, resolveParams } from "../lib/field.mjs";

const jobsFile = process.argv[2];
const outDir = process.argv[3];
if (!jobsFile || !outDir) {
  console.error("用法: node render_batch.mjs <jobs.json> <outDir>");
  process.exit(1);
}
const jobs = JSON.parse(fs.readFileSync(jobsFile, "utf8"));
fs.mkdirSync(outDir, { recursive: true });

const GW = 320, GH = 180, SCALE = 4;
let n = 0;
for (const j of jobs) {
  const params = resolveParams(j.params);
  const f = createField({ gw: GW, gh: GH, seed: j.seed >>> 0, params });
  f.steps(j.steps || 400);
  const rgba = renderOut(f, SCALE);
  fs.writeFileSync(path.join(outDir, j.id + ".png"), encodePNG(rgba, GW*SCALE, GH*SCALE));
  n++;
}
console.log(JSON.stringify({ rendered: n, outDir }));
