# 邦布（Bombo）感知与决策系统

版本：`0.3.0`（见 [VERSION](VERSION)，开发中，未做正式发布）

版本变化：

- `0.3.0`：加入用户陪伴及好感度机制
- `0.2.2`：优化表情检测&控制检测频率降低算力消耗
- `0.2.1`：优化校准EUI变化机制
- `0.2.0`：优化相机晃动状态下系统稳定性

邦布机器人头部的感知-决策系统：通过摄像头、麦克风、触觉/IMU 传感器采集环境与用户信号，
经规则引擎输出机器人的行为通道（M）与情绪化连续状态（E/U/I），驱动上层动作表现（表情、
声音、舵机动作等，动作表现层不在本仓库范围内）。

系统按"线路"划分职责，命名沿用内部开发方案：

| 线路 | 文件 | 职责 |
| --- | --- | --- |
| B（视觉） | [line_b_dev.py](line_b_dev.py) | 人体检测、主用户追踪（2026-07起按人脸检测框占画面比例判定，而不是人体检测框）、接近/离开、人脸表情、对视、手势、可选的用户身份识别（[user_library.py](user_library.py)，见下） |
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
├── bombu_live_demo.py          # 完整链路联调入口（B+C+D+E），macOS 日记采集入口
├── bomb_diary.py               # 跨平台日记核心：采集、聚合、Prompt、API调用与原子保存
├── generate_diary.py           # 日记命令行入口（手动生成/dry-run/覆盖）
├── user_profile.py             # 长期画像账本、提取验证和日记相关记忆检索
├── profile_updater.py          # 画像独立逐日游标、失败重试和幂等消费
├── manage_user_profiles.py     # 画像查看、候选查看和事实停用工具
├── test_bomb_diary.py          # 日记存储、增量、重复保护和生成回归测试
├── test_user_profile.py        # 画像存储、提取验证和敏感边界测试
├── test_profile_updater.py     # 画像独立游标、即时触发和重试测试
├── line_b_dev.py                # 线路B：视觉感知（单独可运行）
├── line_c_dev.py                # 线路C：听觉感知（单独可运行）
├── line_d_dev.py                # 线路D：触觉/姿态感知（单独可运行，需要硬件）
├── decision_engine.py           # 线路E：规则决策引擎（被其他文件import，不单独运行）
├── decision_engine_legacy.py    # 线路E旧版实现备份（2026-07 EUIEngine重构前，仅供参考，不再被其他文件import）
├── user_library.py              # B.11（可选）：20人用户身份库，人脸识别+自动注册+LRU淘汰，见下方说明
├── manage_user_library.py       # 命令行小工具：列出/删除已注册用户（--list / --remove known01），见下方说明
├── audio_process_worker.py      # C线子进程worker（由bombu_live_demo.py自动拉起）
├── imu_touch_process_worker.py  # D线子进程worker（由bombu_live_demo.py自动拉起）
├── predownload_models.py        # 一次性预下载C线用到的大模型
├── download_ESP32.py            # 辅助脚本：批量下载ESP32 Arduino工具链（固件烧录用，与主程序无关）
├── test_decision_engine.py      # 决策引擎回归测试（trace式，人工看输出）
├── test_c5_integration.py       # C.5语义意图+决策引擎联调测试（assert式）
├── test_eui_habituation.py      # EUIEngine"刺激-习惯化-饱和"机制验证（trace式，人工看输出）
├── test_primary_user_tracker.py # B.2主用户选择/延续/挑战逻辑+候选侦察降频结转回归测试（assert式，不需要摄像头/mediapipe）
├── test_hand_gesture_recognizer.py # B.9手势识别降频/阈值/平滑/reset()回归测试（assert式，给GestureRecognizer打桩）
├── test_crop_isolation_regression.py # cropped_display/cropped_bgr隔离回归测试（防止debug画点污染模型输入，源码静态检查+numpy语义验证）
├── test_speech_attention_gate.py # "用户没面对机器人时speech不算数"规则的时序逻辑回归（assert式）
├── test_user_library.py         # B.11用户库匹配/LRU淘汰/注册门槛+B.12友好度/熟悉度回归测试（assert式，不需要摄像头/deepface）
├── test_fired_stimuli.py        # decision_engine.py fired_stimuli事件钩子回归测试（B.12友好度打分复用，assert式）
├── test_emotion_recognizer.py   # B.6表情识别标签映射/阈值/平滑回归测试（assert式，给HSEmotion打桩，不需要真的跑ONNX推理）
├── test_occlusion_detector.py   # B.8遮挡检测"人脸够格覆盖判定"回归测试（assert式，合成图像，不需要摄像头）
├── test_face_identifier.py      # B.11身份识别reset()粘滞行为+自对齐/skip路径+会话内身份锁定回归测试（assert式，给DeepFace打桩控制返回值）
├── diary/                       # 云机设备适配、画像worker与本地运行时目录
│   ├── cloud_live_bridge.py     # 云机网页桥接入口（摄像头、麦克风、字幕、日记）
│   ├── browser_audio_worker.py  # 云机浏览器音频处理 worker
│   ├── browser_dline_worker.py  # 云机浏览器 Web Serial D线 worker
│   ├── profile_process_worker.py # 本机/云机共用的独立低优先级画像消费者
│   └── llm_config.json          # 可提交的非密钥模型配置（只引用api_key.txt）
├── docs/                        # 工作总结、设计记录和版本化技术文档
│   ├── DIARY_PROFILE_TECHNICAL_VERSION_2026-07-28.md
│   └── FULL_WORK_SUMMARY_2026-07-28.md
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
pip install ultralytics opencv-python mediapipe deepface tf-keras hsemotion-onnx numpy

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
`yolov8n.pt`，DeepFace 首次运行会自动下载其人脸识别模型权重（B.11用户库用）。均只需联网
下载一次，之后走本地缓存（这几个模型文件已在 `.gitignore` 中排除，不会被提交）。

B.6表情识别用的HSEmotion（`enet_b2_7`模型）首次运行会自动下载ONNX权重到
`~/.hsemotion/`（用户主目录下，不在项目目录里，不需要额外`.gitignore`），同样只需
联网下载一次。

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
按 `D` 可在后台生成今天的日记，慢速 API 不会阻塞摄像头循环。

### 手动生成邦布日记

日记功能以天为单位汇总邦布与用户的交互，由开源 Qwen 32B 或更大模型写成伊埃斯口吻的
Markdown。它是非实时功能：采集阶段不调用大模型，需要时按 `D`、命令行或云机网页按钮手动生成。

