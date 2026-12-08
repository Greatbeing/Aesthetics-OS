/* ──────────────────────────────────────────────────────────────────────
   field.mjs — 首屏流场的无头实现（Node，零依赖）

   这是 docs/index.html 里 Physarum 内核的忠实移植，改动只有一处：
   随机源从 Math.random() 换成可播种的 mulberry32 —— 没有这一步，
   同一组参数两次跑出两张不同的图，"探索"就无从比较。

   规则与页面完全一致：
     · 扩散：3x3 邻域（中心权重 4），k=1/12，整体乘 decay
     · 粒子：三点嗅探 → 转向 → 偏置 → 抖动 → 前进 → 沉积（上限 MAXV）
     · 每帧重新播种 0.4% 粒子（否则正反馈把粒子吸进主干后冻结）
     · 初始撒点：1/3 落在中心圆盘，其余铺满全场
     · 着色：色带 = 锚点 + 水平梯度 + 垂直梯度 + 浓度偏移，RGB 走 HSL 查表
     · 辉光：1/3 缩放模糊后 lighter 叠加
   ────────────────────────────────────────────────────────────────────── */

import zlib from "node:zlib";

export const MAXV = 4.0;
export const RESEED = 0.004;
export const SPIRAL_B = 0.3063;
export const HUE_ARC = 48;

/* 品牌色锚点：只允许落在这些色系附近，永不进入青绿区 */
export const BRAND = { palette:14, spectrum:42, pc:258, spiral:328, gabor:40 };
export const HCOMP = { palette:-28, spectrum:-15, pc:-23, spiral:2, gabor:-7 };

/* 把「锚点名 + 偏移」换算成场认的 hue/hueComp。
   跨语言同一份表，避免 Node 与 Python 各写一遍导致漂移。 */
export function resolveParams(t){
  const anchor = BRAND[t.anchor] !== undefined ? t.anchor : "palette";
  return Object.assign({}, t, {
    hue: ((BRAND[anchor] + (t.hueOffset || 0)) % 360 + 360) % 360,
    hueComp: HCOMP[anchor],
    lowSat: anchor === "gabor"
  });
}

