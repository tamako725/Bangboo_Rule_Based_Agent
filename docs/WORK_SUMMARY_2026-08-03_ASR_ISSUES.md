# 2026-08-03 ASR 联调问题与遗留事项

## 结论

今天没有解决 ASR。当前版本不能作为可用基线：VAD/端点检测会在“完全听不到”和“永久正在聆听”之间反复切换，静音可能被识别成 `Yeah.`，同时视觉主进程再次出现极高 CPU 占用。继续微调固定阈值的收益很低，下一次应先隔离音频链路并建立可重复的录音样本与离线测试，再重新接回完整系统。

## 当前代码和 Git 状态

- 当前分支提交：`5d876d5b5cff7754f9765075fabd114c7b89dfbb`。
- `HEAD` 与 `origin/feature/diary-dev` 已核对为同一提交。
- 模型缓存没有删除。
- 当前有 3 个未提交文件：
  - `audio_process_worker.py`
  - `diary/browser_audio_worker.py`
  - `diary/cloud_live_bridge.py`
- 当前差异规模：157 行新增、19 行删除。
- `diary/browser_audio_worker.py` 和 `audio_process_worker.py` 最初已确认与 `5d876d5` 一致；之后为今天的诊断和 VAD 实验再次产生了改动。
- 这些未提交改动是实验状态，不应直接提交或视为稳定实现。

## 今日问题时间线

### 1. 回退后老版本仍无法正常识别

项目曾强制同步到远程 `feature/diary-dev` 的 `5d876d5`。只保留了模型缓存，工作区其他临时文件被清理。回退后浏览器 ASR 仍出现：

- 经常完全检测不到说话；
- 页面没有“正在聆听”；
- 或一旦开始监听便一直不结束；
- 无实时字幕；
- 正常语速和轻声说话尤其容易漏掉；
- 句首丢失、长句只得到零碎片段。

这说明问题不只是此前实验代码残留；`5d876d5` 的浏览器音频适配链路本身也不是可靠基线。

### 2. CPU 持续满载

第一次现场发现：

- `cloud_live_bridge.py` 一度约占 18 个 CPU 核；
- 主进程创建了大量原生计算线程；
- 浏览器断开后，视觉循环仍可能重复推理最后一帧；
- OpenCV、ONNX Runtime、MediaPipe、TensorFlow/OpenBLAS 等线程池共同放大占用。

为此做过：

- 在原生库导入前设置线程环境变量；
- 默认 `BOMBU_CPU_THREADS=2`；
- 设置 `cv2.setNumThreads(...)`；
- 浏览器没有新画面时不再返回上一帧重复推理。

修复后曾测得空闲时相关进程实时 CPU 为 0%，整机约 96.7% idle。但今天结束前问题复发：

```text
PID 226594  python diary/cloud_live_bridge.py  %CPU 1700
PID 226821  diary/browser_audio_worker.py      %CPU 13.6
```

`ps` 的 `%CPU` 是进程生命周期平均值，但 `1700%` 足以表明初始化或运行阶段再次消耗了约 17 个核心。用户界面同时观察到 CPU 约 97%。CPU 修复尚未闭环，必须区分：

1. 模型初始化瞬时峰值；
2. 有视频帧时视觉推理的稳态占用；
3. 浏览器断线后的空闲占用；
4. ONNX Runtime 自身不受 OpenMP 环境变量完整约束的问题。

### 3. 重复启动与端口冲突

出现过：

```text
OSError: [Errno 98] address already in use
```

涉及 HTTP 6008 和文本 UDP 6011。原因包括：

- 已有测试服务占用 6008；
- aiohttp 原逻辑在 HTTP 端口真正绑定之前就启动管线子进程；
- 主进程绑定失败后，画像/文本 worker 仍可能继续运行并成为孤儿进程；
- 后续手动启动又与孤儿 worker 抢内部端口。

已将管线线程延迟到 HTTP 服务开始运行后再启动，并多次人工清理孤儿进程。该方案降低了风险，但尚未实现正式的单实例锁、PID 文件和统一进程组清理。

### 4. 原始 Silero VAD 行为矛盾

原浏览器适配参数为：

```text
VAD_THRESHOLD = 0.35
NEAR_FIELD_MIN_RMS = 0.006
SPEECH_START_CONFIRM_FRAMES = 2
MIN_ASR_AUDIO_SECONDS = 0.20
```

起点必须同时满足 Silero 概率和 RMS 门槛，终点主要依赖 Silero。实测出现两种相反现场：