```bash
pip install requests
export BOMBU_LLM_BASE_URL="https://api.siliconflow.cn/v1"
export BOMBU_LLM_API_KEY="你的密钥"
export BOMBU_LLM_MODEL="Qwen/Qwen3-32B"
export BOMBU_DIARY_TIMEZONE="Asia/Shanghai"

python generate_diary.py --date 2026-07-24 --dry-run  # 只查看聚合数据和Prompt
python generate_diary.py --date 2026-07-24            # 生成；同日已有日记时追加一段
python generate_diary.py --date 2026-07-24 --overwrite # 明确重写整篇
```

模型须为开源 Qwen 32B 或更大版本。仓库内的`diary/llm_config.json`提供云机直接启动时的
默认服务地址、VL模型名和`api_key.txt`相对路径；`diary/api_key.txt`已被Git忽略，密钥正文不会
进入配置文件或版本库。环境变量具有最高优先级，可逐项覆盖本地配置。当前默认使用支持图片的
`Qwen/Qwen3-VL-32B-Instruct`，因此日记文本生成与B.14会面外观比较可以复用同一服务；如改用
纯文本Qwen模型，应另外设置`BOMBU_APPEARANCE_VLM_*`供外观比较使用。

日记数据分三层：

- `diary/events/YYYY-MM-DD.jsonl`：边沿刺激事件及触发时的 E/U/I。
- `diary/interactions/YYYY-MM-DD.jsonl`：完整结构化交互快照，包括视觉、ASR/intent/语音情绪、
  触觉、安全状态、空间姿态、M/action、E/U/I、scene cue、reasons 和 `fired_stimuli`。不保存图片、
  音频二进制、人脸 embedding；单日原始日志保留完整，生成时仅变化优先抽取最多 24 个关键时刻。
- `diary/entries/YYYY-MM-DD.md`：最终日记。同一天可多次生成，默认按时间追加；`--overwrite` 才重写。

人物身份不由大模型看图猜测。照片只在现有 `user_library.py` 人脸识别流程中使用；生成器根据稳定的
`user_id` 从 `user_library/index.json` 读取 `display_label`、好感度、熟悉度和人工确认过的
`appearance_description`。Prompt 要求第一次提到已识别用户时用标签或醒目外观特征消歧。
长期连续性由两层信息组成：目标日期之前最近三篇日记只用于理解关系延续；独立画像消费者从用户明确
ASR自述中维护可溯源事实账本。日记只检索与本轮话题相关的少量有效画像，不读取整份档案，也不能用旧
日记或画像反向证明今天发生了某件事。

质量处理采用“事实安全优先”：首稿触发事实、风格或重复规则时自动要求模型优化一次；一般风格瑕疵允许
二稿降级使用，但二稿若仍大段重复当天已有内容则硬拒绝保存。网络错误、鉴权失败、空响应和非法响应结构
会明确报错。文件使用临时文件、`fsync` 和 `os.replace` 原子写入。

#### 本机与云机兼容性

共享核心位于仓库根目录。`bombu_live_demo.py` 是 macOS/Linux 本机入口，会直接打开
`cv2.VideoCapture(0)`，并自动拉起本机麦克风 `audio_process_worker.py`、本机串口
`imu_touch_process_worker.py` 和独立画像 `diary/profile_process_worker.py`。按 `D` 时调用同一个
`generate_diary.py`。因此日记、画像、用户库、增量游标和数据格式不依赖浏览器或云端。

`diary/cloud_live_bridge.py` 只在启动时把三个设备入口替换为浏览器适配：WebSocket 视频、WebAudio UDP
和 Web Serial；它仍复用同一个 `bombu_live_demo.py` 主循环以及同一套日记/画像核心。浏览器专用 VAD
参数只在 `browser_audio_worker.py` 中覆盖，不会改变本机 `sounddevice` 的默认参数。

当前兼容性边界：代码语法、模块导入、进程启动/退出路径和自动化测试均已检查，但 2026-07-28 的集中联调
发生在 Linux 云机。本轮修改尚未在真实 macOS 摄像头、PortAudio 麦克风和 ESP 串口上重新做端到端验收。
因此结论是“架构与代码继续支持本机”，而不是“今天已经完成本机硬件实测”。首次拉回本机后建议先运行
`predownload_models.py`，再执行 `python bombu_live_demo.py` 做一次硬件回归。

#### 云机运行与查看

云机版本需要额外安装 `aiohttp`，然后在配置上述环境变量的同一终端运行：

```bash
pip install aiohttp
python diary/cloud_live_bridge.py
```

打开映射出的 `6008` 端口，点击“开始摄像头/麦克风”积累交互；D线可通过浏览器 Web Serial 接入。
网页可点击“生成今日日记”，并在页面中直接查看最新日记。云机代码仍复用仓库根目录的
`bomb_diary.py`/`generate_diary.py`，只有浏览器设备桥接是云机专用；macOS/Linux 本机继续由
`bombu_live_demo.py` 采集并按 `D` 生成。完整算法、问题记录和版本演进见
[`docs/DIARY_PROFILE_TECHNICAL_VERSION_2026-07-28.md`](docs/DIARY_PROFILE_TECHNICAL_VERSION_2026-07-28.md)，
本轮工作记录见 [`docs/FULL_WORK_SUMMARY_2026-07-28.md`](docs/FULL_WORK_SUMMARY_2026-07-28.md)。

#### 运行时会发生什么

- **主进程**：摄像头视频循环 + `line_b_dev`（视觉） + `decision_engine`（决策）。
- **子进程1**（`audio_process_worker.py`）：完整跑 `line_c_dev` 听觉流程，结果写入本地JSON
  文件 `bombu_audio_state.json`（可用环境变量 `BOMBU_AUDIO_STATE_PATH` 改路径）。
- **子进程2**（`imu_touch_process_worker.py`）：完整跑 `line_d_dev` 触觉/姿态流程，结果写入
  `bombu_dline_state.json`（可用环境变量 `BOMBU_DLINE_STATE_PATH` 改路径）。
- **子进程3**（`diary/profile_process_worker.py`）：尾读新增交互并异步提取长期画像；模型延迟或失败
  不进入视频、ASR、网页或日记同步调用栈。
- 主进程每帧读取前两个设备状态JSON文件，把 视觉状态 + 听觉状态 + 触觉/姿态状态 一并喂给决策引擎，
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

### 3.5 用户库（B.11，可选）

`user_library.py` 维护一个最多20人的用户身份库，让机器人识别"这次交互的是不是库里的
老熟人"。只在 `bombu_live_demo.py`（完整链路联调，需要 `decision_engine` 提供的M通道）
里生效，单独跑 `line_b_dev.py` 时不会触发注册/淘汰逻辑。

- **总开关**：`user_library.FACE_ID_ENABLED`（默认`True`），设为`False`即可完全禁用，
  不跑任何DeepFace推理、不产生任何磁盘IO，B线其余逻辑不受影响。
