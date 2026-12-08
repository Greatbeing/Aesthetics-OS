#!/usr/bin/env node
/* render_image.mjs — 图像驱动流场渲染（由 render_image.py 调用）
   读 float32 亮度图 → 图像驱动模拟 → 彩虹/原色着色 → PNG */
import fs from "node:fs";
import { createField, encodePNG, applyBloom, upscale, mulberry32 } from "../lib/field.mjs";

const job = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const { gw, gh, seed, steps, scale, hue, anchor, gain, style, out } = job;
/* 辉光强度：图像重绘必须比自由生长低得多。
   自由生长时辉光营造氛围；重绘时它是**污染**——把亮部渗进暗部，
   纯黑背景被抬成灰蓝（实测第一版就是这个问题）。默认 0.18。 */
const bloom = job.bloom !== undefined ? job.bloom : 0.18;
/* 混合模式：0=纯场重绘，1=纯原图。
   人像/柔和光影用 0.3-0.5：保留原图质感，场作为叠加层。
   高对比字体/插画用 0：完全让场发挥。 */
const blend = job.blend !== undefined ? job.blend : 0.0;

const imgBuf = fs.readFileSync(job.img);
const IMG = new Float32Array(imgBuf.buffer, imgBuf.byteOffset, gw*gh);

const params = {
  sAngle:0.70, sDist: job.sdist !== undefined ? job.sdist : 9.0,
  turn: job.turn !== undefined ? job.turn : 0.45, speed:1.00,
  dep:0.34, decay:0.940, jitter:0.08,
  bias:"none", biasK:0, q:Math.PI/3,
  agents: Math.round(0.32*gw*gh),
  ...style,
};

const field = createField({ gw, gh, seed, params, imgMap:IMG, imgGain:gain, imgAnchor:anchor });
field.steps(steps);
const ph = field.ph();

/* ── 着色 ─────────────────────────────────────────────────────── */
const TAU = Math.PI*2;
const HUE_POLAR=360, HUE_RADIAL=96, HUE_CONC=44, HUE_FIELD=72;

/* OKLCH 彩虹：HSL 彩虹的感知亮度极不均匀（实测亮度 85~221），
   铺开后黄刺眼蓝发闷；OKLCH 亮度极差只有 20 */
const LUT = new Uint8Array(360*3);
{
  const toLinear=(L,C,hDeg)=>{const h=hDeg*Math.PI/180,a=C*Math.cos(h),b=C*Math.sin(h);
    const l_=L+0.3963377774*a+0.2158037573*b,m_=L-0.1055613458*a-0.0638541728*b,s_=L-0.0894841775*a-1.2914855480*b;
    const l=l_*l_*l_,m=m_*m_*m_,s=s_*s_*s_;
    return [4.0767416621*l-3.3077115913*m+0.2309699292*s,-1.2684380046*l+2.6097574011*m-0.3413193965*s,-0.0041960863*l-0.7034186147*m+1.7076147010*s];};
  const inG=(L,C,h)=>{const c=toLinear(L,C,h);return c[0]>=0&&c[0]<=1&&c[1]>=0&&c[1]<=1&&c[2]>=0&&c[2]<=1;};
  const clip=(L,C,h)=>{let lo=0,hi=C;for(let k=0;k<14;k++){const mid=(lo+hi)/2;if(inG(L,mid,h))lo=mid;else hi=mid;}return toLinear(L,lo,h);};
  const gm=x=>x<=0.0031308?12.92*x:1.055*Math.pow(x,1/2.4)-0.055;
  const t8=x=>Math.max(0,Math.min(255,Math.round(gm(Math.max(0,Math.min(1,x)))*255)));
  for(let i=0;i<360;i++){const c=clip(0.68,0.20,i);LUT[i*3]=t8(c[0]);LUT[i*3+1]=t8(c[1]);LUT[i*3+2]=t8(c[2]);}
}

/* 极角表：绕中心一圈走完整色环，首尾相接无接缝 */
const polA=new Float32Array(gw*gh), polR=new Float32Array(gw*gh);
{const cx=gw/2, cy=gh/2, maxR=Math.sqrt(cx*cx+cy*cy);
 for(let y=0;y<gh;y++)for(let x=0;x<gw;x++){const dx=x-cx,dy=y-cy,i=y*gw+x;
   polA[i]=Math.atan2(dy,dx)/TAU+0.5; polR[i]=Math.sqrt(dx*dx+dy*dy)/maxR;}}

