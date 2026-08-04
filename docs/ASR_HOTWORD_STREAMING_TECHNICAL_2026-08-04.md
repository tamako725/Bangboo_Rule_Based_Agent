# 热词与流式 ASR 强化技术说明（2026-08-04）

## 1. 目标

本次强化针对两个项目专有称呼：

- 邦布
- 伊埃斯

要求：

- 称呼可以出现在句首、句中或句末。
- 用户说话时能够持续看到临时识别结果。
- 句末结果必须尽量利用热词上下文纠正专有词。
- `ES` 等模型常见输出需要统一成“伊埃斯”。
- 临时识别不能重复触发决策事件。
- VAD 不能切掉句首短称呼。

## 2. 原模型问题

此前使用 SenseVoiceSmall。真实样本说明其对普通中文句子有效，但对短促专有词不稳定：

| 语音内容 | 曾出现的结果 |
|---|---|
| 邦布 | 嗯、空文本、日语字符、帮助 |
| 伊埃斯 | 空文本、标点、ES |
| 你可以听到我说话吗 | 基本正确 |

对本地 FunASR 源码和实际调用进行检查后确认，SenseVoice 的普通推理接口不会真正利用传入的 `hotword` 参数完成模型级上下文偏置。因此仅给 SenseVoice 增加一个同名参数不能解决问题。

## 3. 模型选择

使用两套职责不同的模型。

### 3.1 在线 Paraformer

模型：

```text
iic/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-online
```

职责：

- 接收约 600 ms 音频块。
- 使用跨块 cache 保留上下文。
- 返回说话过程中的临时字幕。
- 优先保证及时反馈，不承担最终热词事件判断。

核心参数：

```python
chunk_size = [0, 10, 5]
encoder_chunk_look_back = 4
decoder_chunk_look_back = 1
is_final = False
```

### 3.2 SeACo Paraformer

模型：

```text
iic/speech_seaco_paraformer_large_asr_nat-zh-cn-16k-common-vocab8404-pytorch
```

职责：

- VAD 完成切段后重新识别整句话。
- 使用模型级热词上下文偏置。
- 输出正式字幕与关键词事件。

默认热词：

```text
邦布 伊埃斯
```

可通过环境变量覆盖：

```bash
BOMBU_ASR_HOTWORDS="邦布 伊埃斯"
```

## 4. 双阶段识别流程

```text
麦克风音频
   │
   ├─ VAD 检测到说话
   │      └─ 保留约 0.5 秒句首回溯
   │
   ├─ 每约 600 ms
   │      └─ 在线 Paraformer → partial 临时字幕
   │
   └─ VAD 检测到自然停顿
          └─ SeACo + 热词 → 最终字幕
                    └─ 文字归一化
                              └─ 写状态 + 触发一次性关键词事件
```

流式字幕只用于反馈。即使临时结果包含“邦布”或“伊埃斯”，也不增加
`keyword_just_detected`；只有最终结果确认后才增加一次计数器，避免一句话触发多次。

## 5. 句首回溯

VAD 为了防止误触发，需要连续命中多个音频帧才进入 `speaking`。如果从确认时刻才开始保存音频，短促的第一个音节可能已经结束，例如：

- “邦”被切掉，只剩“布”。
- “伊”被切掉，只剩“埃斯”或“ES”。

当前在等待阶段维护最近约 0.5 秒的环形缓冲。确认开始说话时，把回溯音频与当前帧一起交给流式和最终识别。

该修改在真实录音中恢复了此前被裁掉的第一个“邦布”。

## 6. 文字归一化

实现位置：

```text
diary/keyword_normalizer.py
```

### 6.1 邦布变体

覆盖经过真实识别或同音推断得到的保守变体，例如：

- 帮布
- 帮部
- 邦不
- 棒布
- 帮不（但排除普通短语“帮不帮”）

### 6.2 伊埃斯变体

覆盖：

- 伊艾斯、伊爱斯
- 依艾斯、衣爱斯
- 一爱斯、一艾斯
- ES、E S、E.S

