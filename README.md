# 邦布（Bombo）感知与决策系统

版本：`0.2.1`（见 [VERSION](VERSION)，开发中，未做正式发布）

邦布机器人头部的感知-决策系统：通过摄像头、麦克风、触觉/IMU 传感器采集环境与用户信号，
经规则引擎输出机器人的行为通道（M）与情绪化连续状态（E/U/I），驱动上层动作表现（表情、
声音、舵机动作等，动作表现层不在本仓库范围内）。

系统按"线路"划分职责，命名沿用内部开发方案：

| 线路 | 文件 | 职责 |
| --- | --- | --- |
| B（视觉） | [line_b_dev.py](line_b_dev.py) | 人体检测、主用户追踪（2026-07起按人脸检测框占画面比例判定，而不是人体检测框）、接近/离开、人脸表情、对视、手势 |
| C（听觉） | [line_c_dev.py](line_c_dev.py) | 语音起止检测(VAD)、ASR、语音情绪、关键词、巨响/节拍、语义意图分类 |
| D（触觉/姿态） | [line_d_dev.py](line_d_dev.py) | 触觉模式识别（单击/连拍/长按）、IMU 姿态与跌落/搬动检测 |
| E（决策） | [decision_engine.py](decision_engine.py) | 汇总 B/C/D 输出，规则化决策出行为通道 M 与 E/U/I 连续状态 |

`bombu_live_demo.py` 是把以上四条线路串起来的完整联调入口。

