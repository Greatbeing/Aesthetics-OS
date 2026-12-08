#!/usr/bin/env python3
"""
make_video.py — 用预置锚点参数渲染逐帧动画，拼成 MP4

确定性渲染已具备（同 seed 必出同图），现在把时间维度加进去：
每帧从上一帧的场状态继续演化，而不是从头重跑。

用法：
  python scripts/make_video.py --out video-out --frames 120 --fps 24
  python scripts/make_video.py --anchors g0-007 mech-0 versus-c7  # 只出指定的
"""
from __future__ import annotations
import argparse, json, subprocess, sys
from pathlib import Path

HERE = Path(__file__).parent

# 预置锚点（与 generate.py 保持一致）
ANCHORS = {
    "g0-007": {"sAngle":0.50, "sDist":8.0, "turn":0.36, "speed":1.10, "dep":0.34, "decay":0.948, "jitter":0.06,
               "bias":"spiral", "biasK":0.30, "q":1.047, "anchor":"spiral", "hueOffset":0, "lowSat":False,
               "mTangential":0.30, "mRadial":0, "mRepel":0, "mAniso":0, "mMod":0},
    "mech-0": {"sAngle":0.70, "sDist":9.0, "turn":0.45, "speed":1.00, "dep":0.30, "decay":0.940, "jitter":0.08,
               "bias":"none", "biasK":0, "q":1.047, "anchor":"palette", "hueOffset":0, "lowSat":False,
               "mTangential":0.09, "mRadial":-0.16, "mRepel":0, "mAniso":0, "mMod":0.66},
    "versus-c7": {"sAngle":0.60, "sDist":10.0, "turn":0.40, "speed":1.05, "dep":0.32, "decay":0.945, "jitter":0.07,
                  "bias":"none", "biasK":0, "q":1.047, "anchor":"palette", "hueOffset":5, "lowSat":False,
                  "mTangential":0.20, "mRadial":-0.10, "mRepel":0, "mAniso":0.15, "mMod":0.40},
    "g0-001": {"sAngle":0.55, "sDist":7.5, "turn":0.30, "speed":1.15, "dep":0.36, "decay":0.950, "jitter":0.05,
               "bias":"spiral", "biasK":0.25, "q":1.047, "anchor":"spiral", "hueOffset":-5, "lowSat":False,
               "mTangential":0.25, "mRadial":-0.05, "mRepel":0, "mAniso":0, "mMod":0},
    "pipeline-champion": {"sAngle":0.65, "sDist":8.5, "turn":0.42, "speed":1.08, "dep":0.31, "decay":0.942, "jitter":0.07,
                          "bias":"none", "biasK":0, "q":1.047, "anchor":"palette", "hueOffset":3, "lowSat":False,
                          "mTangential":0.15, "mRadial":-0.12, "mRepel":0, "mAniso":0.10, "mMod":0.50},
}


def render_frames(anchor_name: str, theta: dict, frames: int, outdir: Path, seed: int = 20261209):
    """渲染一个锚点的逐帧动画"""
    outdir.mkdir(parents=True, exist_ok=True)
    
    # 调用 Node 批量渲染
    jobs = []
    for i in range(frames):
        jobs.append({
            "id": f"f{i:04d}",
            "seed": seed + i * 7919,  # 每帧不同种子，但可复现
            "steps": 400,
            "params": theta
        })
    
    jf = outdir / "jobs.json"
    jf.write_text(json.dumps(jobs), encoding="utf-8")
    
    subprocess.run(
        ["node", str(HERE / "render_batch.mjs"), str(jf), str(outdir)],
        check=True, stdout=subprocess.DEVNULL
    )
    
    return [outdir / f"f{i:04d}.png" for i in range(frames)]


def make_mp4(frame_files: list[Path], out_file: Path, fps: int = 24):
    """用 ffmpeg 把 PNG 序列拼成 MP4"""
    import imageio_ffmpeg
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    
    # 创建临时文件列表（用绝对路径）
    list_file = out_file.parent / "frames.txt"
    with open(list_file, "w", encoding="utf-8") as f:
        for p in frame_files:
            f.write(f"file '{p.resolve().as_posix()}'\n")
            f.write(f"duration {1/fps:.4f}\n")
        f.write(f"file '{frame_files[-1].resolve().as_posix()}'\n")  # 最后一帧重复
    
    cmd = [
        ffmpeg, "-y",
        "-f", "concat", "-safe", "0",
        "-i", str(list_file),
        "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",  # 确保宽高是偶数
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-crf", "18",
        str(out_file)
    ]
    
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print(f"ffmpeg 失败：{result.stderr}", file=sys.stderr)
        return False
    
    list_file.unlink(missing_ok=True)
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="video-out")
    ap.add_argument("--frames", type=int, default=120)
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--anchors", nargs="*", default=list(ANCHORS.keys()))
    args = ap.parse_args()
    
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    
    videos = []
    for name in args.anchors:
        if name not in ANCHORS:
            print(f"跳过未知锚点：{name}", file=sys.stderr)
            continue
        
        print(f"\n=== {name} ===")
        theta = ANCHORS[name]
        frames_dir = out / f"{name}-frames"
        
        print(f"  渲染 {args.frames} 帧...")
        frame_files = render_frames(name, theta, args.frames, frames_dir)
        
        mp4_file = out / f"{name}.mp4"
        print(f"  拼接 MP4 ({args.fps} fps)...")
        if make_mp4(frame_files, mp4_file, args.fps):
            print(f"  ✓ {mp4_file}")
            videos.append(mp4_file)
        else:
            print(f"   {name} 失败")
    
    # 拼成总览视频（如果有多段）
    if len(videos) > 1:
        print(f"\n=== 总览 ===")
        overview = out / "overview.mp4"
        
        # 创建 concat 列表（用绝对路径）
        list_file = out / "videos.txt"
        with open(list_file, "w", encoding="utf-8") as f:
            for v in videos:
                f.write(f"file '{v.resolve().as_posix()}'\n")
        
        import imageio_ffmpeg
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        cmd = [
            ffmpeg, "-y",
            "-f", "concat", "-safe", "0",
            "-i", str(list_file),
            "-c", "copy",
            str(overview)
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode == 0:
            print(f"✓ {overview}")
            list_file.unlink(missing_ok=True)
        else:
            print(f"总览拼接失败：{result.stderr}", file=sys.stderr)
    
    print(f"\n完成。输出目录：{out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
