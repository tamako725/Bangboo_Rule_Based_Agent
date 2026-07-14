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

打开 `http://127.0.0.1:8765`。页面会自动加载邦布的 URDF、7 个关节、表情屏和动作控制面板。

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
| `assets/motion/` | 运行时 BVH 动作资产 |
| `assets/small_head_ear/` | 浏览器使用的 URDF 与 STL 网格 |
| `assets/emotion_frames/` | 表情屏 PNG 帧 |
