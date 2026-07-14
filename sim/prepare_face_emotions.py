"""Render the supplied Lottie facial expressions into Isaac Sim texture frames.

The source assets use Lottie JSON.  USD Preview Surface cannot play Lottie directly,
so this helper renders 16 evenly spaced frames for every source animation with the
locally installed Google Chrome.  The simulation then cycles those PNG files at 4 FPS.

Run from the repository root:

    python sim/prepare_face_emotions.py
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = REPO_ROOT / "Bangboo_Head-main/assets/emotion/邦布面部表情Lottie动画"
OUTPUT_ROOT = REPO_ROOT / "sim/assets/emotion_frames"
FRAME_COUNT = 16
OUTPUT_WIDTH = 640
OUTPUT_HEIGHT = 262

ANIMATIONS = {
    "normal": "1. 常态/瞳孔放大缩小4秒.html",
    "serious": "2. 认真/认真表情过渡动画4秒.html",
    # The vendor package stores these two demo names percent-encoded on disk.
    "sad": "3. 委屈/demo/%E5%A7%94%E5%B1%88%E5%93%AD%E9%97%AD%E7%9C%BC%E5%86%8D%E7%9D%81%E5%BC%80.html",
    "sleepy": "4. 眨眼切换、睡觉/犯困睡觉.html",
    "happy": "5. 开心/开心过渡动画.html",
    "excited": "6. 激动/激动过渡动画.html",
    "dizzy": "7. 晕/晕过渡动画.html",
}


def _animation_frame_range(html_path: Path) -> tuple[float, float]:
    """Read matching JSON metadata; HTML previews and JSON share a stem."""
    json_path = html_path.with_suffix(".json")
    if not json_path.exists():
        # The grievance preview lives in demo/ while its source JSON lives above it.
        json_path = html_path.parent.parent / "委屈眨眼2次.json"
    with json_path.open(encoding="utf-8") as stream:
        data = json.load(stream)
    return float(data["ip"]), float(data["op"])


def _frozen_frame_html(html_path: Path, frame: int, output_path: Path) -> None:
    """Insert a delayed goToAndStop after the vendor preview starts its Lottie."""
    source = html_path.read_text(encoding="utf-8")
    needle = "anim = lottie.loadAnimation(params);"
    if needle not in source:
        raise RuntimeError(f"无法在 Lottie 预览中定位播放器初始化: {html_path}")
    replacement = (
        f"{needle}\n"
        # A timeout lets the SVG renderer build before the requested keyframe is set.
        f"    setTimeout(() => anim.goToAndStop({frame}, true), 100);"
    )
    output_path.write_text(source.replace(needle, replacement, 1), encoding="utf-8")


def _chrome() -> str:
    executable = shutil.which("google-chrome") or shutil.which("chromium")
    if executable is None:
        raise RuntimeError("找不到 google-chrome/chromium，无法把 Lottie 渲染为屏幕纹理")
    return executable


def render() -> None:
    chrome = _chrome()
    if not SOURCE_ROOT.exists():
        raise FileNotFoundError(f"找不到 Lottie 资产目录: {SOURCE_ROOT}")
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, list[str]] = {}

    with tempfile.TemporaryDirectory(prefix="bangboo-face-chrome-") as profile_dir:
        for emotion, relative_html in ANIMATIONS.items():
            html_path = SOURCE_ROOT / relative_html
            if not html_path.exists():
                raise FileNotFoundError(f"找不到 {emotion} 的 HTML 预览: {html_path}")
            start_frame, end_frame = _animation_frame_range(html_path)
            emotion_dir = OUTPUT_ROOT / emotion
            emotion_dir.mkdir(exist_ok=True)
            frames: list[str] = []
            for frame_index in range(FRAME_COUNT):
                # Sample evenly across the authored Lottie frame range.
                lottie_frame = round(
                    start_frame + (end_frame - start_frame - 1) * frame_index / FRAME_COUNT
                )
                frame_path = emotion_dir / f"frame_{frame_index:02d}.png"
                preview_path = Path(profile_dir) / f"{emotion}_{frame_index:02d}.html"
                _frozen_frame_html(html_path, lottie_frame, preview_path)
                command = [
                    chrome,
                    "--headless=new",
                    "--no-sandbox",
                    "--disable-gpu",
                    "--hide-scrollbars",
                    f"--user-data-dir={profile_dir}",
                    f"--window-size={OUTPUT_WIDTH},{OUTPUT_HEIGHT}",
                    "--virtual-time-budget=500",
                    f"--screenshot={frame_path}",
                    preview_path.as_uri(),
                ]
                subprocess.run(
                    command,
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                frames.append(str(frame_path.relative_to(OUTPUT_ROOT)))
            manifest[emotion] = frames
            print(f"[face-emotion] rendered {emotion}: {FRAME_COUNT} frames")

    with (OUTPUT_ROOT / "manifest.json").open("w", encoding="utf-8") as stream:
        json.dump({"fps": 4.0, "animations": manifest}, stream, indent=2)
        stream.write("\n")
    print(f"[face-emotion] wrote {OUTPUT_ROOT / 'manifest.json'}")


if __name__ == "__main__":
    render()
