#!/usr/bin/env python3
"""
render_image.py — 用涌现流场把任意图像「重绘」成有机结构

定位：场**不生成内容**，只负责画法。内容来自真实生图模型（SenseNova / agnes）
或任何现成图像。产物既有原图的内容，又有自组织结构的有机质感。

三个环节：
  1. 预处理（PIL）：缩放到网格尺寸 → 灰度 → 归一化 → 写原始字节
  2. 渲染（Node/field.mjs）：图像驱动流场，粒子沿结构生长
  3. 输出：PNG

图像驱动的三个关键设计（实现在 lib/field.mjs）：
  · 初始信息素 = 图像亮度       → 粒子从第一步就嗅到结构
  · 沉积量按图像亮度调制        → 暗部不沉积，内容不被填平
  · 每步向图像轻微锚定          → 抵消扩散的模糊，细节不糊掉

用法：
  python scripts/render_image.py 图.png --out 重绘.png
  python scripts/render_image.py 图.png --out 1.png --steps 400 --style spiral
  python scripts/render_image.py 图.png --out 1.png --hue source   # 保留原图配色
"""
from __future__ import annotations
import argparse, json, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parent

# 画法预设：机制组合决定"笔触性格"，内容始终来自图像
STYLES = {
    "network":  dict(mTangential=0.0,  mRadial=0.0,   mRepel=0.0,  mAniso=0.0,  mMod=0.0),
    "spiral":   dict(mTangential=0.30, mRadial=0.0,   mRepel=0.0,  mAniso=0.0,  mMod=0.25),
    "radial":   dict(mTangential=0.0,  mRadial=0.22,  mRepel=0.0,  mAniso=0.0,  mMod=0.15),
    "lichen":   dict(mTangential=0.0,  mRadial=0.0,   mRepel=0.55, mAniso=0.0,  mMod=0.55),
    "brush":    dict(mTangential=0.0,  mRadial=0.0,   mRepel=0.0,  mAniso=0.55, mMod=0.20),
}