- 静音时 `RMS≈0.0138 / VAD≈0.9349`，导致永久“正在聆听”；
- 另一次说话后状态为 `RMS≈0.0039 / VAD=0.00`，导致完全无法开始监听。

这说明当前浏览器 WebAudio 输入经过自动增益、回声消除、降噪和重采样后，Silero 输出非常不稳定；同时仅看某一帧 RMS/VAD 也无法代表整段音频。

### 5. 增加诊断值

为了区分传输、音量、VAD 和 ASR，给状态文件及网页增加了：

- `audio_rms`
- `vad_probability`
- `vad_raw`
- `near_field`

网页状态栏增加 RMS/VAD 展示。这些字段有诊断价值，可以保留思路，但当前实现每个 32 ms 帧都会原子写 JSON，可能造成额外 IO 和调度开销，后续应限频到 5–10 Hz。

### 6. 自适应底噪门控尝试失败

曾实现：

- 启动后约 1 秒校准底噪；
- 开始门槛为底噪倍数；
- 继续录音使用更低倍数；
- 后续降低最低 RMS 和倍率；
- 暂时取消 Silero 对起点的一票否决。

结果仍在“听不到”和“一直聆听”之间切换。主要问题是：

- 自动增益使人声与底噪能量差不稳定；
- 空闲期更新底噪可能把真实人声吸收到基线；
- 单帧阈值无法处理持续背景声和浏览器处理伪影；
- 没有真实录音样本，所有参数都在盲调。

### 7. 迁移 `/root/autodl-tmp/t` 的简朴方法

检查确认 `t` 并没有自定义神经网络 VAD。它直接使用：

```python
r = speech_recognition.Recognizer()
audio = r.listen(source)
text = r.recognize_google(audio, language="zh-CN")
```

SpeechRecognition 3.17 默认切段参数为：

- 初始能量阈值：300（int16 尺度，约等于 float RMS 0.00915）；
- 动态能量倍率：1.5；
- 静音断句：0.8 秒；
- 最短语句：0.3 秒；
- 前后非语音保留：0.5 秒。

已把类似状态机移入 `diary/browser_audio_worker.py`，并在浏览器链路绕过 Silero 的实际判定，后端 ASR 仍为 SenseVoice，热词、意图和规则系统仍接在后面。

迁移后仍发生永久“正在聆听”。原因之一是浏览器静音能量长期维持在 `RMS≈0.008–0.010`，频繁超过/接近动态阈值，使 0.8 秒连续静音无法完成；到 10 秒强制结束后又会立即被背景信号重新触发，因此页面几乎一直显示监听中。

### 8. 浏览器音频回声路径

发现网页中存在：

```javascript
source.connect(processor)
processor.connect(audioCtx.destination)
```

这会把麦克风处理节点直接送到扬声器输出，可能形成监听/回声路径。已改为通过 `gain=0` 的静音节点连接 destination，以保留 ScriptProcessor 回调但不播放麦克风声音。

修改后问题仍未解决。可能原因包括浏览器缓存未更新、设备本身持续底噪、自动增益抬高静音，或能量状态机仍不适合该输入。

### 9. 假字幕 `Yeah.`

结束前实时现场：

```json
{
  "browser_connected": true,
  "audio_packets": 3624,
  "speech_detected": true,
  "asr_text": "Yeah.",
  "audio_rms": 0.005252,
  "vad_probability": 0.0
}
```

但同一时刻 `bombu_audio_state.json` 中：

```json
{
  "speech_detected": true,
  "asr_text": "",
  "audio_rms": 0.01,
  "vad_probability": 0.0
}
```

这说明 `/status` 返回的 `Yeah.` 并非来自当前 `bombu_audio_state.json`，更可能来自：

- `bombu_text_state.json` 的新鲜度/优先级逻辑；
- 旧文本状态没有正确清空；
- 静音片段被 SenseVoice 误识别后写入另一个状态源；
- 多 worker 或旧进程同时写状态。

这是独立于 VAD 的状态合并 bug。下一次必须给每条状态增加 `source`、`sequence_id`、`segment_id` 和时间戳，并在页面明确显示字幕来源，禁止不同来源静默覆盖。

### 10. 服务/worker 生命周期不可靠

多次出现：

- 主服务不存在但旧状态文件仍显示“正在聆听”；
- 浏览器页面保留旧 WebSocket/旧字幕；
- 主进程停止后子进程成为 PPID 1 的孤儿；
- 浏览器断开时音频 worker 每 5 秒把“没收到 UDP 包”误报成麦克风设备异常并反复重开虚拟流；
- 视频无输入时每 5 秒打印摄像头失败/重连，制造大量日志噪声。