- **自动注册门槛**：某个人成为主用户（`primary_user`）后连续满
  `ENROLLMENT_MIN_PRIMARY_SECONDS`（10秒），且这期间`decision_engine`至少进入过一次
  `M2`（直接互动）状态，才会被自动拍照+注册进库——单纯被摄像头扫到/路过、或刚成为
  主用户但机器人还没判定为在互动，都不会触发注册。已经在库里的用户不受这个门槛限制，
  只要人脸匹配上就立刻算"识别到"。
- **LRU淘汰**：库满20人后再注册新用户，会淘汰`last_interaction_at`最久远的一个；这个
  时间戳只在`decision_engine`判定为`M2`时才更新，不是随便检测到人脸就更新，避免路人
  多待几秒就把真正的成员挤出库外。
- **存储**：`user_library/index.json`（embedding+时间戳等元数据）+
  `user_library/photos/`（每个用户的注册照片），规模小，未引入数据库。
- **日记人物描述**：每个用户记录可保存 `appearance_description`。该字段是经确认的文字档案，
  日记用它稳定描述人物；生成阶段不会重新读取照片或让大模型猜外观。
- **展示标签**：每个用户按注册顺序分配一个1~20的槽位号，画面上显示为
  `known01`~`known20`（叠加在主用户检测框左上角"primary_user"文字后面），不直接显示
  内部`user_id`。淘汰/删除用户腾出的槽位号会被下一个新用户复用，不会一直往后递增。
- **会话内身份抗抖动与换人复核(2026-07新增，后续按实测修正)**：第一次成功匹配到
  某个`user_id`后先锁定显示，单帧不同结果不会立即覆盖，避免同一个人因逐帧embedding
  噪声在known01/known02之间来回跳变。锁定不再意味着永久停止裁决：每个身份推理周期
  仍会执行`match()`；连续`RECOGNITION_SWITCH_CONFIRMATIONS`（默认3）次稳定匹配到
  同一个不同用户后切换标签，连续3次未命中库内任何用户则清掉旧标签。这样即使移动
  摄像头后新同事的人体框与旧框重叠、`tracker.identity_version`没有变化，也能在默认
  1Hz推理下约2秒完成纠正。确认期间的新脸embedding不会追加进旧用户，避免污染人脸库；
  任一次重新匹配到当前身份都会清空换人候选，保留对偶发误判的抗抖动能力。
- **人工删除出口**：`UserLibrary.remove_user(user_id)`，不依赖LRU随时可调用；实际
  使用请用下面的`manage_user_library.py`命令行工具，不需要自己写代码调用。

**管理已注册用户**：`manage_user_library.py`是一个独立的命令行小工具，不需要启动
完整pipeline/摄像头，直接读写`user_library/index.json`：

```bash
python manage_user_library.py                    # 列出所有已注册用户(默认动作)
python manage_user_library.py --remove known01   # 删除known01(接受known01这类标签，也接受原始user_id)
python manage_user_library.py --remove known01 --yes  # 跳过二次确认提示
```

删除会连同用户的照片文件一起删掉，且不可逆，默认会要求输入`yes`二次确认。这个工具
显式以`enabled=True`打开库，不受主程序里`FACE_ID_ENABLED`运行时开关状态影响。

**可靠性如实说明**：人脸识别用DeepFace的SFace模型算embedding，20人闭集比对，在普通
USB摄像头/家用光照条件下能做到"猜出大概是谁"这类个性化互动体验，但达不到门禁/支付
级别的准确率——双胞胎/近亲长相相似、戴口罩/墨镜、逆光、大侧脸角度都可能识别错，
`RECOGNITION_MATCH_THRESHOLD`也还是DeepFace官方默认值，未用真实数据重新校准。不要把
这套机制当成安全认证用；自动拍照涉及生物识别敏感信息，请只在明确告知/获得同意的场景
下启用。

### 3.6 会面外观记忆与变化关注（B.14，可选）

在原有B.11人脸身份识别之外，为已确认用户保存每次独立会面的最佳头部细节图和人体图，
用于发现“同一个人和上次见面相比有什么变化”。身份仍然只由SFace人脸embedding决定；
衣服、身材或全身图绝不用于注册、匹配或决定`user_id`。

- **总开关**：`appearance_memory.APPEARANCE_MEMORY_ENABLED`（默认`True`）。B.11关闭时
  本功能也随`UserLibrary.enabled=False`短路，不创建图片或目录。
- **会面快照**：稳定识别到用户后，每秒最多采样一次，分别为未画关键点的头部细节裁剪
  和主用户人体框评分，只保留本次会面中质量最高的候选。身份处于换人确认候选期时暂停
  采集，避免新同事的外观写进旧用户。
- **会面边界**：稳定切换到另一位用户、持续看不到已确认身份15秒、正常退出程序时结束
  当前会面；程序强制终止时，逐次原子保存的`active`快照仍可用于之后的日记比较。
- **存储**：`user_library/appearances/<user_id>/encounters/`，每次会面含
  `face_detail.jpg`、`body.jpg`和`snapshot.json`。每位用户默认只保留最近5次会面；人工
  删除或LRU淘汰用户时会连同这些原图和比较缓存一起删除。
- **视觉比较时机**：实时视频线程不调用网络模型。生成日记时，比较目标日期最新会面与
  紧邻的上一次会面，结果缓存为`comparison.json`。可用`BOMBU_APPEARANCE_VLM_BASE_URL`、
  `BOMBU_APPEARANCE_VLM_API_KEY`、`BOMBU_APPEARANCE_VLM_MODEL`单独配置支持图片的
  OpenAI兼容视觉模型；未设置时复用`BOMBU_LLM_*`，因此复用的日记模型必须支持图片。
- **日记边界**：普通日记Prompt只接收经过白名单和置信度过滤的结构化变化，不接收原图。
  允许发卡、发型、眼镜、耳饰、服装、鞋帽、包和明显配饰；禁止年龄、体重、肤色、性别、
  健康、残疾、怀孕、种族、宗教、情绪或精神状态等敏感推断。看不清、遮挡或可能只是
  光照/角度差异时不写。模型没有明确变化记录时，日记不得自行声称用户“换了”什么。

这项功能的目标不是机械记录穿着，而是让伊埃斯自然表现出对熟悉用户变化的关注，例如在
可靠比较确认后写“known01今天多戴了一枚黄色发卡”。它不要求每篇日记强行提及变化。

### 3.7 长期用户画像（B.15，可选）

`user_profile.py`在B.11确认“当前是谁”之后，从本轮新增ASR中积累用户明确自述的长期事实，
例如喜好、工作、计划、重要经历和关系变化。画像不是一次生成的角色小传，而是随长期互动逐条
增加、纠正和停用的证据账本。