def prep_image(src: Path, gw: int, gh: int, blur: float, invert: bool,
               gamma: float, tmpdir: Path) -> tuple[Path, dict]:
    """缩放 → 灰度 → 归一化 → 写 float32 原始字节"""
    from PIL import Image, ImageFilter
    import numpy as np

    im = Image.open(src).convert("RGB")
    # 先按目标网格的宽高比裁切，避免拉伸变形
    tw, th = gw, gh
    src_ar, dst_ar = im.width / im.height, tw / th
    if src_ar > dst_ar:                      # 原图更宽：裁两侧
        new_w = int(round(im.height * dst_ar))
        x0 = (im.width - new_w) // 2
        im = im.crop((x0, 0, x0 + new_w, im.height))
    elif src_ar < dst_ar:                    # 原图更高：裁上下
        new_h = int(round(im.width / dst_ar))
        y0 = (im.height - new_h) // 2
        im = im.crop((0, y0, im.width, y0 + new_h))

    im = im.resize((tw, th), Image.LANCZOS)
    if blur > 0:
        im = im.filter(ImageFilter.GaussianBlur(blur))

    rgb = np.asarray(im, dtype=np.float32) / 255.0
    gray = 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]
    if invert:
        gray = 1.0 - gray
    if gamma != 1.0:
        gray = np.power(np.clip(gray, 0, 1), gamma)

    # 归一化到 0..1 的满幅，避免低对比图整体偏暗
    lo, hi = float(gray.min()), float(gray.max())
    if hi - lo > 1e-6:
        gray = (gray - lo) / (hi - lo)

    raw = tmpdir / "img.f32"
    gray.astype("<f4").tofile(raw)
    # 原图配色（--hue source 时用）
    rgb_raw = tmpdir / "rgb.f32"
    rgb.astype("<f4").tofile(rgb_raw)
    return raw, {"lo": lo, "hi": hi, "mean": float(gray.mean())}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--out", required=True)
    ap.add_argument("--cells", type=int, default=57600, help="网格总格数（决定细节量）")
    ap.add_argument("--steps", type=int, default=300)
    ap.add_argument("--style", default="network", choices=list(STYLES))
    ap.add_argument("--seed", type=int, default=20261210)
    ap.add_argument("--blur", type=float, default=0.0, help="预处理高斯模糊半径（网格单位）")
    ap.add_argument("--gamma", type=float, default=1.0, help=">1 压暗中间调，突出主体")
    ap.add_argument("--invert", action="store_true", help="反相（白底黑字用）")
    ap.add_argument("--anchor", type=float, default=0.25,
                    help="图像锚定强度。这是「忠实 vs 涌现」的旋钮："
                         "0=纯涌现（细节会糊掉）、0.45=几乎复制原图（失去场的质感）。"
                         "0.25 是实测的平衡点")
    ap.add_argument("--gain", type=float, default=1.6, help="初始信息素强度")
    ap.add_argument("--hue", default="field", choices=["field", "source"],
                    help="field=场的彩虹极角谱；source=保留原图配色")
    ap.add_argument("--scale", type=int, default=4, help="输出放大倍数")
    ap.add_argument("--bloom", type=float, default=0.18,
                    help="辉光强度。内容重绘必须低：辉光会把亮部渗进暗部，"
                         "纯黑背景被抬成灰蓝。自由生长时用 0.45 营造氛围")
    ap.add_argument("--blend", type=float, default=0.0,
                    help="混合模式：0=纯场重绘（默认），1=纯原图。"
                         "0.3-0.5 适合人像/柔和光影：保留原图质感，场作为叠加层")
    ap.add_argument("--sdist", type=float, default=None,
                    help="传感器距离（网格单位）。这是内容重绘最关键的参数："
                         "场是结构放大器，sDist 决定它放大的尺度。"
                         "默认按网格自动取 ~1.6%%（保留图像细节）；"
                         "自由生长的默认 9 对内容图太粗，会把细节重组成粗网络")
    ap.add_argument("--turn", type=float, default=None, help="转向强度（默认 0.45）")
    args = ap.parse_args()

    src = Path(args.image)
    if not src.is_file():
        print(f"⛔ 图像不存在：{args.image}", file=sys.stderr)
        return 1

    from PIL import Image
    with Image.open(src) as im:
        ar = im.width / im.height
    gw = max(40, int(round((args.cells * ar) ** 0.5)))
    gh = max(40, int(round(gw / ar)))
    # 网格尺寸须为偶数，放大后编码更稳
    gw += gw % 2
    gh += gh % 2

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        raw, info = prep_image(src, gw, gh, args.blur, args.invert, args.gamma, tmp)

        # 传感器距离默认按网格尺度自动取：场是结构放大器，
        # sDist 相对网格太粗就会把图像细节重组成粗网络（实测 desire 系列
        # 用自由生长的 sDist=9 时内容完全认不出来）
        sdist = args.sdist if args.sdist is not None else max(1.2, min(gw, gh)*0.016)
        style = dict(STYLES[args.style])
        job = {
            "gw": gw, "gh": gh, "seed": args.seed, "steps": args.steps,
            "scale": args.scale, "hue": args.hue, "bloom": args.bloom,
            "anchor": args.anchor, "gain": args.gain,
            "sdist": sdist,
            "turn": args.turn if args.turn is not None else 0.45,
            "blend": args.blend,
            "img": str(raw), "rgb": str(tmp / "rgb.f32"),
            "style": style, "out": str(Path(args.out).resolve()),
        }
        jf = tmp / "job.json"
        jf.write_text(json.dumps(job), encoding="utf-8")

        r = subprocess.run(["node", str(HERE / "render_image.mjs"), str(jf)],
                           capture_output=True, text=True)
        if r.returncode != 0:
            print(f"⛔ 渲染失败：\n{r.stderr}", file=sys.stderr)
            return 1
        print(r.stdout.strip())

    print(f"网格 {gw}×{gh}  画法 {args.style}  {args.steps} 步  "
          f"亮度范围 {info['lo']:.2f}–{info['hi']:.2f}  均值 {info['mean']:.2f}")
    print(f"输出：{args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
