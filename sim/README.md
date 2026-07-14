# 邦布头部 Isaac Sim 仿真

用本机 Isaac Sim 5.1.0 + IsaacLab（conda 环境 `env_isaaclab`）仿真"脖子结构（带耳朵）"，
验证感知-决策系统输出的动作切换自然度和表现力。

## 架构

```
实时模式:  bombu_live_demo.py（摄像头/麦克风/硬件真实感知）──┐
                                                            ├─> bombu_decision_state.json
回放模式:  sim/replay_decision_driver.py（预设感知剧本/手动动作码）──┘        │
                                                                             ▼
                                              sim/bangboo_head_sim.py（Isaac Sim，轮询读取）
                                              动作库 → 空间注视叠加 → 贝塞尔混合 → PD位置控制 → 7关节
```

- 决策结果通过 JSON 文件传递（沿用本仓库既有的原子写+轮询模式），仿真端不区分命令来自实时还是回放。
- 动作库（`action_motion_library.py`）已接入 `assets/motion/动画/` 的 13 个动作：
  三段式动画为待机(M4U0I0E1)、安静陪伴(M4U0I1E1)、睡觉(M4U0I0E0)、半梦半醒(M4U0I1E0)、
  开心撒娇热烈欢迎(M2U0I1E1)、受惊生气抗议(M2U1I0E1)、戒备偷看(M2U1I1E0)；
  连贯动画为主动邀请关注(M1U0I1E1)、低强度接收(M2U0I0E0)、短促确认(M2U0I0E1)、
  害羞慌张(M2U1I1E1)、装睡偷看(M4U1I1E0)；温柔回应(M2U0I1E0)在运行时切为主体段和独立渐出段。
  三段式动作按"渐入→循环→渐出"相位状态机播放：
  切入播渐入后无缝进循环；首尾不闭合的循环段自动裁切出闭合周期播放，避免回绕抖动；
  连贯动画播完整段后自动贝塞尔切回待机；同一个外部动作码保持不变时不会重复触发；
  任意动作切到半梦半醒时使用 5s 收束过渡，从当前轨迹连续衰减并叠加半梦半醒渐入；
  切出先播完渐出再过渡到下一个动作（渐出期间决策再变以最新为准）；
  SAFETY_OVERRIDE/COMMAND_STOP 跳过渐出立即打断。
  其余 19 种母型 + 2 个特殊通道按 M/E/U/I 语义生成固定姿态（`POSE_OVERRIDES` 可精调），
  有新动画资产后往 `MOTION_GROUPS` 或 `SINGLE_MOTIONS` 加一个条目即可接入。
- 切换混合：普通切换 0.4s 三次贝塞尔缓动，渐出接缝/紧急打断 0.15s，全程无目标跳变
  （自检保证切换速度不超过动画资产本身的最快动作）。
- 空间注视（`spatial_attention.py`）：根据人工确认的任务帧，用人脸 Marker 的实时方向替换
  BVH 中固定的目标方向，同时保留点头、侧倾、偷看和耳朵表演。`M3U0I1E1` 不参与空间对齐；
  安静陪伴会在人脸和附近随机偏移点之间间歇漂移。

## 文件

| 文件 | 作用 |
| --- | --- |
| `prepare_urdf.py` | 把 SolidWorks 导出的带耳朵 URDF 整理成 Isaac 可导入的副本（跑一次） |
| `assets/small_head_ear/` | 整理后的 URDF/mesh 和转换出的 USD |
| `bvh_motion.py` | BVH→7关节目标转换（Blender→Isaac 坐标映射，含耳朵；可单独运行自检） |
| `action_motion_library.py` | action_code→关节轨迹 + 切换混合（可单独运行自检） |
| `spatial_attention.py` | 人脸目标方向、确认帧掩码和安静陪伴漂移调度（纯 NumPy，可单测） |
| `decision_command_io.py` | 决策 JSON 命令桥（写端/读端共用） |
| `replay_decision_driver.py` | 回放驱动（剧本模式/手动动作码模式） |
| `interactive_driver.py` | 交互式驱动（终端按键实时切换动作） |
| `bangboo_head_sim.py` | Isaac Sim 仿真主脚本 |
| `robot_viewer_server.py` | 基于浏览器 robot_viewer 的运动查看服务；无需 Isaac Sim |