export function mulberry32(a){
  a |= 0;
  return function(){
    a = (a + 0x6D2B79F5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/* HSL → RGB 查表，与页面 buildLUT 同式 */
export function buildLUT(s, l){
  const tab = new Uint8Array(360*3);
  const q = l < 0.5 ? l*(1+s) : l+s-l*s, p = 2*l-q;
  const f = t => {
    t = (t+1)%1;
    if (t < 1/6) return p + (q-p)*6*t;
    if (t < 1/2) return q;
    if (t < 2/3) return p + (q-p)*(2/3-t)*6;
    return p;
  };
  for (let i=0;i<360;i++){
    const h = i/360;
    tab[i*3]   = Math.round(f(h+1/3)*255);
    tab[i*3+1] = Math.round(f(h)*255);
    tab[i*3+2] = Math.round(f(h-1/3)*255);
  }
  return tab;
}
const LUT_HI = buildLUT(0.78, 0.60);
const LUT_LOW = buildLUT(0.30, 0.62);

/* 参数默认值 = 页面 palette 档 */
export const DEFAULT_PARAMS = {
  sAngle:0.70, sDist:9.0, turn:0.45, speed:1.00,
  dep:0.34, decay:0.940, jitter:0.08,
  bias:"none", biasK:0, q:Math.PI/3,
  hue:14, hueComp:-28, lowSat:false,
  agents:12000,
  /* 机制维：默认全 0 = 原来的单力模型。
     调度实验证明，8 个连续参数只是在同一吸引子内部挪动，
     要新形态必须加"力"（新的相互作用），不是调数值。 */
  mRadial:0,     // 径向力：正=被中心推开（放射/星爆），负=被吸入（汇聚/涡核）
  mRepel:0,      // 粒子间排斥：读密度网格的梯度反向走（裂纹/细胞壁）
  mAniso:0,      // 各向异性扩散：沿固定方向糊，而不是各向同性（笔触/流纹）
  mMod:0,        // 参数空间调制：转向强度被一张正弦场调制（有机不规则）
  mModScale:0.06,// 调制场的空间频率
  mTangential:0  // 切向力（独立于 bias:"spiral"，可与其他机制叠加）
};

export function createField({ gw, gh, seed, params, paramsEnd, imgMap, imgGain, imgAnchor }){
  const P = Object.assign({}, DEFAULT_PARAMS, params);
  const END = paramsEnd ? Object.assign({}, DEFAULT_PARAMS, paramsEnd) : null;
  const FROM = Object.assign({}, P);
  const N = P.agents | 0;
  const rng = mulberry32(seed >>> 0);

  /* ── 图像驱动模式（场作为「画法」）──────────────────────────────
     传入 imgMap（Float32Array，长度 gw*gh，值 0..1 的目标亮度）后，
     场不再自由生长，而是**把图像画出来**：
       · 初始信息素 = 图像亮度 → 粒子一开始就被吸引到结构上
       · 沉积量按图像亮度调制 → 暗部不沉积，内容不会被填平
     这样产物既有图像的内容，又有涌现结构的有机质感。
     这是「场不生成内容，只负责画法」的实现——内容由真实生图模型提供。

     imgAnchor：每步把信息素向图像轻微拉回（0 关闭）。
     扩散会持续把亮部抹向暗部；不加锚定，细节会在几百步内糊掉。
     太大则退化成"直接复制图像"，失去涌现质感。 */
  const IMG = imgMap && imgMap.length === gw*gh ? imgMap : null;
  const IMG_GAIN = imgGain !== undefined ? imgGain : 1.6;
  const ANCHOR = imgAnchor !== undefined ? imgAnchor : 0.03;

  /* 参数调度：与扩散模型的 timestep 调度对应。
     给定 paramsEnd 时，每步把参数从 FROM 线性插值到 END ——
     形态因此成为"过程的产物"，而不是某个固定吸引子的产物。 */
  const LERP_KEYS = ["sAngle","sDist","turn","speed","dep","decay","jitter","biasK"];
  let prog = 0;
  function applyProgress(f){
    prog = f;
    if (!END) return;
    for (const k of LERP_KEYS){
      if (typeof FROM[k] === "number" && typeof END[k] === "number"){
        P[k] = FROM[k] + (END[k] - FROM[k]) * f;
      }
    }
    if (END.bias && f >= 0.5) P.bias = END.bias;
    if (END.q && f >= 0.5) P.q = END.q;
  }

  let ph = new Float32Array(gw*gh);
  let tmp = new Float32Array(gw*gh);
  /* 各向异性扩散需要第三个缓冲：原地读写会顺着方向累积失控。
     三个缓冲每帧轮换，保证 ph/tmp/tmp2 永远是互不相同的数组。 */
  let tmp2 = P.mAniso > 0 ? new Float32Array(gw*gh) : null;
  /* 调制场：转向强度被一张低频正弦场缩放，产生有机的不规则性。
     预计算成网格，避免每个粒子每帧算 sin。 */
  const md = P.mMod > 0 ? new Float32Array(gw*gh) : null;
  if (md){
    const k = P.mModScale * 2;
    for (let y=0;y<gh;y++) for (let x=0;x<gw;x++){
      md[y*gw+x] = 1 + P.mMod * Math.sin(x*k + y*k*0.65);
    }
  }
  const ax = new Float32Array(N), ay = new Float32Array(N), aa = new Float32Array(N);

  /* 图像驱动：初始信息素 = 图像亮度。
     粒子从第一步就嗅到结构，不会先漫无目的地游走几百步。 */
  if (IMG){
    for (let i=0;i<gw*gh;i++){
      const v = IMG[i]*IMG_GAIN;
      ph[i] = v > MAXV ? MAXV : v;
    }
  }

  /* 初始撒点：1/3 中心圆盘，其余全场。
     图像驱动时改为按图像亮度加权撒点：粒子直接落在有内容的地方，
     而不是先浪费几百步从空白处迁移过来。 */
  (function scatter(){
    const R = Math.min(gw, gh) * 0.46;
    for (let i=0;i<N;i++){
      if (IMG){
        // 拒绝采样：亮度越高越容易被选中，最多试 8 次后放弃（落到随机位置）
        let x = rng()*gw, y = rng()*gh;
        for (let t=0;t<8;t++){
          const cx = rng()*gw, cy = rng()*gh;
          if (rng() < IMG[(cy|0)*gw + (cx|0)]){ x = cx; y = cy; break; }
        }
        ax[i] = x; ay[i] = y;
      } else if (i % 3 === 0){
        const th = rng()*Math.PI*2, rr = Math.pow(rng(), 0.62)*R;
        ax[i] = (gw/2 + Math.cos(th)*rr + gw) % gw;
        ay[i] = (gh/2 + Math.sin(th)*rr + gh) % gh;
      } else {
        ax[i] = rng()*gw;
        ay[i] = rng()*gh;
      }
      aa[i] = rng()*Math.PI*2;
    }
  })();

  function sense(x, y){
    let xi = x|0, yi = y|0;
    if (xi < 0) xi = (xi % gw + gw) % gw; else if (xi >= gw) xi %= gw;
    if (yi < 0) yi = (yi % gh + gh) % gh; else if (yi >= gh) yi %= gh;
    return ph[yi*gw + xi];
  }

  function diffuse(){
    const w=gw, h=gh, a=ph, b=tmp, k=1/12, dec=P.decay;
    for (let y=0;y<h;y++){
      const ym=((y-1+h)%h)*w, yc=y*w, yp=((y+1)%h)*w;
      for (let x=0;x<w;x++){
        const xm=(x-1+w)%w, xp=(x+1)%w;
        b[yc+x] = (a[ym+xm]+a[ym+x]+a[ym+xp]+a[yc+xm]+a[yc+xp]+a[yp+xm]+a[yp+x]+a[yp+xp]+a[yc+x]*4) * k * dec;
      }
    }
    /* 各向异性扩散：沿一个固定方向额外糊一次，再与各向同性结果混合。
       效果是把圆形的晕染拉成笔触/流纹，而不是均匀发散的雾。 */
    const an = P.mAniso;
    if (an > 0 && tmp2){
      const c2 = tmp2;
      const th = 0.6, ox = Math.round(Math.cos(th)*2), oy = Math.round(Math.sin(th)*2);
      for (let y=0;y<h;y++){
        const y1=(y+oy+h)%h, y2=(y-oy+h)%h;
        for (let x=0;x<w;x++){
          const x1=(x+ox+w)%w, x2=(x-ox+w)%w;
          const i=y*w+x;
          const dir = (b[y1*w+x1] + b[y2*w+x2]) * 0.5;
          c2[i] = b[i]*(1-an) + dir*an;
        }
      }
      // 三缓冲轮换：ph←c2, tmp←a, tmp2←b
      const oldPh = a;
      ph = c2; tmp = oldPh; tmp2 = b;
      return;
    }
    const t=ph; ph=tmp; tmp=t;
  }

  function agents(){
    const sa=P.sAngle, sd=P.sDist, turn=P.turn, spd=P.speed, dep=P.dep, jit=P.jitter;
    const bias=P.bias, biasK=P.biasK;
    const cx=gw/2, cy=gh/2, q=P.q, spT=Math.atan(1/SPIRAL_B);
    /* 排斥：把传感器偏好整体取反。w=1 追浓（默认），w=0 无偏好，
       w=-1 避浓（反黏菌）——一行代价换来"裂纹/排异区"这类形态。 */
    const wPref = 1 - 2*P.mRepel;
    const mTan = P.mTangential, mRad = P.mRadial, md_ = md;
    for (let i=0;i<N;i++){
      let x=ax[i], y=ay[i], a=aa[i];

      // 转向强度可被调制场缩放：空间上有的地方听话、有的地方顽固
      let turnEff = turn;
      if (md_) turnEff = turn * md_[((y|0)*gw + (x|0))];

      const fc = wPref * sense(x + Math.cos(a)*sd,    y + Math.sin(a)*sd);
      const fl = wPref * sense(x + Math.cos(a-sa)*sd, y + Math.sin(a-sa)*sd);
      const fr = wPref * sense(x + Math.cos(a+sa)*sd, y + Math.sin(a+sa)*sd);

      if (fc > fl && fc > fr){ /* 直行 */ }
      else if (fc < fl && fc < fr){ a += (rng() < 0.5 ? -1 : 1) * turnEff; }
      else if (fl > fr){ a -= turnEff; }
      else if (fr > fl){ a += turnEff; }

      // 切向力：绕中心旋，自组织仍在但整体成螺线
      if (mTan !== 0){
        const want = Math.atan2(y-cy, x-cx) + spT;
        let d = want - a; d = Math.atan2(Math.sin(d), Math.cos(d));
        a += d * mTan;
      }
      // 径向力：正=被推开（放射/星爆），负=被吸入（汇聚/涡核）
      if (mRad !== 0){
        const want = Math.atan2(y-cy, x-cx);
        let d = want - a; d = Math.atan2(Math.sin(d), Math.cos(d));
        a += d * mRad;
      }

      if (bias === "spiral"){
        const want = Math.atan2(y-cy, x-cx) + spT;
        let d = want - a;
        d = Math.atan2(Math.sin(d), Math.cos(d));
        a += d * biasK;
      } else if (bias === "quant"){
        const snap = Math.round(a/q)*q;
        a += (snap - a) * biasK;
      }

      a += (rng() - 0.5) * jit;
      x += Math.cos(a)*spd; y += Math.sin(a)*spd;

      if (x < 0) x += gw; else if (x >= gw) x -= gw;
      if (y < 0) y += gh; else if (y >= gh) y -= gh;

      const idx = (y|0)*gw + (x|0);
      // 图像驱动：沉积量按图像亮度调制 —— 暗部不沉积，内容不会被填平。
      // 不调制的话粒子走到哪沉积到哪，几百步后整片场被填成均匀亮色，
      // 图像内容彻底消失（这是"场生不出图"的核心原因之一）。
      const v = ph[idx] + (IMG ? dep*IMG[idx] : dep);
      ph[idx] = v > MAXV ? MAXV : v;

      ax[i]=x; ay[i]=y; aa[i]=a;
    }

    const k = Math.max(1, (N*RESEED)|0);
    for (let j=0;j<k;j++){
      const i = (rng()*N)|0;
      ax[i] = rng()*gw; ay[i] = rng()*gh; aa[i] = rng()*Math.PI*2;
    }
  }

  /* 图像锚定：每步把信息素向图像轻微拉回。
     扩散会持续把亮部抹向暗部；不加锚定，细节会在几百步内糊掉。
     用「向目标混合」而非「相加」——相加会让亮部累积到 MAXV 上限，
     图像的明暗层次全部压平，等于只剩一张剪影。 */
  function anchor(){
    if (!IMG || ANCHOR <= 0) return;
    const a = ANCHOR, keep = 1 - a;
    for (let i=0;i<gw*gh;i++){
      const t = IMG[i]*MAXV;
      const v = ph[i]*keep + t*a;
      ph[i] = v > MAXV ? MAXV : v;
    }
  }

  function step(){ diffuse(); anchor(); agents(); }
  function steps(n){
    for (let i=0;i<n;i++){
      if (END) applyProgress(n > 1 ? i/(n-1) : 1);
      step();
    }
  }

  /* 场 → RGBA（含辉光叠加；不含暗角，暗角留给输出阶段） */
  function renderRGBA(){
    const lut = P.lowSat ? LUT_LOW : LUT_HI;
    const base = P.hue + P.hueComp;
    const out = new Uint8Array(gw*gh*4);

    for (let y=0;y<gh;y++){
      const hy = (y/gh - 0.5) * HUE_ARC * 0.35;
      for (let x=0;x<gw;x++){
        const v = ph[y*gw+x];
        const o = (y*gw+x)*4;
        if (v <= 0.006){ out[o]=7; out[o+1]=7; out[o+2]=15; out[o+3]=255; continue; }
        let t = v*0.42; if (t > 1) t = 1;
        const g = t*t*(3-2*t);
        const hh = (base + (x/gw - 0.5)*HUE_ARC + hy + t*18 + 720) % 360;
        const li = (hh|0)*3;
        out[o]   = (lut[li]   * g)|0;
        out[o+1] = (lut[li+1] * g)|0;
        out[o+2] = (lut[li+2] * g)|0;
        out[o+3] = 255;
      }
    }
    return out;
  }

  return { gw, gh, N, params:P, seed, ph:()=>ph, step, steps, renderRGBA, progress:()=>prog };
}

/* ── 图像后处理 ─────────────────────────────────────────────────────── */

/* 辉光：1/3 缩放 → 双线性放大 → lighter 叠加（alpha 0.62） */
export function applyBloom(rgba, gw, gh, alpha=0.62){
  const sw = Math.max(8, (gw/3)|0), sh = Math.max(8, (gh/3)|0);
  const small = new Float32Array(sw*sh*3);
  // box downsample
  for (let y=0;y<gh;y++){
    const sy = Math.min(sh-1, (y*sh/gh)|0);
    for (let x=0;x<gw;x++){
      const sx = Math.min(sw-1, (x*sw/gw)|0);
      const si = (sy*sw+sx)*3, o = (y*gw+x)*4;
      small[si]   += rgba[o];
      small[si+1] += rgba[o+1];
      small[si+2] += rgba[o+2];
    }
  }
  const cnt = new Float32Array(sw*sh);
  for (let y=0;y<gh;y++){
    const sy = Math.min(sh-1, (y*sh/gh)|0);
    for (let x=0;x<gw;x++){
      const sx = Math.min(sw-1, (x*sw/gw)|0);
      cnt[sy*sw+sx]++;
    }
  }
  for (let i=0;i<sw*sh;i++){ const c=cnt[i]||1; small[i*3]/=c; small[i*3+1]/=c; small[i*3+2]/=c; }

  // bilinear upsample + additive
  for (let y=0;y<gh;y++){
    const fy = (y/gh)*sh - 0.5;
    const y0 = Math.max(0, Math.min(sh-1, Math.floor(fy)));
    const y1 = Math.min(sh-1, y0+1);
    const wy = Math.max(0, Math.min(1, fy - y0));
    for (let x=0;x<gw;x++){
      const fx = (x/gw)*sw - 0.5;
      const x0 = Math.max(0, Math.min(sw-1, Math.floor(fx)));
      const x1 = Math.min(sw-1, x0+1);
      const wx = Math.max(0, Math.min(1, fx - x0));
      const i00=(y0*sw+x0)*3, i10=(y0*sw+x1)*3, i01=(y1*sw+x0)*3, i11=(y1*sw+x1)*3;
      const o = (y*gw+x)*4;
      for (let c=0;c<3;c++){
        const a = small[i00+c]*(1-wx) + small[i10+c]*wx;
        const b = small[i01+c]*(1-wx) + small[i11+c]*wx;
        const v = a*(1-wy) + b*wy;
        const nv = rgba[o+c] + v*alpha;
        rgba[o+c] = nv > 255 ? 255 : nv;
      }
    }
  }
  return rgba;
}

/* 暗角：与 savePNG 里的径向渐变一致 */
export function applyVignette(rgba, w, h){
  const cx=w/2, cy=h/2, r0=Math.min(w,h)*0.22, r1=Math.max(w,h)*0.74;
  for (let y=0;y<h;y++){
    for (let x=0;x<w;x++){
      const dx=x-cx, dy=y-cy;
      const d=Math.sqrt(dx*dx+dy*dy);
      let p=(d-r0)/(r1-r0); if(p<0)p=0; if(p>1)p=1;
      // 0 -> 0, 0.76 -> 0.28, 1 -> 0.62 的近似
      const dark = p<0.76 ? (p/0.76)*0.28 : 0.28 + ((p-0.76)/0.24)*0.34;
      const m = 1-dark;
      const o=(y*w+x)*4;
      rgba[o]   = rgba[o]*m;
      rgba[o+1] = rgba[o+1]*m;
      rgba[o+2] = rgba[o+2]*m;
    }
  }
  return rgba;
}

/* 双线性放大：页面用 imageSmoothingEnabled=true 缩放，最近邻会失真 */
export function upscale(rgba, w, h, factor){
  if (factor === 1) return rgba;
  const W = w*factor, H = h*factor;
  const out = new Uint8Array(W*H*4);
  for (let y=0;y<H;y++){
    const fy = (y+0.5)/factor - 0.5;
    const y0 = Math.max(0, Math.min(h-1, Math.floor(fy)));
    const y1 = Math.min(h-1, y0+1);
    const wy = Math.max(0, Math.min(1, fy - y0));
    for (let x=0;x<W;x++){
      const fx = (x+0.5)/factor - 0.5;
      const x0 = Math.max(0, Math.min(w-1, Math.floor(fx)));
      const x1 = Math.min(w-1, x0+1);
      const wx = Math.max(0, Math.min(1, fx - x0));
      const i00=(y0*w+x0)*4, i10=(y0*w+x1)*4, i01=(y1*w+x0)*4, i11=(y1*w+x1)*4;
      const o=(y*W+x)*4;
      for (let c=0;c<3;c++){
        const a = rgba[i00+c]*(1-wx) + rgba[i10+c]*wx;
        const b = rgba[i01+c]*(1-wx) + rgba[i11+c]*wx;
        out[o+c] = (a*(1-wy) + b*wy) | 0;
      }
      out[o+3] = 255;
    }
  }
  return out;
}

/* ── 完整输出管线：场 → 着色 → 双线性放大 → 辉光 → 暗角 ───────────── */
export function renderOut(field, scale = 1){
  const grid = field.renderRGBA();
  const w = field.gw*scale, h = field.gh*scale;
  let img = upscale(grid, field.gw, field.gh, scale);
  img = applyBloom(img, w, h, 0.62);
  img = applyVignette(img, w, h);
  return img;
}

/* ── 最小 PNG 编码器（zlib 自带，无需 canvas） ───────────────────────── */

function crc32(buf){
  let c, crc = 0xFFFFFFFF;
  for (let n=0;n<buf.length;n++){
    c = (crc ^ buf[n]) & 0xFF;
    for (let k=0;k<8;k++) c = c & 1 ? 0xEDB88320 ^ (c >>> 1) : c >>> 1;
    crc = (crc >>> 8) ^ c;
  }
  return (crc ^ 0xFFFFFFFF) >>> 0;
}
function chunk(type, data){
  const len = Buffer.alloc(4); len.writeUInt32BE(data.length, 0);
  const t = Buffer.from(type, "ascii");
  const body = Buffer.concat([t, data]);
  const crc = Buffer.alloc(4); crc.writeUInt32BE(crc32(body), 0);
  return Buffer.concat([len, body, crc]);
}
export function encodePNG(rgba, w, h){
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4);
  ihdr[8]=8; ihdr[9]=6; ihdr[10]=0; ihdr[11]=0; ihdr[12]=0;
  const stride = w*4;
  const raw = Buffer.alloc((stride+1)*h);
  for (let y=0;y<h;y++){
    raw[y*(stride+1)] = 0;
    Buffer.from(rgba.buffer, rgba.byteOffset + y*stride, stride).copy(raw, y*(stride+1)+1);
  }
  return Buffer.concat([
    Buffer.from([0x89,0x50,0x4E,0x47,0x0D,0x0A,0x1A,0x0A]),
    chunk("IHDR", ihdr),
    chunk("IDAT", zlib.deflateSync(raw, {level:9})),
    chunk("IEND", Buffer.alloc(0))
  ]);
}

/* ── 结构指标（探索用的打分依据） ──────────────────────────────────── */

/* 结构指标（探索用的打分依据）。
   lit 用"渲染后可见"的阈值而不是 v>0.02：
   着色时 t=v*0.42、g=smoothstep(t)，v 低于 0.35 的格子基本看不出来，
   按 0.02 统计会把大片不可见的信息素也算成"有画面"。 */
const VIS = 0.35;

export function measure(field){
  const { gw, gh } = field;
  const ph = field.ph();
  let lit=0, sum=0, mx=0;
  for (let i=0;i<ph.length;i++){ const v=ph[i]; sum+=v; if(v>VIS) lit++; if(v>mx) mx=v; }

  // 梯度 + 结构张量（各向异性）
  let gsum=0, Jxx=0, Jyy=0, Jxy=0;
  for (let y=1;y<gh-1;y++){
    for (let x=1;x<gw-1;x++){
      const i=y*gw+x;
      const gx=(ph[i+1]-ph[i-1])*0.5, gy=(ph[i+gw]-ph[i-gw])*0.5;
      gsum += Math.abs(gx)+Math.abs(gy);
      Jxx += gx*gx; Jyy += gy*gy; Jxy += gx*gy;
    }
  }
  const nCell=(gw-2)*(gh-2);
  const tr=Jxx+Jyy, det=Jxx*Jyy-Jxy*Jxy;
  const disc=Math.sqrt(Math.max(0, tr*tr/4-det));
  const l1=tr/2+disc, l2=tr/2-disc;
  const coherence = l1+l2 > 1e-9 ? (l1-l2)/(l1+l2) : 0;

  // 分布均匀度：把画面切 6x6 块，统计非空块比例
  const BX=6, BY=6; let nonEmpty=0;
  for (let by=0;by<BY;by++){
    for (let bx=0;bx<BX;bx++){
      let c=0;
      const x0=(bx*gw/BX)|0, x1=((bx+1)*gw/BX)|0;
      const y0=(by*gh/BY)|0, y1=((by+1)*gh/BY)|0;
      for (let y=y0;y<y1;y+=2) for (let x=x0;x<x1;x+=2) if (ph[y*gw+x]>VIS) c++;
      if (c>4) nonEmpty++;
    }
  }

  // 密度直方图熵
  const bins=new Array(16).fill(0);
  for (let i=0;i<ph.length;i+=3){ let b=(ph[i]/MAXV*15)|0; if(b>15)b=15; bins[b]++; }
  const tot=bins.reduce((a,b)=>a+b,0);
  let ent=0;
  for (const b of bins){ if(!b) continue; const p=b/tot; ent-=p*Math.log2(p); }

  return {
    lit: lit/ph.length,
    mean: sum/ph.length,
    max: mx,
    edge: gsum/nCell,
    coherence,
    spread: nonEmpty/(BX*BY),
    entropy: ent/4
  };
}
