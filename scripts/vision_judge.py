#!/usr/bin/env python3
"""
vision_judge.py — 用视觉模型当构图裁判

为什么需要它：欧拉五透镜测的是**局部纹理统计**（相位/频谱/方向），
而构图是**全局关系**（注意力落在哪、图底怎么分、视线怎么走）。
实测证明手写指标补不上这一块——两个假设（feature_frac、alpha_spread）
都被数据否掉，稀薄白线的值反而高于好图。

所以把构图判断交给视觉模型，输出结构化分数，供引导回路使用。

用法：
  python scripts/vision_judge.py img.png                  # 单张
  python scripts/vision_judge.py --batch a.png b.png ...  # 批量
  python scripts/vision_judge.py --model google/models/gemini-3.5-flash img.png
"""
from __future__ import annotations
import argparse, base64, io, json, sys, urllib.request
from pathlib import Path

GATEWAY = "http://127.0.0.1:3425/v1/chat/completions"
DEFAULT_MODEL = "tencent-cloud/hy-vision-2.0-instruct"

PROMPT = """你是一位严格的构图评审。这张图是程序生成的抽象图案（发光脉络在深色背景上）。

只评估**构图**，不要评价颜色好不好看、也不要评价"是不是抽象艺术"。

按 0-10 打分，并给一句话理由：

1. composition  — 构图是否成立：画面有没有组织，元素之间是否形成关系
2. focus        — 焦点是否明确：视线有没有落点，还是一盘散沙
3. figure_ground— 图底关系：主体与背景是否分离得清楚
4. negative     — 留白运用：空白是否被主动安排，还是只是"没画到"
5. depth        — 层次：有没有近/中/远的区别，还是全在一个平面上

严格要求：如果画面只是均匀铺满的纹理、或者只有几根孤立的线而没有组织，
composition 与 focus 都应给低分（≤4）。

只输出 JSON，不要任何其它文字：
{"composition":N,"focus":N,"figure_ground":N,"negative":N,"depth":N,"reason":"一句话"}"""


def encode_image(path: Path, max_edge: int = 640) -> str:
    from PIL import Image
    im = Image.open(path).convert("RGB")
    im.thumbnail((max_edge, max_edge), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode("ascii")


PAIR_PROMPT = """你是严格的构图评审。下面是两张程序生成的抽象图案（发光脉络在深色背景上）。

只判断**构图**：哪一张组织得更好、视线更有落点、图底关系更清楚、留白更被主动安排。
不要因为颜色好看或线条多就给高分——均匀铺满的纹理、或几根孤立无组织的线，都应该判差。

必须选一个，不许说"都好"或"差不多"。

只输出 JSON，不要任何其它文字：
{"better":"A" 或 "B","margin":1到5的整数（1=勉强更好，5=明显更好）,"reason":"一句话"}"""


def _post(body: dict, timeout: int) -> dict:
    req = urllib.request.Request(
        GATEWAY,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _extract_json(txt: str) -> dict:
    s, e = txt.find("{"), txt.rfind("}")
    if s < 0 or e <= s:
        raise ValueError(f"回复里没有 JSON：{txt[:200]}")
    return json.loads(txt[s:e+1])


def judge_pair(a: Path, b: Path, model: str = DEFAULT_MODEL, swap: bool = False) -> dict:
    """成对比较。LLM 的绝对打分会被压缩（实测三张不同质量的图都给 0.63），
    但成对比较的判别力强得多。swap=True 时交换 A/B 位置，用于检测位置偏好。"""
    ia, ib = (b, a) if swap else (a, b)
    body = {
        "model": model,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": PAIR_PROMPT + "\n\nA 是第一张，B 是第二张。"},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encode_image(ia)}"}},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encode_image(ib)}"}},
            ],
        }],
        "temperature": 0.1,
        "max_tokens": 200,
    }
    d = _extract_json(_post(body, 180)["choices"][0]["message"]["content"])
    pick = str(d.get("better", "")).strip().upper()[:1]
    winner = ia if pick == "A" else ib
    return {"winner": winner.name, "margin": d.get("margin", 1),
            "reason": d.get("reason", ""), "swapped": swap}


def judge(path: Path, model: str = DEFAULT_MODEL, timeout: int = 120) -> dict:
    b64 = encode_image(path)
    body = {
        "model": model,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": PROMPT},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
            ],
        }],
        "temperature": 0.2,
        "max_tokens": 300,
    }
    req = urllib.request.Request(
        GATEWAY,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        payload = json.loads(r.read().decode("utf-8"))

    txt = payload["choices"][0]["message"]["content"]
    # 从可能带 markdown 围栏的回复里抠出 JSON
    s, e = txt.find("{"), txt.rfind("}")
    if s < 0 or e <= s:
        raise ValueError(f"回复里没有 JSON：{txt[:200]}")
    d = json.loads(txt[s:e+1])

    keys = ["composition", "focus", "figure_ground", "negative", "depth"]
    vals = [float(d.get(k, 0)) for k in keys]
    # 合成一个 0~1 的构图分：焦点和构图权重最高
    w = {"composition": 0.32, "focus": 0.28, "figure_ground": 0.16, "negative": 0.14, "depth": 0.10}
    total = sum(float(d.get(k, 0)) * w[k] for k in keys) / 10.0
    return {
        "file": path.name,
        "score": round(total, 3),
        "raw": {k: d.get(k) for k in keys},
        "reason": d.get("reason", ""),
        "model": model,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("images", nargs="*")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--pair", nargs=2, metavar=("A", "B"), help="成对比较两张图")
    args = ap.parse_args()

    if args.pair:
        a, b = Path(args.pair[0]), Path(args.pair[1])
        # 双向各问一次，消除位置偏好
        r1 = judge_pair(a, b, args.model, swap=False)
        r2 = judge_pair(a, b, args.model, swap=True)
        agree = r1["winner"] == r2["winner"]
        print(f"A={a.name}  B={b.name}")
        print(f'  正向: {r1["winner"]} (margin {r1["margin"]})  {r1["reason"]}')
        print(f'  交换: {r2["winner"]} (margin {r2["margin"]})  {r2["reason"]}')
        print(f'  结论: {"一致 → " + r1["winner"] if agree else "不一致（位置偏好或真的接近）"}')
        return 0

    out = []
    for p in args.images:
        path = Path(p)
        if not path.is_file():
            print(f"跳过 {p}", file=sys.stderr)
            continue
        try:
            r = judge(path, args.model)
            out.append(r)
            if not args.json:
                raw = r["raw"]
                print(f'{path.name:16s} 构图={r["score"]:.3f}  '
                      f'成立={raw["composition"]} 焦点={raw["focus"]} 图底={raw["figure_ground"]} '
                      f'留白={raw["negative"]} 层次={raw["depth"]}')
                print(f'                 {r["reason"]}')
        except Exception as e:
            print(f"失败 {path.name}: {e}", file=sys.stderr)

    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif out:
        avg = sum(r["score"] for r in out) / len(out)
        print(f"\n平均构图分 {avg:.3f}  （模型 {args.model}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