## 浏览器运动查看器（无需 Isaac Sim）

`robot_viewer` 负责加载 `small_head_ear.urdf` 和渲染，Python 服务仍沿用现有
`ActionMotionLibrary` 与 `SpatialAttentionController`；动作码、渐入/循环/渐出、
动作切换、人脸注视和 `yaw_link` 上的表情屏均与 Isaac Sim 同步。此模式是**运动学查看**，
不包含 Isaac 的 PhysX/PD 跟踪滞后。

首次构建前端（只需一次；本机只有 Node.js 时可直接使用 `npx`）：

```bash
cd sim/robot_viewer
npx --yes pnpm@9.15.9 install --frozen-lockfile
npx --yes pnpm@9.15.9 build
cd ../..
```

启动服务：

```bash
python sim/robot_viewer_server.py
```

浏览器打开 `http://127.0.0.1:8765`。此页面是邦布专用播放器：自动加载邦布 URDF、
表情屏与动作面板，不提供普通 robot_viewer 的文件加载、模型图、Joints 或 Editor 界面；
默认轮询 `bombu_decision_state.json`，可与任何现有写端并行运行：

```bash
python sim/replay_decision_driver.py --loop
# 或 python sim/interactive_driver.py
# 或 python bombu_live_demo.py
```

右上角“邦布运动查看器”面板可手动选择任意动作码；选“跟随决策 JSON”会恢复命令文件的
实时跟随。`--fixed-code M2U1I1E1` 可固定查看一个动作，
`--disable-face-target` 可关闭空间注视叠加。

## 使用

所有命令都在仓库根目录（`~/project/Bangboo_Rule_Based_Agent`）执行；
仿真脚本需要 `env_isaaclab` 环境：

```bash
source ~/miniconda3/etc/profile.d/conda.sh && conda activate env_isaaclab
cd ~/project/Bangboo_Rule_Based_Agent
```

### 核心脚本速查

#### `python sim/bangboo_head_sim.py`

启动 Isaac Sim 头部仿真窗口，加载 `small_head_ear` USD，轮询读取
`bombu_decision_state.json`，把当前 `action_code` 转成 7 个关节目标并用 PD 控制跟踪。
GUI 模式会创建 `Action State` 浮窗，实时显示正在播放的动作、相位、目标动作和 E/U/I 状态。

常用方式：

```bash
# 可视化运行：由 replay/interactive/live demo 写入命令文件，本脚本负责仿真播放
python sim/bangboo_head_sim.py

# 固定播放单个动作码：绕过命令文件，适合检查某个动作或 BVH 映射
python sim/bangboo_head_sim.py --fixed_code M2U1I1E1

# 无窗口冒烟测试：跑固定步数后退出，适合验证环境、关节名和 PD 跟踪
python sim/bangboo_head_sim.py --headless --max_steps 600 --fixed_code M2U1I1E1

# 指定 USD：默认使用 sim/assets/small_head_ear/usd/small_head_ear.usd
python sim/bangboo_head_sim.py --usd /path/to/model.usd

# 指定人脸Marker初始世界坐标；默认是 0.65 0.0 0.48（米）
python sim/bangboo_head_sim.py --face_target 0.65 0.20 0.55

# 对照原始BVH，不创建Marker也不叠加空间注视
python sim/bangboo_head_sim.py --disable_face_target
```

要点：

- 可视化模式默认使用 `sim/isaaclab.python.no_sensors.kit`，避免无关传感器扩展阻塞启动。
- 不带 `--fixed_code` 时只读命令文件，不负责产生动作码；动作码由
  `interactive_driver.py`、`replay_decision_driver.py` 或 `bombu_live_demo.py` 写入。
- `--headless` 下跳过渲染，只用于冒烟测试或 CI 式检查。
- 如需让写端和读端使用其他命令文件，设置同一个 `BOMBU_DECISION_STATE_PATH`。
- 人脸 Marker 默认显示为橙色球。Isaac 窗口聚焦时，`W/S` 前后移动、`A/D` 左右移动、
  `Q/E` 上下移动、`C` 恢复启动坐标，每次移动 `0.05m`。