- **证据边界**：正式事实必须附有用户ASR原话、来源时间、`user_id`和置信度；不从外观、声音、
  情绪、日记正文或模型常识反推用户属性。单次行为推测出的习惯只进入`candidates.jsonl`，不会
  提供给日记。
- **敏感边界**：健康、政治、宗教、性取向、民族、生物特征、残疾、怀孕、账号密码等类别禁止
  自动长期收集。恋爱关系可以记录，但强制标记为敏感，只有本轮对话再次谈到人物名或关系话题时
  才允许进入日记上下文，避免无关场景突然翻出用户的恋爱史。
- **独立更新**：后台消费者约每0.5秒尾读一次新增交互；发现与上一条不同的新ASR后立即扫描，
  有长期画像事实就写入，没有就跳过并推进独立逐日游标。它不依赖摄像头关闭或“生成日记”按钮；
  失败时游标不推进并自动重试。
- **安全清理**：日记和画像都消费完成之前不会删除对应原始日志；跨批次残留的同一句ASR会被过滤，
  相同证据的失败重试也保持幂等。画像消费者运行在独立操作系统进程中，网页不读取其状态；
  画像网络请求、解析失败或重试不会阻塞YOLO、ASR、网页请求或日记任务。
- **存储**：`user_library/profiles/<user_id>/facts.jsonl`是追加式审计账本，
  `current_profile.json`是可重建的当前视图，`candidates.jsonl`保存待观察线索。人工删除或LRU
  淘汰用户时，画像目录会和注册照、会面外观一起删除。
- **日记使用**：日记只接收与本轮ASR相关的少量生效事实，不接收整份用户画像，也不得把画像中
  没有提供的内容写入当篇日记。长期事实用于理解今天发生的事，不用于机械罗列用户档案。

可用独立管理工具检查证据、查看候选线索或停用误记事实：

```bash
python manage_user_profiles.py --show known01
python manage_user_profiles.py --candidates known01
python manage_user_profiles.py --delete-fact known01 fact_abcd1234
```

删除单条事实会追加可审计的删除事件，不会静默改写历史账本。主用户删除工具的确认提示也会明确
说明长期画像将被一并删除。

### 3.8 友好度打分/熟悉度系数（B.12，可选）

给每个已注册用户（B.11用户库里的成员）维护一个长期的"友好度印象"（1.0~5.0，3.0为
中立）和一个独立展示的"熟悉度系数"（1.0~1.5），代码都在`user_library.py`里，
数据也存在同一份`user_library/index.json`里（每个用户记录新增`friendliness_score`
/`friendliness_categories`/`cumulative_interaction_seconds`三个字段）。

- **总开关**：`user_library.FRIENDLINESS_ENABLED`（默认`True`），跟`FACE_ID_ENABLED`
  同样的风格，设`False`即可完全禁用，不影响B.11本身的识别/注册功能。
