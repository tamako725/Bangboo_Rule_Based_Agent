# 邦布运动查看器

本目录提供不依赖 Isaac Sim 的邦布头部运动回放。

```
bombu_live_demo.py / replay_decision_driver.py / interactive_driver.py
                              │
                              ▼
                 bombu_decision_state.json
                              │
                              ▼
                robot_viewer_server.py
          动作库 + 空间注视 → 浏览器 URDF 查看器
```

## 启动

首次安装和构建前端：

```bash
cd sim/robot_viewer
npx --yes pnpm@9.15.9 install
npx --yes pnpm@9.15.9 build
cd ../..
```

启动查看器：

```bash
python sim/robot_viewer_server.py
```

服务启动后会自动打开默认浏览器；如需只启动服务，追加 `--no-browser`。页面会自动加载邦布的 URDF、7 个关节、程序化表情屏和动作控制面板。

## 原子表情编排

查看器运行时不再读取 PNG 表情帧，而是使用 [FaceTimeline.js](robot_viewer/src/motion/FaceTimeline.js)。其中：

- `FACE_PRIMITIVES` 定义椭圆环、椭圆弧、横条、尖括号和叉号等基础图元；
- `SOURCE_FACE_TIMELINES` 为 normal、serious、happy、sad、sleepy、excited、dizzy 各保留原 PNG 的完整 `frame_00 → frame_15` 4 FPS 时序；
- `FACE_ATOMIC_FRAMES` 为上述每个源帧记录独立的左右位置、旋转、尺度和镜像参数；不会把一侧图元强行镜像到另一侧；
- `ACTION_FACE_TIMELINES` 恢复原 PNG 查看器已有的动作码→类别映射，并引用对应的源帧序列。

修改后在 `sim/robot_viewer` 中运行 `npm run verify:face`，可校验七类源表情的 16 帧完整性、类别映射与 M1 闭眼条的镜像对称性。

`M4U0I0E0`（睡觉）只循环 `sleepy/frame_07–14`；`M4U0I1E0`（半梦半醒）循环完整的 `sleepy/frame_00–15`。

`assets/emotion_frames/` 是 PNG 源帧元数据；动作级归档位于 `assets/emotion/`，目录格式与 `assets/motion/` 相同。所有动作映射都只能引用元数据的连续帧区间。当前 `M1U0I1E0`（温和找人）在两个睁眼 BVH 区间循环 `dizzy/frame_00–03` 的圆环尺寸变化序列，中间循环 `sleepy/frame_07–14` 的闭眼条形序列；`M4U0I0E0`（睡觉）归档 `sleepy/frame_07–14`，`M4U0I1E0`（半梦半醒）归档 `sleepy/frame_00–15`。可用 `python sim/verify_emotion_library.py` 校验归档帧与源帧一致。

`M1U0I1E0`（温和找人）是首个 BVH 帧绑定示例：其专属动画只播放有效的 `0–141` 帧，并将屏幕严格同步为 `0–32: m1_search_open`、`33–51: m1_search_closed`、`52–141: m1_search_open`。配置见 `BVH_FRAME_FACE_TIMELINES`；查看器状态栏会显示当前同步的 BVH 帧号。

页面的“人脸目标位置”可手动输入相对基座的 X（前）、Y（左/右）、Z（高）坐标，立即观察头部注视变化。也可用 `W/S` 前后、`A/D` 左右、`Q/E` 上下微调（每次 5 厘米）。点击“跟随决策”会清除手动覆盖，恢复使用决策 JSON 中的 `face_target`（没有该字段时使用默认目标）。

## 动作来源

默认读取仓库根目录的 `bombu_decision_state.json`。可在另一终端运行任意写端：

```bash
python sim/replay_decision_driver.py --loop
python sim/interactive_driver.py
python bombu_live_demo.py
```

也可固定查看一个动作：

```bash
python sim/robot_viewer_server.py --fixed-code M2U1I1E1
```

## 主要文件

| 文件 | 职责 |
| --- | --- |
| `bvh_motion.py` | BVH 动画到 7 关节目标的坐标转换 |
| `action_motion_library.py` | 动作码、相位和贝塞尔切换状态机 |
| `spatial_attention.py` | 人脸目标驱动的注视叠加 |
| `decision_command_io.py` | 决策 JSON 读写桥 |
| `robot_viewer_server.py` | 本地 HTTP 服务和动作目标 API |
| `robot_viewer/` | 专用 Three.js + URDF 前端 |
| `robot_viewer/src/motion/FaceTimeline.js` | 表情基础图元、原子帧与动作码时间线 |
| `assets/motion/` | 运行时 BVH 动作资产 |
| `assets/small_head_ear/` | 浏览器使用的 URDF 与 STL 网格 |
| `assets/emotion_frames/` | PNG 源帧元数据（当前不参与运行时渲染） |
| `assets/emotion/` | 按动作码归档的表情帧副本与清单 |