/* 低频场调制：结构密处与疏处落在不同色相上 */
const HF_W=16, HF_H=9, hueF=new Float32Array(HF_W*HF_H);
{const bw=gw/HF_W, bh=gh/HF_H; let mx=0;
 for(let j=0;j<HF_H;j++)for(let i=0;i<HF_W;i++){let s=0,n=0;
   const x0=(i*bw)|0,x1=Math.min(gw,((i+1)*bw)|0),y0=(j*bh)|0,y1=Math.min(gh,((j+1)*bh)|0);
   for(let y=y0;y<y1;y+=2)for(let x=x0;x<x1;x+=2){s+=ph[y*gw+x];n++;}
   const v=n?s/n:0; hueF[j*HF_W+i]=v; if(v>mx)mx=v;}
 if(mx>0)for(let k=0;k<hueF.length;k++)hueF[k]/=mx;}
const sHF=(x,y)=>{const fx=(x/gw)*(HF_W-1),fy=(y/gh)*(HF_H-1);
  const i0=fx|0,j0=fy|0,i1=Math.min(HF_W-1,i0+1),j1=Math.min(HF_H-1,j0+1);
  const tx=fx-i0,ty=fy-j0;
  const a=hueF[j0*HF_W+i0],b=hueF[j0*HF_W+i1],c=hueF[j1*HF_W+i0],e=hueF[j1*HF_W+i1];
  return (a*(1-tx)+b*tx)*(1-ty)+(c*(1-tx)+e*tx)*ty;};

/* 原图配色（--hue source 或 --blend > 0 时都需要）*/
let SRC=null;
if ((hue === "source" || blend > 0) && fs.existsSync(job.rgb)){
  const b = fs.readFileSync(job.rgb);
  SRC = new Float32Array(b.buffer, b.byteOffset, gw*gh*3);
}

const rgba = new Uint8Array(gw*gh*4);
for (let y=0;y<gh;y++){
  const row=y*gw;
  for (let x=0;x<gw;x++){
    const i=row+x, v=ph[i], o4=i*4;
    if (v <= 0.006){ rgba[o4]=7; rgba[o4+1]=7; rgba[o4+2]=15; rgba[o4+3]=255; continue; }
    let t = v*0.42; if (t>1) t=1;
    const g = Math.pow(t,1.8);              // 陡峭曲线：亮芯收窄、边缘变陡
    
    // 场着色（彩虹或原色）
    let fr, fg, fb;
    if (SRC){
      const sr=SRC[i*3], sg=SRC[i*3+1], sb=SRC[i*3+2];
      const mx=Math.max(sr,sg,sb), mn=Math.min(sr,sg,sb);
      const sat = mx>0 ? (mx-mn)/mx : 0;
      const k = mx>0 ? 1/mx : 0;
      fr=sr*k; fg=sg*k; fb=sb*k;
      const o=((polA[i]*HUE_POLAR)|0)%360*3;
      const mix = 0.25*(1-sat);
      fr=fr*(1-mix)+LUT[o]/255*mix; fg=fg*(1-mix)+LUT[o+1]/255*mix; fb=fb*(1-mix)+LUT[o+2]/255*mix;
    } else {
      const hh=(polA[i]*HUE_POLAR + polR[i]*HUE_RADIAL + t*HUE_CONC + sHF(x,y)*HUE_FIELD + 720)%360;
      const o=(hh|0)*3;
      fr=LUT[o]/255; fg=LUT[o+1]/255; fb=LUT[o+2]/255;
    }
    
    // 混合：blend=0 纯场，blend=1 纯原图
    let r, gg, b;
    if (blend > 0 && SRC){
      const sr=SRC[i*3], sg=SRC[i*3+1], sb=SRC[i*3+2];
      r = sr*(1-blend) + fr*g*blend;
      gg = sg*(1-blend) + fg*g*blend;
      b = sb*(1-blend) + fb*g*blend;
    } else {
      r = fr*g; gg = fg*g; b = fb*g;
    }
    
    rgba[o4]  =(r*255)|0;
    rgba[o4+1]=(gg*255)|0;
    rgba[o4+2]=(b*255)|0;
    rgba[o4+3]=255;
  }
}

const big = upscale(applyBloom(rgba, gw, gh, bloom), gw, gh, scale);
fs.writeFileSync(out, encodePNG(big, gw*scale, gh*scale));
console.log(`渲染完成 ${gw*scale}×${gh*scale}`);
