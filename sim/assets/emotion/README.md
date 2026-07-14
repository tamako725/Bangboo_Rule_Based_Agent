# 邦布动作表情库

目录结构与 `../motion/` 一致：每个已归档的动作使用“动作码 + 中文语义”目录，目录内存放该动作实际播放的 PNG 帧与 `manifest.json`。

`../emotion_frames/` 是不可变的源帧元数据：它按视觉类别（normal、sleepy 等）保存完整原始帧序列。动作目录中的 PNG 是从源帧库显式复制的归档副本；`manifest.json` 记录来源、帧区间、帧率与严格播放顺序。不要在动作目录中静默修改 PNG；应先更新源帧，再重新归档并运行：

```bash
python sim/verify_emotion_library.py
```

当前已归档：

- `M1-U0-I1-E0 温和找人`：BVH 帧绑定的 `dizzy/frame_00–03` 睁眼圆环变化序列、`sleepy/frame_07–14` 闭眼条形序列、再睁眼；
- `M4-U0-I0-E0 睡觉`：`sleepy/frame_07–14` 循环；
- `M4-U0-I1-E0 半梦半醒`：`sleepy/frame_00–15` 循环。