浏览器 UDP 适配不是真实声卡，断流时不应该执行 sounddevice 的设备重连语义。需要让桥接层显式传递连接状态，并在断开时进入 idle，而不是循环重建 socket/stream。

## 当前架构中的关键问题

1. 浏览器负责 WebAudio 重采样到 16 kHz float32，经 WebSocket 发给桥接层，再转 UDP 给伪 sounddevice。链路层级太多，缺少序号、丢包统计和录音落盘。
2. VAD 和 ASR 只处理实时流，没有保存“实际送给模型的音频”，无法复现问题。
3. 完整视觉、画像、文本、音频、规则系统同时启动，CPU/GPU 干扰严重，无法单独判断 ASR 延迟。
4. 状态文件有多个来源，且通过新鲜度和非空文本隐式合并，容易展示旧字幕。
5. UI 的“正在聆听”只是状态字段，不代表 ASR 正在工作；服务退出后旧 JSON 仍可能误导。
6. SenseVoice 是整段推理，不会提供真正的流式中间字幕；当前所谓流式仅是持续采集和结束后识别。

## 下次建议的处理顺序

### 第一阶段：冻结完整系统，做最小音频探针

只运行一个独立程序：浏览器 WebSocket → 16 kHz float32 → 保存 WAV。不要加载视觉、画像、BGE、规则系统或 ASR。至少采集：

- 10 秒安静；
- 轻声一句；
- 正常语速长句；
- 句中停顿；
- 不同浏览器/麦克风各一组。

必须人工播放 WAV，确认不是静音、回声、倍速、字节序错误或重采样失真，并统计每帧 RMS、峰值、DC offset、丢包和时间间隔。

### 第二阶段：离线比较切段器

在同一批 WAV 上离线比较：

- SpeechRecognition 能量法；
- Silero VAD；
- WebRTC VAD；
- 简单 RMS hysteresis。

输出统一的开始/结束时间，不连接 ASR。确定一种能稳定覆盖句首、句尾和轻声的方案后再上线。

### 第三阶段：单独验证 ASR

把人工确认过的完整 WAV 直接交给 SenseVoice，记录：

- 推理耗时；
- 实际文本；
- 空音频幻觉（如 `Yeah.`）；
- 中文热词命中情况。

只有此阶段识别仍差，才评估换 FunASR Paraformer、SenseVoice 其他版本或商业流式 ASR。换更大的 ASR 模型不能修复 VAD 没切出音频的问题。

### 第四阶段：重新接入规则系统

ASR worker 应只输出带唯一 `segment_id` 的事件：

```text
speech_start → partial(optional) → speech_end → final_text
```

规则系统消费 final_text；UI 显示相同事件流。禁止从多个 JSON 状态文件猜测哪个文本更新。

### 第五阶段：CPU 隔离

- 给视觉推理降帧，例如浏览器 4 FPS、服务端最多 2 FPS；
- 空闲/断线时完全停止视觉推理；
- 明确配置 ONNX Runtime intra/inter-op 线程，而不只依赖环境变量；
- ASR 单测时禁用视觉、InsightFace、MediaPipe、BGE 和画像 worker；
- 用 `top`/`pidstat` 记录初始化峰值和 60 秒稳态，而不是只看生命周期平均 `%CPU`。

## 不建议继续做的事情

- 没有录音样本时继续来回调单个 RMS/VAD 阈值；
- 同时改起点、终点、降噪、ASR 模型和流式策略；
- 用 UI 是否显示“正在聆听”判断模型质量；
- 在完整视觉系统高 CPU 状态下评价 ASR 实时性；
- 让多个 worker 用无来源标识的 JSON 文件覆盖字幕；
- 把当前未提交实验改动直接合并为稳定版本。

## 今日结束时的明确遗留项

- [ ] ASR 仍不可用。
- [ ] VAD/端点检测仍会永久“正在聆听”。
- [ ] 有时完全检测不到说话。
- [ ] 静音出现假字幕 `Yeah.`。
- [ ] `/status` 与 `bombu_audio_state.json` 文本不一致。
- [ ] 主进程 CPU 再次达到约 1700% 的多核累计占用，用户侧看到约 97%。
- [ ] 浏览器断流导致伪 sounddevice 每 5 秒重连并刷日志。
- [ ] 视频断流仍反复打印摄像头失败/重连。
- [ ] 缺少原始音频录制和可复现测试集。
- [ ] 缺少 ASR-only 启动模式。
- [ ] 缺少可靠的单实例、进程组退出和孤儿 worker 清理。
- [ ] 当前 3 个文件的实验差异需要后续审查、拆分或丢弃。
