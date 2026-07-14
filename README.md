# Bangboo Rule Based Agent

邦布的实时感知、规则决策与网页动作查看器。

## 保留的运行链路

```
摄像头（B线） + 麦克风（C线） + 触摸/IMU（D线）
                     │
                     ▼
             RuleBasedDecisionEngine
                     │
                     ▼
          bombu_decision_state.json
                     │
                     ▼
           邦布网页运动查看器
```

| 文件 | 职责 |
| --- | --- |
| `bombu_live_demo.py` | 实时联调主入口 |
| `line_b_dev.py` | 摄像头视觉感知 |
| `line_c_dev.py` | 麦克风、语音与音频感知 |
| `line_d_dev.py` | 触摸和 IMU 姿态感知 |
| `decision_engine.py` | 规则决策引擎 |
| `audio_process_worker.py` | C 线独立子进程 |
| `imu_touch_process_worker.py` | D 线独立子进程 |
| `sim/` | BVH 动作库与浏览器查看器 |

## 网页动作查看器

```bash
cd sim/robot_viewer
npx --yes pnpm@9.15.9 install
npx --yes pnpm@9.15.9 build
cd ../..
python sim/robot_viewer_server.py
```

打开 `http://127.0.0.1:8765`。可另开终端启动回放：

```bash
python sim/replay_decision_driver.py --loop
```

完整实时感知链路使用：

```bash
python bombu_live_demo.py
```