- 动作面板默认放在 Isaac 右侧工具区；可用 `BOMBU_HUD_X`、`BOMBU_HUD_Y` 调整浮窗位置，
  或设置 `BOMBU_DISABLE_HUD=1` 关闭浮窗。

### 面部表情显示屏

仿真会在 `yaw_link` 的面部局部坐标放置一块非物理的自发光屏幕。屏幕每次更新都直接跟随
PhysX 读取的 `yaw_link` 位姿，因此会随头部的俯仰、横滚和偏航一起移动，不会落在地面。
屏幕使用 `Bangboo_Head-main/assets/emotion/邦布面部表情Lottie动画/` 中的 Lottie 资产：

```bash
# 首次运行，或更新 Lottie 文件后执行一次；需要本机安装 Google Chrome/Chromium
python sim/prepare_face_emotions.py
```

该命令将 7 组 Lottie 动画离线渲染为每组 16 张 PNG（4 FPS），存入
`sim/assets/emotion_frames/`。该目录是可再生缓存，不纳入 Git。运行仿真时按实际播放的
`action_code` 切换：M4 待机→常态、M4 睡眠→犯困、M1/M2 警觉→认真、M2/M3 正向互动→开心/
激动、M3 负向触摸→委屈，`SAFETY_OVERRIDE`→晕。

空间动作采用运行时逻辑切分，不改写原 BVH。当前人工确认的局部帧边界如下：

| 动作 | 空间任务帧 |
| --- | --- |
| `M1U0I1E1` | 10-27 转向，103-120 转开；第二拍使用对应的 130-147、223-240 |
| `M2U0I0E0` | 80-95 转向，125-140 退出 |
| `M2U0I0E1` | 80-100 转向，101-130 锁定，130-171 退出 |
| `M2U0I1E0` | 0-150 全程围绕目标表演，150-165 仅在动作切换时播放独立渐出 |
| `M2U0I1E1` | 三段动作均围绕当前人脸方向表演 |
| `M2U1I1E0` | 0-13 首次转向；后续转开与多次小幅偷看按源 yaw 进度重定向 |
| `M2U1I1E1` | 0-9 确定方向，116-137 退出 |
| `M4U1I1E0` | 106-152、316-459 两次转向再转开的偷看 |

转向/退出区间使用源 BVH 的 yaw 进度替换目标基准，锁定区间保留相对目标的表演残差；
因此点头、侧倾、耳朵以及“转开”的方向和节奏不会被目标跟随覆盖。`M3U0I1E1` 不做空间对齐；
`M4U0I1E1` 会间歇看向附近随机位置，再用贝塞尔曲线漂移回人脸。

#### `python sim/interactive_driver.py`

启动终端交互式动作驱动，不打开 Isaac 窗口，只负责把按键转换成决策 JSON。
通常需要另开一个终端先运行 `python sim/bangboo_head_sim.py`。

常用方式：

```bash
# 直接模式：按键直接下发 action_code，最适合观察任意两个动作之间的切换
python sim/interactive_driver.py

# 引擎模式：按键模拟感知输入，经 RuleBasedDecisionEngine 决策后再下发
python sim/interactive_driver.py --engine
```

直接模式按键不需要回车：`1`~`9` 触发已有 BVH 动作，`a/s/d/f` 触发 M 通道典型动作，
`z/x` 触发安全保护/语音急停，`←/→` 改 M 通道，`e/u/i` 切换 E/U/I 位，
`0` 回到待机，`h` 重绘帮助，`q` 退出。单段连贯动画播完会自动回待机；
如果要立刻重播同一个单段动作，先切到其他动作码再切回来。

引擎模式按键用于模拟真实感知事件：`a` 有人靠近，`s` 喊邦布，`d` 摸头，
`p` 夸奖，`!` 跌落，`x` 喊停，`f` 空场，`r` 重置引擎。

### 1. 可视化 + 回放剧本（推荐先跑这个）

