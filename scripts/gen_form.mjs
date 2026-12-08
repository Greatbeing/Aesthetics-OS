#!/usr/bin/env node
/* gen_form.mjs — 纯场生成（无图像输入），测试能否涌现目标形态 */
import fs from "node:fs";
import { createField, encodePNG, applyBloom, upscale } from "../lib/field.mjs";

const job = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const { gw, gh, seed, steps, scale, style, out } = job;

const params = {
  sAngle: 0.70, sDist: job.sdist || 9.0, turn: job.turn || 0.45, speed: 1.00,
  dep: 0.34, decay: 0.940, jitter: 0.08,
  bias: "none", biasK: 0, q: Math.PI/3,
  agents: Math.round(0.32*gw*gh),
  ...style,
};

const field = createField({ gw, gh, seed, params });
field.steps(steps);
const rgba = field.renderRGBA();
const big = upscale(applyBloom(rgba, gw, gh, 0.45), gw, gh, scale);
fs.writeFileSync(out, encodePNG(big, gw*scale, gh*scale));
console.log(`完成 ${gw*scale}×${gh*scale} → ${out}`);