`ES` 可以位于中文句子的任意位置：

```text
ES你听得到吗      → 伊埃斯你听得到吗
我刚才在叫ES      → 我刚才在叫伊埃斯
你好，E.S！        → 你好，伊埃斯！
```

ASCII 边界用于防止误改普通英文：

```text
YES       → 不修改
TEST      → 不修改
ESM模块   → 不修改
```

归一化返回：

```python
(normalized_text, keyword)
```

其中 `keyword` 为 `邦布`、`伊埃斯` 或 `none`。

## 7. Windows 联调实现

Windows 客户端：

```text
windows_client/bombu_windows_client.py
```

职责：

- 使用本机 `sounddevice` 采集麦克风。
- 转换为 16 kHz float32 单声道。
- 通过 WebSocket 发送到 6006。
- 显示 `partial` 和最终 `result`。
- 最终结果后自动继续，不要求点击认可按钮。

云机服务：

```text
diary/vad_asr_test_server.py
```

6006 是 `bombu_audio_state.json` 唯一写入者。6008 只读取该状态并检查
`http://127.0.0.1:6006/health`，不得初始化或覆盖文件。

## 8. Mac 主版本实现

Mac 不使用公网 6006，而是在本机音频子进程中加载相同类型的模型：

```text
bombu_live_demo.py
└── audio_process_worker.py
      └── diary/hotword_asr_engine.py
```

`HotwordStreamingASR` 封装：

- 在线模型加载。
- SeACo 模型加载。
- 流式 cache 和音频缓冲。
- 热词最终识别。
- 文字清理与归一化。

如果默认 ModelScope 缓存中存在 `model.pt`，直接使用缓存；否则按模型 ID 下载。也可显式指定：

```bash
BOMBU_STREAM_ASR_MODEL_DIR=/path/to/online-model
BOMBU_HOTWORD_ASR_MODEL_DIR=/path/to/seaco-model
```

Mac 音频状态额外包含：

```json
{
  "service": {
    "status": "ready",
    "pid": 12345,
    "mode": "mac-local-subprocess",
    "error": "",
    "heartbeat_at": 0
  }
}
```

主进程只读取状态，不导入 FunASR，从而继续隔离 MediaPipe 与 PyTorch/FunASR 的原生库冲突。

## 9. 状态与事件合同

持续状态：

- `speech_detected`
- `asr_text`
- `keyword`
- `speech_emotion`
- `semantic_intent`
- `semantic_intent_confidence`

一次性事件通过只增不减的计数器传递：

- `keyword_just_detected`
- `command_stop_just_detected`
- `environmental_play_just_detected`
- `loud_noise`

写入采用“临时文件 + 同文件系统原子替换”，主进程不会读到半份 JSON。

## 10. 验证方法

关键词归一化测试：

```bash
python test_keyword_normalizer.py
```

云机全链真实录音回放：

```bash
python diary/full_chain_asr_smoke_test.py \
  diary/vad_asr_calibration/keyword_samples/<sample>.wav
```

验收条件：

- 至少返回一次 `partial`。
- 返回非空最终结果。
- 6008 报告 `asr_service_status=ready`。
- 6008 读取到与 6006 一致的最终文字。
- 6008 读取到与 6006 一致的关键词。

2026-08-04 实测：

```json
{
  "ok": true,
  "partial_count": 5,
  "final_text": "邦布邦布你会听到我说话吗",
  "keyword": "邦布",
  "consumer_asr_status": "ready"
}
```

## 11. 已知边界

- 在线临时字幕可能出现错字或重复，最终结果以 SeACo 为准。
- 极短的孤立称呼仍比带上下文的完整句子更难识别。
- 热词会提高目标词概率，但不能保证所有噪声环境下百分之百命中。
- Mac 首次运行若没有模型缓存，需要准备两套较大的模型。
- Windows 联调依赖公网到 6006 的连接；Mac 正式版不受该网络影响。
- 真实录音和自动观察记录属于本地调试数据，不进入 Git。