终端A（Isaac Sim 窗口，首次启动要等 shader 编译，1-3 分钟）：

```bash
python sim/bangboo_head_sim.py
```

终端B（回放剧本：待机→有人靠近→喊"邦布"→夸奖→摸头→跌落→喊停→回落待机，60秒一轮）：

```bash
python sim/replay_decision_driver.py           # 播一轮
python sim/replay_decision_driver.py --loop    # 循环播放
```

查看并调用7条睡眠唤醒剧本：

```bash
python sim/replay_decision_driver.py --list-stories
python sim/replay_decision_driver.py --story 轻声唤醒
# 重放 2026-07-14 的实际人脸注视联调轨迹（同时驱动人脸Marker坐标）
python sim/replay_decision_driver.py --story 现场人脸注视互动

# 交互模式：启动后直接按1-7选择剧本，不需要回车
python sim/replay_decision_driver.py --interactive

# GPU同时运行其他训练、可视仿真低于实时速度时，用慢速回放保证动画完整
python sim/replay_decision_driver.py --interactive --speed 0.6
```

| 剧本名 | 场景 |
| --- | --- |
| `自然苏醒` | 自然醒来 |
| `轻声唤醒` | 轻声呼叫或缓慢靠近 |
| `摸摸唤醒` | 轻柔触摸唤醒 |
| `巨响惊醒` | 巨响惊醒并确认安全 |
| `突然靠近` | 用户突然贴近 |
| `抱起晃动` | 抱起后进一步晃动 |
| `安全自护` | 安全强制唤醒和恢复 |

旧英文名（含 `wake-positive`）保留为对应中文剧本的兼容别名。每条剧本都会以
“待机 → 半梦半醒 → 睡觉”收尾；半梦半醒会直接切入睡觉的渐入动画，不播放自身渐出。
命名剧本播放一次后退出驱动，仿真保持睡觉动作；命名剧本不接受 `--loop`。

交互模式按键：`1`~`7` 分别调用上表七条剧本；播放期间可以直接按另一个数字切换；
`0` 中止并回到待机，`r` 重播上次剧本，`h` 重绘帮助，`q` 退出并保留当前动作。
若当前处于 `E1+I1` 高兴奋状态，选择新剧本时会先经过约5秒待机，再进入睡觉，
避免高兴奋状态直接切到睡觉。

### 2. 交互式按键控制（推荐用来自由试各种切换）

终端A 跑仿真（同上），终端B：

```bash
python sim/interactive_driver.py              # 直接模式：按键=动作码
python sim/interactive_driver.py --engine     # 引擎模式：按键=模拟感知输入
```

**直接模式**（单键立即生效，不用回车）：

| 键 | 作用 |
| --- | --- |
| `1`~`9` | 9 个有 BVH 动画的动作（待机/睡觉/积极回应/受惊/偷看/主动邀请/低强度接收/短促确认/温柔回应） |
| `a`/`s`/`d`/`f` | M1~M4 通道典型动作 |
| `z`/`x` | 安全保护 / 语音急停 |
| `←`/`→` | M 通道 1~4 循环 |
| `e`/`u`/`i` | 切换 E/U/I 位（在当前码上微调，可组合出全部 32 种母型） |
| `0` | 重置为待机 `M4U0I0E1` |
| `h` | 刷新帮助 |
| `q` | 退出 |

**引擎模式**：`a` 有人靠近、`s` 喊邦布、`d` 摸头、`p` 夸奖、`!` 跌落、`x` 喊停、`f` 空场、`r` 重置引擎。

### 3. 定点检查任意动作切换（手动模式，绕过决策引擎）

```bash
# 例：轮播9个有真实动画的动作码
python sim/replay_decision_driver.py --codes M4U0I0E1,M1U0I1E1,M2U0I0E0,M2U0I0E1,M2U0I1E0,M2U0I1E1,M2U1I0E1,M2U1I1E0,M4U0I0E0 --hold 8
# 例：动画动作与固定姿态动作混切 + 紧急打断
python sim/replay_decision_driver.py --codes M4U0I0E1,M3U0I1E1,M2U0I1E1,SAFETY_OVERRIDE --hold 5
```

