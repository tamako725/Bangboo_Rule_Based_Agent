"""校验动作表情归档是否完整且与 emotion_frames 源帧逐字节一致。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path


ASSET_ROOT = Path(__file__).resolve().parent / "assets"
SOURCE_ROOT = ASSET_ROOT / "emotion_frames"
ARCHIVE_ROOT = ASSET_ROOT / "emotion"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_archive(directory: Path) -> None:
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    source = manifest["source"]
    frame_numbers = source["frames"]
    archived_frames = manifest["frames"]

    assert manifest["schema_version"] == 1
    assert manifest["playback"] == "loop"
    assert manifest["fps"] == 4.0
    assert len(frame_numbers) == len(archived_frames) > 0
    assert frame_numbers == sorted(frame_numbers), f"{directory.name}: 源帧顺序必须递增"

    for number, filename in zip(frame_numbers, archived_frames, strict=True):
        expected_name = f"frame_{number:02d}.png"
        assert filename == expected_name, f"{directory.name}: 清单顺序与源帧不一致"
        source_path = SOURCE_ROOT / source["category"] / filename
        archived_path = directory / filename
        assert source_path.is_file(), f"缺少源帧: {source_path}"
        assert archived_path.is_file(), f"缺少归档帧: {archived_path}"
        assert sha256(source_path) == sha256(archived_path), f"归档帧不等于源帧: {archived_path}"

    print(f"{manifest['action_code']}: {manifest['action_name']} · {len(archived_frames)} 帧 · {source['category']}")


def main() -> None:
    metadata = json.loads((ARCHIVE_ROOT / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["source_frame_library"]["fps"] == 4.0
    expected = {
        "M4-U0-I0-E0 睡觉": list(range(7, 15)),
        "M4-U0-I1-E0 半梦半醒": list(range(16)),
    }
    for directory_name, expected_frames in expected.items():
        directory = ARCHIVE_ROOT / directory_name
        verify_archive(directory)
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["source"]["frames"] == expected_frames
    print("表情动作归档自检通过")


if __name__ == "__main__":
    main()