- **事件来源**：不重新做一遍事件检测，直接复用`decision_engine.py`事件层已经边沿
  触发过的信号——`RuleBasedDecisionEngine.update()`返回值里新增的`fired_stimuli`
  字段，如实记录这一帧`EUIEngine`内部触发过的所有刺激key（`gesture:thumbs_up`/
  `intent:praise`/`touch`/`physical_edge:being_carried`/`shaking_intense`/
  `emotion:face:angry`等），`bombu_live_demo.py`只是在"已识别用户+decision["M"]==
  "M2"（真实互动）"这个既有门槛下，把这份清单喂给`UserLibrary.apply_friendliness_
  event()`。
- **【重要修复】事件应用门槛曾经几乎从不生效**：最初的实现用`decision["M"] ==
  "M2"`作为"这一帧要不要把`fired_stimuli`里的事件计入友好度"的门槛，用户实测
  反馈"做了open_palm/greeting，明明检测到了，好感度却不变"，排查后发现是两个
  独立bug叠加：① `fired_stimuli`是边沿触发（只在信号刚出现的那一帧出现，见
  `test_fired_stimuli.py`测试2），但`MResolver.resolve()`要求M2信号连续满足
  `M2_CONFIRM_SECONDS`(0.5秒)才真正确认成`"M2"`——等M真的变成`"M2"`时，边沿事件
  往往已经在更早的那一帧触发过并从`fired_stimuli`里消失了，两者时间对不上；
  ② `touch`/`physical_edge:being_carried`/`physical_edge:shaking`/
  `shaking_intense`这几个事件对应的是M3(接触反馈)，而`MResolver`优先级是
  "M3 > M2"——这几个事件触发的当下M被判成`"M3"`，永远不可能是`"M2"`，按旧条件
  这几类事件（包括权重最重的`shaking_intense`，当前值见
  `user_library.FRIENDLINESS_EVENT_CEILINGS`）实质上根本没法计分。
  修复：把门槛从`decision["M"] == "M2"`改成`primary_user is not None`——不再
  依赖M-channel的判定结果（它天生带确认延迟和优先级抢占，跟"边沿事件"语义不
  匹配），只要这一帧仍然把这个人追踪为`primary_user`就认为`fired_stimuli`是
  他做的、该计分。这本来就已经成立：B.9手势识别/B.11身份识别只对
  `primary_user`的裁剪区域跑，`fired_stimuli`不会混进别人的信号，不需要
  M-channel再额外过滤一次。
- **打分模型**：跟`decision_engine.py`事件层同一套"刺激-饱和"数学
  （`state += (ceiling - state) * FRIENDLINESS_STEP_RATIO`），但**不做衰减**——
  友好度是长期印象，不会像EUI那样几十秒/几分钟后自动回落到中立。每个事件类型独立
  收敛到自己的ceiling（同一种行为反复刷不会无限拉分），最终展示分数=
  `clamp(3.0 + 所有类型累计偏离量之和, 1.0, 5.0)`。具体每类事件的ceiling见
  `user_library.FRIENDLINESS_EVENT_CEILINGS`。
- **表情范围的设计取舍**：负面表情只计入`angry`/`disgust`，不含`sad`/`fear`——
  `sad`更可能是用户自己心情不好、跟机器人无关；`fear`更可能是机器人的动作/声音
  吓到了用户，是机器人的问题，不该扣用户好感度。
- **熟悉度系数**：纯粹是"累计互动时长"（只在M2时累加，跟`touch()`同一口径）的
  阶梯函数，`familiarity_coefficient_from_seconds()`：5分钟→1.1，15分钟→1.2，
  60分钟→1.3，24小时→1.4，144小时→1.5，不满5分钟是基准值1.0。**这是一个独立
  展示的数字，不参与友好度分数的计算**，两者不相乘也不相加。
- **分档命名**：数字之外，`user_library.friendliness_tier_name()`/
  `familiarity_tier_name()`给每个数值区间/取值配了一个名字，跟数字一起展示。
  如实说明一下：搜索过绝区零（ZZZ）游戏内"信赖度"系统的实际命名，没找到一份
  可核实的官方分档称号列表（该系统更像数值等级+剧情解锁，不是一套丰富的自定义
  称号体系），所以下面这两套名字不是照抄官方原文，而是按ZZZ整体的"绳网/信号/
  权限"赛博朋克黑客美学原创拟的——友好度用"信号强度"打比方（`FRIENDLINESS_
  TIER_NAMES`），熟悉度用"访问权限等级"打比方（`FAMILIARITY_TIER_NAMES`），
  跟游戏世界观常见用词（绳网、频道、权限、节点）风格一致，想换名字直接改这两张
  表即可，不影响任何计算逻辑：

  | 友好度区间 | 名称 | 熟悉度系数 | 名称 |
  | --- | --- | --- | --- |
  | [1.0, 2.0) | 警戒信号 | 1.0 | 访客权限 |
  | [2.0, 3.0) | 微弱信号 | 1.1 | 临时授权 |
  | [3.0, 4.0) | 清晰信号 | 1.2 | 常驻权限 |
  | [4.0, 5.0] | 共鸣频道 | 1.3 | 信任节点 |
  | | | 1.4 | 核心节点 |
  | | | 1.5 | 最高权限 |

- **查看方式**：`python manage_user_library.py --list`会一并显示这两个数字和
  对应的档位名称；`bombu_live_demo.py`运行时1Hz调试面板里`[Friendliness]`
  那一行也会打印当前已识别用户的实时数值+档位名称。

### 3.9 好感度调制EUI事件层响应（B.13，可选）

好感度不只是一个静态展示数字——用户设计：好感度偏离中立值(3.0)时，会反过来影响
`decision_engine.py`事件层("刺激-习惯化-饱和"那套`STIMULUS_CEILINGS`机制)对
**同一个人**的响应幅度和回落速度，好感度=3.0(或不传)时完全不改变现有行为。
代码都在`decision_engine.py`里（`_friendliness_scale_factors()`/
`_friendliness_deviation_ratio()`），`bombu_live_demo.py`只是在调用
`decision_engine.update()`前查出当前已识别用户的`friendliness_score`传进去。

- **规则**（原话）：好感度<3时，E/I受"上升信息"(ceiling>0的刺激，比如
  `praise`/`thumbs_up`)刺激幅度越小、回落越快；受"下降信息"(ceiling<0的刺激，
  比如`teasing`/`thumbs_down`)刺激幅度越大、回落越慢。U完全相反——受"上升信息"
  (比如`shaking_intense`/`teasing`)刺激幅度越大、回落越慢；受"下降信息"
  (比如`thumbs_up`/`praise`带来的U下降)刺激幅度越小、回落越快。好感度>3时跟
  上面完全相反。直觉：越不喜欢机器人的人，正面互动越难讨好、效果越快消退，
  负面互动却伤得更深、更久不能平复，机器人对这个人也保持更久的警惕；越喜欢
  机器人的人反过来。
- **只作用于事件层，不影响氛围层**：氛围层(`primary_user_detected`/距离/持续
  被抱着等状态型信号自己朝目标追赶的速度)不受好感度影响——用户原话用的是
  "刺激幅度"这种事件层已有的术语，氛围层是完全不同的一套机制，语义上不适用。
- **调制方式**：不修改`STIMULUS_CEILINGS`/`STIMULUS_RECOVERY_HALF_LIFE_*`表
  本身，只在每次触发/衰减时用`FRIENDLINESS_EUI_AMPLITUDE_SENSITIVITY`(0.5)/
  `FRIENDLINESS_EUI_HALF_LIFE_SENSITIVITY`(0.8)算出的缩放系数临时缩放这次
  生效的ceiling/半衰期——好感度偏离中立值达到最大(1.0或5.0分)时，被放大方向
  变成`(1+SENSITIVITY)`倍，被压制方向变成`(1-SENSITIVITY)`倍，中间线性插值。
  每个刺激类型的E/U/I三个维度分别按自己的ceiling正负号("上升信息"还是"下降
  信息")决定用哪个方向的系数，不是整个刺激类型共用一个系数（这也意味着调制
  生效后，同一个刺激类型的E/U/I现在可能按不同的有效半衰期衰减，调制之前三者
  是共用同一个衰减因子的）。
- **总开关**：`decision_engine.FRIENDLINESS_EUI_MODULATION_ENABLED`（默认
  `True`），设`False`即可完全禁用，行为回到调制之前的样子。
- **向后兼容**：`EUIEngine.update()`/`RuleBasedDecisionEngine.update()`新增的
  `friendliness_score`参数默认`None`，按中立(3.0)处理——所有已有调用方(包括
  全部旧测试)不用改一行代码，行为完全不变。

### 4. 运行测试

```bash
python test_decision_engine.py    # 决策引擎状态转移/EUI迟滞回归（trace式，人工核对打印内容）
python test_c5_integration.py     # C.5语义意图+COMMAND_STOP+M3联调（assert式，失败会抛异常）
python test_eui_habituation.py    # EUIEngine"刺激-习惯化-饱和"机制验证（trace式，人工核对打印内容）
python test_friendliness_eui_modulation.py # B.13好感度调制EUI事件层响应幅度/回落速度回归（assert式，纯decision_engine.py逻辑，不依赖重依赖）
python test_primary_user_tracker.py  # B.2主用户选择/延续/挑战逻辑+候选侦察降频结转回归（assert式，会给mediapipe/ultralytics/deepface打桩，不需要真的装这些重依赖）
python test_hand_gesture_recognizer.py # B.9手势识别降频/阈值/平滑/reset()回归（assert式，给GestureRecognizer打桩）
python test_crop_isolation_regression.py # cropped_display/cropped_bgr隔离回归（防止debug画点污染模型输入，源码静态检查+numpy语义验证）
python test_speech_attention_gate.py # "用户没面对机器人时speech不算数"规则回归，含ASR延迟场景（assert式）
python test_user_library.py       # B.11用户库匹配/LRU淘汰/10s+M2注册门槛+B.12友好度/熟悉度回归（assert式，只依赖cv2/numpy）
python test_fired_stimuli.py      # decision_engine.py fired_stimuli字段回归（B.12友好度打分复用的事件钩子，assert式）
python test_emotion_recognizer.py # B.6表情识别标签映射/逐类阈值/多数投票平滑回归（assert式，给HSEmotion打桩，不需要真的跑ONNX推理）
python test_occlusion_detector.py # B.8遮挡检测"看到够格的人脸就否决遮挡判定"回归（assert式，合成图像，不需要摄像头）
python test_face_identifier.py    # B.11身份识别、连续确认换人和embedding污染防护
python -m unittest test_bomb_diary.py test_profile_updater.py test_user_profile.py test_appearance_memory.py
```

除日记测试使用标准库 `unittest` 外，上述测试均可直接按命令运行，不要求安装 pytest。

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
| `BOMBU_BROWSER_VAD_THRESHOLD` | `0.35` | 浏览器语音起点VAD门槛，越低越灵敏也越易误触发 |
| `BOMBU_BROWSER_NEAR_FIELD_MIN_RMS` | `0.006` | 浏览器近场音量门槛 |
| `BOMBU_BROWSER_SPEECH_START_FRAMES` | `2` | 浏览器起点连续确认帧数（每帧约32ms） |
| `BOMBU_BROWSER_MIN_ASR_SECONDS` | `0.20` | 浏览器音频送入ASR的最短秒数 |
| `BOMBU_DLINE_STATE_PATH` | `bombu_dline_state.json` | D线子进程与主进程交换状态的JSON文件路径 |
| `BOMBU_LLM_CONFIG_PATH` | `diary/llm_config.json` | 非密钥模型配置文件；环境变量逐项优先 |
| `BOMBU_LLM_BASE_URL` | 配置文件值 | OpenAI兼容的日记模型API地址 |
| `BOMBU_LLM_API_KEY` | `api_key_file`内容 | 日记模型API密钥；环境变量优先，密钥文件被Git忽略 |
| `BOMBU_LLM_MODEL` | 配置文件值 | Qwen 32B或更大模型的完整ID |
| `BOMBU_DIARY_TIMEZONE` | 系统时区 | 日记分日与日期计算使用的IANA时区 |

---

## 已知限制

- **本机回归状态**：共享代码继续支持 macOS/Linux 本机摄像头、`sounddevice` 麦克风和本地串口，
  但 2026-07-28 的新增画像/日记联调主要在 Linux 云机完成；提交后仍需在目标 macOS 环境做一次完整硬件验收。
- **日记稀疏数据幻觉**：当增量窗口只有稳定视觉快照、没有新ASR/触摸/事件时，当前32B模型仍可能
  无视`NO_APPENDABLE_CONTENT`要求，把静默状态扩写成带时间、光线或意图推测的散文。现阶段Prompt已增强，
  但尚未加入调用模型前的确定性可写性门控和完整的生成后事实校验，稀疏数据日记不能视为完全可靠。
- **画像写入延迟**：画像在新ASR后立即由独立进程触发，但模型响应实测可能约55秒；后续ASR会在画像
  进程中排队。该延迟不阻塞YOLO、ASR、网页或日记生成。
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
- **B.6表情识别（HSEmotion）的色彩空间假设未实测验证**：`EmotionRecognizer.maybe_update()`
  在送进HSEmotion之前显式做了一次BGR→RGB转换（基于HSEmotion的归一化均值/方差是标准
  ImageNet RGB统计量这一判断推出来的），但没有拿真实摄像头画面实测对比过"转/不转"两种
  情况下的识别效果差异，如果发现表情识别效果反常，这是第一个该排查的点。另外换模型后
  沿用的降频/多数投票/逐类阈值这套参数是基于旧DeepFace模型时期的经验值，没有针对
  HSEmotion重新调过，实际置信度分布可能不一样，阈值需要之后用真实数据重新校准。
- **B.8遮挡检测的"人脸够格覆盖判定"**：2026-07新增——如果这一帧已经确认检测到一张够大
  的人脸(`primary_user_face_area_ratio`超过`FACE_AREA_THRESHOLD`)，直接判定为未遮挡，
  不再看`skin_ratio`/`blur_variance`这两个信号。原因是实测中出现过近距离真实人脸(肤色
  占比天然高、又容易近焦失焦)被这两个间接信号联合误判成`cover_camera`的情况，见
  `CameraOcclusionDetector`类文档。这个覆盖判定只解决"有清晰人脸时被误判"这一类场景，
  `skin_ratio=0.6`/`blur_variance=50.0`这两个阈值本身仍然是占位值，没有人脸时的误判
  （比如空房间某些暖色墙面）没有变化，仍待用真实数据校准。
- **B.11 known标签的"粘滞"策略是有意选择、非零代价**：`FaceIdentifier.reset()`在
  `identity_version`变化时不再清空`recognized_user_id`，只重置推理节流计时器强制立刻
  重新推理——这是因为`identity_version`不只在真的换人时才变化，主用户被短暂追丢
  (<`LOST_TOLERANCE_SECONDS`)后重新捕获到同一个人也会变化，之前的实现会导致known标签
  在这种场景下反复闪烁消失。代价是：如果这一刻真的换成了另一个人，画面上可能会有最长
  `RECOGNITION_INFER_INTERVAL_SECONDS`（约1秒）的窗口期显示的还是上一个人的known标签，
  直到下一次推理把它纠正过来——这是按需求明确选择的取舍（连续性优先于换人瞬间的
  即时正确性），不是遗漏。
- **【重要/破坏性修复】B.11人脸识别曾经把同一个人识别成两个不同用户**：根因是
  `FaceIdentifier.maybe_update()`调用`DeepFace.represent()`时用了
  `detector_backend="skip"`——SFace这类识别模型依赖"按双眼位置对齐"过的输入才能
  稳定出embedding，`skip`会让DeepFace完全跳过检测和对齐，直接把我们自己框的矩形
  裁剪区域(双眼没有被摆正)硬喂给模型。实测中同一个人被连续注册成`known01`和
  `known03`两个不同用户，两者embedding的余弦距离高达0.83~0.93，远超
  `RECOGNITION_MATCH_THRESHOLD`=0.593。
  第一版修复改成`detector_backend="opencv"`，但实测又发现新坑：DeepFace的opencv
  检测器依赖opencv-python自带的Haar cascade数据文件
  (`cv2/data/haarcascade_frontalface_default.xml`)，这个文件在部分opencv-python
  安装方式下会缺失(比如混装了`opencv-python-headless`)，缺失时`represent()`每次
  都抛异常、被静默兜住，人脸识别功能整体失效但不报崩溃，很隐蔽。
  第二版改成`detector_backend="mediapipe"`，不依赖任何opencv自带数据文件，但实测
  又踩了新坑：DeepFace的mediapipe检测器用的是旧版"Solutions" API
  (`mp.solutions.face_detection`)，这个项目装的mediapipe版本没有导出`mp.solutions`
  (项目其余地方用的都是新版Tasks API)，报`module 'mediapipe' has no attribute
  'solutions'`，同样是"某个检测后端依赖了当前环境里缺失的可选组件"这类问题。
  第三版改成`detector_backend="centerface"`（见`user_library.RECOGNITION_DETECTOR_BACKEND`）：
  DeepFace自带的一个很小的独立ONNX人脸检测模型，只依赖`cv2.dnn`(opencv编译进主库的
  核心DNN推理模块，不是像Haar cascade那样容易缺失的可选数据文件)，不依赖mediapipe
  的任何API、也不依赖ultralytics特定版本(yolov8n-face这个选项对ultralytics版本有
  硬性要求、权重还挂在Google Drive上，直接下载容易遇到确认页面/限流问题，权衡后
  没选)。权重文件从GitHub直接下载，比其他检测器都小，目前是踩坑最少的选择。
  **这是破坏性变更**：在这次修复之前注册的用户，embedding是用未对齐的方式算出来的，
  跟修复后的新embedding不是同一套分布，不能指望它们还能正常互相匹配。升级到这版
  代码后，建议直接清空`user_library/`目录（删掉`index.json`和`photos/`）重新采集，
  不要指望旧数据能继续用。
- **DeepFace centerface检测后端的已知bug，已在代码里绕开**：`CenterFace.decode()`
  内部的`boxes_np`/`lms_np`只在"这一帧检测到至少一张脸"的分支里才会被赋值，如果
  某一帧centerface自己的置信度阈值(默认0.35)没有任何区域过关，函数末尾直接
  `return`这两个未赋值的局部变量，抛`UnboundLocalError`——这是DeepFace自己代码的
  bug，不是环境问题，`enforce_detection=False`本来想要的"检测失败就优雅退化"被这个
  bug绕过去了。`FaceIdentifier.maybe_update()`里已经识别这个特定报错(判断异常信息
  里有没有`"boxes_np"`)并安静吞掉，不当异常打印、也不影响后续识别，等价于"这一帧
  没找到脸，跳过"。
- **B.11识别推理频率：1Hz→2Hz(临时缓解卡顿)→1Hz(自对齐方案验证有效后改回)**：
  最初1Hz频率下，人脸身份识别每周期要跑"centerface检测+SFace embedding"两次
  模型推理，且整条B线都跑在主线程/视频渲染同一个循环里(不像C/D线是独立进程)，
  实测导致画面明显卡顿，一度把`RECOGNITION_INFER_INTERVAL_SECONDS`调到2.0秒
  临时缓解。后来定位到卡顿的根因其实是"重复跑了两次模型推理"(见下面"改用自己
  对齐+skip"那条)，改成每周期只需一次推理后，画面流畅度明显改善，于是把间隔
  改回1.0秒，换取更快的身份确认速度。另外仍保留了"人脸占比太小(离得远/侧脸)时
  不触发这次推理"的门槛(复用`MIN_FACE_AREA_RATIO_FOR_ENROLLMENT`)，减少大概率
  失败的尝试。如果之后又出现卡顿，`RECOGNITION_INFER_INTERVAL_SECONDS`是第一个
  可以往回调大的地方——已识别身份是"粘滞"的，不会因为确认慢一点就从画面上消失。
- **B.11改用自己对齐+`detector_backend="skip"`，省掉重复的人脸检测(第四版，
  降低卡顿)**：上面两版把detector_backend从`"skip"`换成`"opencv"`/`"mediapipe"`/
  `"centerface"`，本质代价是"每个识别周期从一次模型推理(embedding)变成两次
  (检测+embedding)"，这才是本节最开始那条"画面变卡顿"记录的真正根源，只是
  当时误以为是频率问题。既然B.5(`line_b_dev.py`的`face_landmarker`)本来每帧
  就已经在算人脸关键点(供B.6/B.7使用)，没必要再让DeepFace内部单独跑一次
  centerface重新找双眼位置——现在`FaceIdentifier.maybe_update()`会复用这份
  landmarks(通过新增的`estimate_eye_centers_from_landmarks()`估算双眼中心，
  见`FACE_LANDMARK_INDEX_LEFT_EYE_INNER_CORNER`/`_RIGHT_EYE_INNER_CORNER`)，
  自己用`align_face_by_eyes()`做旋转对齐(思路跟DeepFace内部的`align_face`
  一致：算出双眼连线角度，反向旋转整张裁剪图，只做旋转、不做5点仿射形变)，
  对齐后直接传`detector_backend="skip"`，把"两次模型推理"降回"一次"。
  **这不是走回第一版的老路**：第一版`"skip"`的问题根源是完全不对齐(直接拿
  没摆正的矩形裁剪硬喂给SFace)，不是`"skip"`这个参数本身有问题；现在在
  skip之前先自己对齐，效果上等价于当年改用真实检测器要解决的问题，速度还
  更快。只有极端情况下调用方没能提供双眼关键点(理论上不应该发生，因为
  裁剪本身就是从landmarks算出来的，纯防御性兜底)，才会退回`centerface`
  重新检测+对齐——`RECOGNITION_DETECTOR_BACKEND`这个配置现在只在兜底路径上
  还有意义。**如果这版效果不理想(比如自己实现的旋转对齐不如DeepFace内部
  检测器精确，导致匹配变得不稳定)，回退方式很简单**：把
  `bombu_live_demo.py`里传给`face_identifier.maybe_update()`的
  `eye_points`参数去掉(或者恒传`None`)，就会自动、无痛地退回上一版"每次都用
  centerface检测+对齐"的行为，不需要改`FaceIdentifier`内部逻辑。
- **B.11识别间隔用户实测确认自对齐方案有效后，从2.0秒改回1.0秒**：上面"改用
  自己对齐+skip"生效后画面流畅度明显改善，用户实机验证后要求把识别频率调快，
  换取更快的身份确认速度。如果之后又出现卡顿，`RECOGNITION_INFER_INTERVAL_
  SECONDS`是第一个可以往回调大的地方。
- **边缘设备(Jetson Orin NX/Nano、树莓派5等)性能优化第一批：YOLO降分辨率+
  B.2/B.9降频**：
  1. `YOLO_INFERENCE_IMGSZ=416`(原来是ultralytics默认的640)——YOLO是B线
     "每帧必跑"的三个模型之一，且是其中唯一对整张画面做全分辨率推理的，640→416
     能明显降低这部分开销；这个项目场景是近距离人机交互，不依赖检测画面远处的
     小个体，416下的精度损失基本不影响实际效果。
  2. `CANDIDATE_FACE_SCOUT_INTERVAL_SECONDS=0.2`(约5Hz)——B.2候选人脸侦察
     原来对画面里每一个候选人都每帧跑一次mediapipe人脸关键点检测，人越多开销
     越大。**这里不能简单粗暴降频**：如果跳过侦察的帧把候选人的`face_area_
     ratio`当成0.0，会导致`PrimaryUserTracker.update()`里"这一帧没有任何
     候选人够格"，从而把换主用户用的挑战计时器(`switch_candidate_since`)
     重置归零——实测验证过这会实质性破坏"持续挑战`SWITCH_HYSTERESIS_SECONDS`
     秒后换人"这个功能，不是简单的精度损失。修复方式是新增
     `lookup_cached_face_area_ratio()`：跳过的帧不置0，而是用人体框IoU找
     上一次真实侦察的结果结转过来，保持`candidates`列表在降频间隔内稳定，
     换人判定的连续性不受影响。另外**当前主用户本身完全不受这个降频影响**，
     每帧仍然重新检测——B.8遮挡判定覆盖逻辑、B.11入库质量门槛都依赖主用户的
     `face_area_ratio`保持实时。
  3. `HAND_GESTURE_INFER_INTERVAL_SECONDS=0.2`——B.9手势识别原来是B线里
     唯一一个完全没做降频、每帧无脑跑的模型，现在跟B.6表情识别一样加上推理
     间隔限制，静态手势信号本来就不需要逐帧确认。取值方式：参考
     `EMOTION_INFER_INTERVAL_SECONDS`(0.6秒)跟`EMOTION_SMOOTHING_WINDOW_
     SECONDS`(1.5秒)的比例(窗口/间隔≈2.5，保证平滑窗口内至少能采到2-3个
     样本)，`HAND_GESTURE_SMOOTHING_WINDOW_SECONDS`是0.5秒，按同样比例算出
     0.2秒。
- **【重要/破坏性修复】cropped_display跟cropped_bgr共享同一份像素，debug画点被"烧"
  进了模型的真实输入里**：用户实测B.11同一个人前后两张照片，余弦距离高达~0.9(远超
  `RECOGNITION_MATCH_THRESHOLD=0.593`)，一度怀疑是自己实现的对齐(旋转)精度不够。
  排查后发现真正原因是`bombu_live_demo.py`(以及`line_b_dev.py`自身的独立测试循环)
  里`cropped_display = cropped_bgr`这一行——`detect_face_landmarks()`返回的
  `cropped_bgr`本身是`frame`的numpy切片(view，不是拷贝)，`cropped_display`又只是
  它的另一个引用，不是副本。随后`draw_face_landmarks_manual()`(画约478个绿色关键点)
  和`cv2.line()`(画头部朝向线)都直接画在`cropped_display`上——因为是同一份内存，
  这些debug标记实际上被画进了`cropped_bgr`本身的像素里。而`face_only_crop`是从
  `cropped_bgr`切出来的，`emotion_recognizer`(B.6)、`face_identifier`(B.11)拿到的
  都是"脸上被画了几百个绿点"的画面；`hand_gesture_recognizer`(B.9)之前更是直接吃
  `cropped_display`(点+线都在)。关键点位置每帧都会随姿态/表情轻微变化，画出来的
  绿点图案也跟着变，这些图案差异对SFace这类模型来说是显著的像素级噪声，足以让同一个人
  被误判成两张完全不同的脸——这才是distance异常偏高的根因，不是对齐算法本身的问题。
  修复：`cropped_display = cropped_bgr.copy()`，把可视化用的副本跟喂给模型的原始画面
  彻底分开；`hand_gesture_recognizer.update()`也改成传入干净的`cropped_bgr`而不是带
  标记的`cropped_display`。这个bug从B.5/B.6引入debug可视化开始就一直存在，影响范围
  是B.6/B.9/B.11三个模型的输入质量，不是这次B.11优化才引入的——顺带也应该会小幅提升
  表情识别的准确率(HSEmotion之前也是吃着带绿点的画面在跑)。
- **B.11 known标签在同一个人持续在场时于两个known编号之间来回跳变**：修复
  cropped_display污染bug之后仍然可能发生(尤其是库里因为早期对齐bug已经把同一个人
  重复注册成了两个条目，比如known01/known02)——原因是`FaceIdentifier.maybe_update()`
  之前每次成功推理都无条件用最新的`match()`结果覆盖`recognized_user_id`，如果库里
  确实存在两份跟当前脸都很接近的embedding聚类，每帧谁的距离更近一点纯属噪声，识别
  结果就会来回切换，即使主用户从未真正换过人。修复：新增`FaceIdentifier.
  identity_locked`会话内锁定——同一个主用户会话(`identity_version`不变)里，第一次
  成功匹配到某个`user_id`后就锁定显示这个结果，不再被后续推理覆盖，只有
  identity_version变化(真的换人/被短暂追丢重新捕获)才重新允许裁决一次。**这是个
  权衡，不是彻底解决**：如果会话内第一次匹配恰好判断错了，会一直锁定在错的结果上
  直到下一次identity_version变化。真正治本的办法是用`manage_user_library.py`把
  库里因为历史bug重复注册的条目清理掉(比如确认known01/known02其实是同一人，删掉
  其中一个)，从根上减少这种"两份高度相似embedding互相竞争"的情况。
- **B.12友好度/熟悉度数值+分档名称也叠加到了实时画面的检测框标签上**：
  `bombu_live_demo.py`可视化部分，`primary_user known01`标签后面现在会追加
  `好感X.X(档位名)  熟悉X.X(档位名)`，跟`manage_user_library.py --list`/
  `[Friendliness]`调试行展示的是同一份数据(`user_library.friendliness_tier_
  name()`/`familiarity_tier_name()`)，`FRIENDLINESS_ENABLED=False`时不显示这部分
  （避免一直显示冻结不更新的旧值造成误解）。**已知风险，如实告知**：这段文字里的
  中文字符（"好感"/"熟悉"以及"警戒信号"这类分档名称）是用`cv2.putText`的内置
  Hershey字体画的，这套字体本身不含CJK字形——OpenCV官方就没有提供开箱即用的中文
  渲染能力，本文件里更早的`"!! SAFETY_OVERRIDE (跌落/安全事件) !!"`那行其实已经
  是同样的问题，只是此前没人specifically验证过。实际效果取决于运行环境的OpenCV
  构建和系统字体后备机制，**没有在真实设备上验证过这几个中文字符能不能正常显示，
  很可能会看到空白方块或乱码**，不是承诺一定能正确渲染。如果实测确认显示不正常，
  真正的解决办法是引入PIL(Pillow)+CJK字体文件，单独把这一小块标签区域转成PIL
  图像画完再贴回`frame`(不必整帧走PIL，控制性能开销)，目前出于"不引入新依赖/
  新字体文件部署风险"的考虑没有默认做这层处理，等确认有没有必要再加。

---

## 版本记录

当前版本见 [VERSION](VERSION) 文件；主要版本变化已列在本文档顶部版本号后。