### 4. 接入真实感知链路（实时模式）

终端A 跑仿真（同上），终端B 跑完整联调（需要摄像头/麦克风，见根目录 README）：

```bash
python bombu_live_demo.py
```

`bombu_live_demo.py` 每帧会把决策结果写进 `bombu_decision_state.json`，仿真里的头会实时跟着动。

### 动作信息面板

GUI 模式下仿真窗口里会有一个 `Action State` 浮窗（headless 自动跳过），实时显示：

- `Action`：实际正在播放的动作码和英文短名；
- `Kind`：动作类型（three-part BVH / single BVH / alias / static pose / special）；
- `Phase`：当前阶段（entry / single-play / loop / exit / idle-to-sleep / static）；
- `Target`：决策当前要求切换到的目标动作，过渡期间可能不同于 `Action`；
- `Attention`：空间注视模式、权重、当前BVH局部帧和目标 pitch/yaw；
- `Face target`：人脸 Marker 当前世界坐标；
- `EUI`：决策引擎的 M 通道和 E/U/I 数值，固定码模式显示 `Mode: fixed_code`。

浮窗文本刻意使用 ASCII，避免不同 Isaac Kit 环境中中文标题显示成 `????` 或 Label 空白。
字体大小在 `bangboo_head_sim.py` 的 `ActionInfoPanel` 里调。

### 5. 单个动作调试 / 冒烟测试

```bash
# 固定播放某个动作码（调姿态、调BVH映射用）
python sim/bangboo_head_sim.py --fixed_code M2U1I1E1

# 无头冒烟测试（验证环境+跟踪精度，不开窗口）
python sim/bangboo_head_sim.py --headless --max_steps 600 --fixed_code M2U1I1E1
```

### 环境变量

| 变量 | 默认 | 作用 |
| --- | --- | --- |
| `BOMBU_DECISION_STATE_PATH` | `bombu_decision_state.json` | 决策命令文件路径（写端读端要一致，默认都在仓库根目录跑就行） |

## 调参入口

- **PD 刚度/阻尼/力矩上限**：`bangboo_head_sim.py` 顶部配置区（脖子/耳朵分开）。
- **切换混合时长**：`action_motion_library.py` 的 `DEFAULT_BLEND_SECONDS`/`URGENT_BLEND_SECONDS`。
- **某个动作的姿态**：`action_motion_library.py` 的 `POSE_OVERRIDES`（5个语义角度，度制）。
- **BVH 方向/幅度**：`bvh_motion.py` 配置区（耳朵符号是未经视觉标定的初值，
  仿真里方向反了改 `LEFT/RIGHT_EAR_*_SIGN`；脖子那组是之前视觉验证过的，别动）。

## 已验证

- URDF→USD 转换成功（small_head_ear），7 关节名与顺序正确。
- BVH 转换：全部 19 段动画（5组×渐入/循环/渐出 + 4个连贯动画）统一以"待机渐入第0帧"为静止基准，
  当前全部 19 段零裁剪。耳朵轨迹只取连接脖子的下段 BVH 骨骼，*_end 上段不参与控制；耳朵动作零位直接使用新URDF的关节0位。
- 动作库自检：相位状态机覆盖 entry/loop/exit/static，全序列无目标跳变，
  紧急打断 0.5s 内到位、不被渐出拖延。
- 无头冒烟：PD 跟踪最大误差 0.28°（600步，固定动作码）。
- 回放驱动：完整剧本跑通，决策引擎真实产生全部通道切换。

## 已知限制

- 32 种动作母型里 19 种还是"固定姿态占位"，有新动画资产后往
  `MOTION_GROUPS` 或 `SINGLE_MOTIONS` 加条目接入，或在 `POSE_OVERRIDES` 精调姿态。
- 耳朵的 BVH 映射符号未经视觉标定（脖子部分是已验证的）。
- headless 模式跳过渲染（`sim.step(render=False)`），只用于冒烟测试；
  headless 下 `simulation_app.close()` 会挂起，脚本用 10 秒看门狗兜底强制退出。