> 本项目仍在积极开发中，多处阈值/规则是占位或初步校准值，尚未用真实数据充分验证，
> 详见每个文件顶部的"已知限制/待优化项"说明，以及本文档 [已知限制](#已知限制) 一节。

---

## 目录结构

```
bombo-vision/
├── bombu_live_demo.py          # 完整链路联调入口（B+C+D+E）
├── line_b_dev.py                # 线路B：视觉感知（单独可运行）
├── line_c_dev.py                # 线路C：听觉感知（单独可运行）
├── line_d_dev.py                # 线路D：触觉/姿态感知（单独可运行，需要硬件）
├── decision_engine.py           # 线路E：规则决策引擎（被其他文件import，不单独运行）
├── decision_engine_legacy.py    # 线路E旧版实现备份（2026-07 EUIEngine重构前，仅供参考，不再被其他文件import）
├── audio_process_worker.py      # C线子进程worker（由bombu_live_demo.py自动拉起）
├── imu_touch_process_worker.py  # D线子进程worker（由bombu_live_demo.py自动拉起）
├── predownload_models.py        # 一次性预下载C线用到的大模型
├── download_ESP32.py            # 辅助脚本：批量下载ESP32 Arduino工具链（固件烧录用，与主程序无关）
├── test_decision_engine.py      # 决策引擎回归测试（trace式，人工看输出）
├── test_c5_integration.py       # C.5语义意图+决策引擎联调测试（assert式）
├── test_eui_habituation.py      # EUIEngine"刺激-习惯化-饱和"机制验证（trace式，人工看输出）
├── test_primary_user_tracker.py # B.2主用户选择/延续/挑战逻辑回归测试（assert式，不需要摄像头/mediapipe）
├── test_speech_attention_gate.py # "用户没面对机器人时speech不算数"规则的时序逻辑回归（assert式）
├── VERSION                       # 当前版本号
├── yolov8n.pt / face_landmarker.task
│                                 # 视觉模型文件，首次运行自动下载并缓存（已.gitignore）
└── Bangboo_Head-main/            # 硬件相关子工程（固件、舵机驱动、结构资产等，独立README）
    ├── tactile_sensors/          # ESP32-S3触觉+IMU固件（PressureSensors.ino），D线对接的硬件
    ├── servo/                    # 舵机串口驱动与CLI（决策引擎的M动作码目前不直接驱动舵机，需自行接入）
    ├── camera_microphone_input/  # 摄像头/麦克风硬件资料
    ├── audio_display_output/     # ESP32屏幕/音频输出、树莓派点阵屏
    └── assets/                   # 动作/表情/URDF等资产
```

---

## 环境要求

- Python **3.11**（本仓库开发环境用 `venv` + Python 3.11.15，建议保持一致，避免部分库的
  二进制轮子兼容性问题）
- macOS 或 Linux（`line_b_dev.py`/`line_c_dev.py` 在 macOS 上开发验证；D线串口路径写法
  以 `/dev/cu.*` 为例，Linux 上通常是 `/dev/ttyUSB*`，代码里两者都会扫描）
- 摄像头（USB，OpenCV可读取的设备）
- 麦克风（`sounddevice` 可用的输入设备）
- 可选：ESP32-S3 + MPU6050 + 3路压敏电阻硬件（D线，触觉/跌落检测），固件见
  [Bangboo_Head-main/tactile_sensors/PressureSensors/](Bangboo_Head-main/tactile_sensors/PressureSensors/)。
  没有这块硬件也可以正常跑 B+C 线联调，D线会走占位状态不影响其余部分。

本仓库没有维护统一的 `requirements.txt`，依赖按线路拆分安装（见下）。

---

## 安装

```bash
python3.11 -m venv venv
source venv/bin/activate   # Windows: venv\Scripts\activate

# 线路B（视觉）
pip install ultralytics opencv-python mediapipe deepface tf-keras numpy

# 线路C（听觉）
pip install sounddevice numpy silero-vad torch funasr librosa
pip install sentence-transformers modelscope
# 如果 pip install sounddevice 报错缺 portaudio，先 brew install portaudio（macOS）再重试

# 线路D（触觉/姿态，需要硬件）
pip install pyserial
```

### 预下载模型（强烈建议，尤其是要跑 `bombu_live_demo.py` 完整联调时）

```bash
python predownload_models.py
```

**为什么需要这一步：** `line_c_dev.py` 首次运行会用 ModelScope 下载 SenseVoice（ASR，几百MB）
和 bge-small-zh-v1.5（语义embedding，约100MB）。ModelScope 下载多文件模型时内部用多进程并行
下载；如果这个下载动作是在 MediaPipe/YOLO 已经初始化过 GL 上下文和线程系统之后才第一次触发
（即在 `bombu_live_demo.py` 里 B 线已启动的情况下才第一次跑 C 线），在 macOS 上会导致已知的
fork-after-thread 崩溃（`mutex lock failed`，直接 abort 整个进程）。提前在一个干净进程里跑完
`predownload_models.py` 把模型缓存到本地，之后无论是单独跑 `line_c_dev.py` 还是跑
`bombu_live_demo.py`，都只会走本地加载，不会再触发这个问题。只需要在新机器/清过缓存后跑一次。

另外，`line_b_dev.py` 首次运行会自动从 `storage.googleapis.com` 下载
`face_landmarker.task`、`gesture_recognizer.task`（需要能访问外网），`ultralytics` 会自动下载
`yolov8n.pt`，DeepFace 首次运行也会自动下载其表情识别模型权重。均只需联网下载一次，之后走本地
缓存（这几个模型文件已在 `.gitignore` 中排除，不会被提交）。

---

## 使用方式

### 1. 单独调试某条线路

每条线路都可以独立运行，方便分别调试，不需要摄像头+麦克风+硬件同时就绪：

```bash
# 视觉线（需要摄像头）
python line_b_dev.py
# 按 q 退出（先点一下摄像头画面窗口再按）
# 弹出两个窗口：主画面（人体框+人脸检测框+状态栏，人脸框：主用户黄色/其他候选人青色）
#             + 主用户裁剪区域（人脸关键点+头部朝向可视化）
# 控制台每秒打印一次 [VisionState] 完整结构

# 听觉线（需要麦克风+联网下载模型）
python line_c_dev.py
# Ctrl+C 退出，退出时打印最终AudioState

# 听觉线离线自测（不需要麦克风/真实模型，只验证C.5分类器代码逻辑）
python line_c_dev.py --selftest

# 触觉/姿态线（需要ESP32-S3硬件，自动检测串口）
python line_d_dev.py
# 或手动指定串口：
python line_d_dev.py --port /dev/cu.usbmodem1101

# 触觉/姿态线离线自测（不需要硬件，只验证状态机时序逻辑）
python line_d_dev.py --selftest
```

### 2. 完整链路联调（推荐的主要运行方式）

```bash
python bombu_live_demo.py
```

如果D线串口自动检测选错了设备，用环境变量手动指定：

```bash
BOMBU_D_LINE_PORT=/dev/cu.usbmodem1101 python bombu_live_demo.py
```

按 `q` 退出（先点一下摄像头画面窗口再按），会自动把两个子进程一并关闭。

#### 运行时会发生什么

- **主进程**：摄像头视频循环 + `line_b_dev`（视觉） + `decision_engine`（决策）。
- **子进程1**（`audio_process_worker.py`）：完整跑 `line_c_dev` 听觉流程，结果写入本地JSON
  文件 `bombu_audio_state.json`（可用环境变量 `BOMBU_AUDIO_STATE_PATH` 改路径）。
- **子进程2**（`imu_touch_process_worker.py`）：完整跑 `line_d_dev` 触觉/姿态流程，结果写入
  `bombu_dline_state.json`（可用环境变量 `BOMBU_DLINE_STATE_PATH` 改路径）。
- 主进程每帧读取这两个JSON文件，把 视觉状态 + 听觉状态 + 触觉/姿态状态 一并喂给决策引擎，
  每秒在控制台打印一次汇总状态与决策结果（M通道、action_code、E/U/I数值）。
- 启动初期会看到三个进程的初始化打印交替出现（属正常现象，摄像头窗口在B线自己初始化完
  即弹出，不需要等C线/D线都就绪）；D线串口连不上时子进程不会崩溃，只是触觉/姿态状态一直
  保持占位默认值，不影响B+C线正常联调。

#### 为什么C线、D线要用独立子进程而不是同进程线程

`mediapipe`（B线用）和 `torch`/`funasr`（C线用）各自静态链接了自己的一套C++基础库实现，
同一进程内共存会导致底层mutex状态冲突，报 `mutex lock failed: Invalid argument` 直接abort
整个进程——这是原生库ABI层面的冲突，唯一可靠解法是让它们分别跑在独立操作系统进程里
（已实测验证：单独跑 `line_c_dev.py` 正常，只有B+C同进程时才崩）。D线用到的 `pyserial`
风险本身小得多，但为了架构一致、也为了避免串口I/O阻塞主线程视频循环，同样做成独立进程。

### 3. 决策引擎输出说明

`decision_engine.py` 不单独运行，由其他文件以模块方式导入：

```python
from decision_engine import RuleBasedDecisionEngine

engine = RuleBasedDecisionEngine()
result = engine.update(
    vision_state, audio_state,
    touch_state=..., safety_state=..., physical_state=...,
    events={...}, now=timestamp,
)
# result 包含: M（行为通道）、m_reason（触发这次M判定的具体原因，如"keyword=邦布"、
#             "primary_user_detected"，供调试/可视化展示用，见MResolver.resolve()）、
#             E/U/I（连续值+离散位）、
#             action_code（如 "M2U0I1E1"）、action_name（中文动作名）、duration_so_far、
#             eui_reasons（当前正在影响EUI的原因，按影响力从大到小排序的字符串列表，
#             供调试/可视化展示用，见decision_engine.py EUIEngine._build_reasons()；
#             bombu_live_demo.py左上角的调试面板已经在用这两个字段）
```

行为通道优先级：`SAFETY_OVERRIDE`（跌落等物理安全事件） > `COMMAND_STOP`（语音喊停）
> `M3`（接触反馈：D.2手指触摸 或 D.3判定为被抱起/搬动/晃动） > `M2`（直接互动：主用户+
关键词/指令/手势/对视+说话） > `M1`（环境探索：有人接近/检测到节拍） > `M4`（空闲/待机）。

### 4. 运行测试

```bash
python test_decision_engine.py    # 决策引擎状态转移/EUI迟滞回归（trace式，人工核对打印内容）
python test_c5_integration.py     # C.5语义意图+COMMAND_STOP+M3联调（assert式，失败会抛异常）
python test_eui_habituation.py    # EUIEngine"刺激-习惯化-饱和"机制验证（trace式，人工核对打印内容）
python test_primary_user_tracker.py  # B.2主用户选择/延续/挑战逻辑回归（assert式，会给mediapipe/ultralytics/deepface打桩，不需要真的装这些重依赖）
python test_speech_attention_gate.py # "用户没面对机器人时speech不算数"规则回归，含ASR延迟场景（assert式）
```

五者都是手写脚本（不依赖 pytest/unittest），直接用 `python <file>.py` 运行即可。

### 5. 硬件相关辅助脚本

```bash
python download_ESP32.py   # 生成ESP32 Arduino工具链的批量下载命令（用于给D线固件烧录环境做离线准备）
```

D线对应固件源码与接线说明见
[Bangboo_Head-main/tactile_sensors/PressureSensors/](Bangboo_Head-main/tactile_sensors/PressureSensors/)。
舵机驱动/CLI 见 [Bangboo_Head-main/servo/](Bangboo_Head-main/servo/)（决策引擎目前只输出抽象的
M行为通道/动作编码，不直接驱动舵机，动作表现层需要自行对接）。

---

## 环境变量一览

| 变量 | 默认值 | 作用 |
| --- | --- | --- |
| `BOMBU_D_LINE_PORT` | 自动检测 | 手动指定D线ESP32串口路径，自动检测选错设备时使用 |
| `BOMBU_AUDIO_STATE_PATH` | `bombu_audio_state.json` | C线子进程与主进程交换状态的JSON文件路径 |
| `BOMBU_DLINE_STATE_PATH` | `bombu_dline_state.json` | D线子进程与主进程交换状态的JSON文件路径 |

---

## 已知限制

- **C.3 关键词检测**（"邦布"/"伊艾斯"唤醒词）存在误触发，个别扩展变体词（如"帮助"）在
  日常对话中被误识别，尚待用真实误识别样本扩充/收紧匹配规则。
- **`speech_directed_to_robot`**（判断说话是否针对机器人）本身仍是线路C的占位实现，
  恒返回`unknown`；但决策引擎从2026-07起新增了`SpeechAttentionGate`，用"这段话期间
  是否对视过机器人"(跨线路B+C融合判断)部分补上了这个语义——keyword/command强信号、
  语义意图对EUI的贡献、语音情绪对EUI的贡献，现在都需要说话期间对视过才算数，
  COMMAND_STOP(安全喊停)例外。手势(hand_gesture=="open_palm")仍不受此约束，
  见`decision_engine.py`的`SpeechAttentionGate`类文档。
- **近场语音过滤**是单声道纯音量近似方案，非真正空间定位，远处大声说话可能被误判为近场。
- **C.4 巨响/节拍检测**、**C.5 语义意图分类**的阈值/锚点例句均为占位或初步校准值，未在
  真实使用环境下充分调优。
- **D.3 IMU姿态/跌落检测**（`fall_detected`/`body_posture`/`shake_detected`/`being_moved`）
  所有阈值均为占位值，未用真实摔落/搬动数据校准，"直立姿态基准"假设也未在真实硬件上确认。
- **B.8 挥手/伸手动态检测**（基于Pose手腕关键点时间序列）已整体移除——摄像头晃动/双手
  交叉抱胸/自然下垂等场景的误判一直压不下去，试过肩宽归一化、几何静止区门控、引入
  CTR-GCN骨架动作识别模型等多版方案都没能根治。现在改用B.9静态手型识别的
  `hand_gesture=="open_palm"`（张开手掌）承担"挥手/伸手互动信号"的角色，不再区分
  具体是挥手还是伸手，decision_engine里这两者本来就走同一条强信号路径，语义上没有损失。
- **决策引擎 `_intent_delta()` / `_physical_state_delta()`** 里的EUI贡献数值均为占位版本，
  未经实测校准；E/U/I的迟滞阈值也是按经验反推的起点值。

以上均不阻塞整体pipeline联调，后续按需单独校准。各文件顶部docstring有更详细的逐项说明。

---

## 版本记录

当前版本见 [VERSION](VERSION) 文件。项目处于早期活跃开发阶段，尚未建立CHANGELOG，版本变更
请结合 `git log` 查看具体提交。
