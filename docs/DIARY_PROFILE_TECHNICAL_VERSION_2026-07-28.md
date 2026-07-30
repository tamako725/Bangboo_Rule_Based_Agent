# 邦布日记与长期用户画像技术设计及版本演进

文档版本：v0.3
对应代码日期：2026-07-28
适用仓库：`Bangboo_Rule_Based_Agent`

## 1. 文档定位

本文不是功能宣传，而是日记与长期画像子系统的工程说明。它描述：

- 为什么拆成两个消费者；
- 原始数据如何进入各自的游标和持久化文件；
- 模型前后的确定性算法；
- 幂等、失败恢复、并发与数据清理策略；
- 已经出现过的真实故障及修复；
- 当前版本仍不保证什么；
- 后续版本应在哪些边界继续演进。

## 2. 版本历史

| 版本 | 日期 | 核心变化 |
| --- | --- | --- |
| v0.1 | 2026-07-24 | 日记端到端链路、结构化 JSONL、24 点抽样、Qwen 生成、同日续写、云端按钮 |
| v0.2 | 2026-07-27 | `source_until` 增量游标、重复拒绝、会面外观变化、长期画像账本第一版 |
| v0.3 | 2026-07-28 | 画像独立进程与独立游标、每条新 ASR 触发、双游标清理、画像检索进入日记、无内容协议、人格 Prompt 升级 |
| v0.4 | 2026-07-28 | `current_profile.json` schema v2 精简视图、角色知识层、坏邦布 Prompt v2；仅完成自动测试，实机验收顺延至 2026-07-29 |

版本号表示文档所描述的架构代次，不代表已发布的软件包版本。

## 3. 总体架构

### 3.1 共享事实源

实时感知循环把结构化信息写入：

```text
diary/events/YYYY-MM-DD.jsonl
diary/interactions/YYYY-MM-DD.jsonl
```

`events` 保存经过规则系统确认的离散事件和 E/U/I；`interactions` 保存视觉、ASR、触摸、物理、安全、决策和稳定用户身份的快照。二者都是事实源，不包含原始图片、音频或 embedding。

### 3.2 两个独立消费者

```text
                         ┌─> Profile Consumer ─> facts.jsonl ─> current_profile.json
Realtime JSONL Fact Log ─┤
                         └─> Diary Consumer ───> entries/YYYY-MM-DD.md
```

画像和日记不能共用一个消费事务：

- 画像在每次新 ASR 后自然积累，生命周期与摄像头或日记按钮无关。
- 日记由用户按需生成，消费事件、触摸、视觉变化、ASR 和已有画像。
- 两者调用模型的频率、失败语义和输出存储完全不同。

### 3.3 实时链路隔离

画像模型和日记模型都不能出现在以下同步调用栈：

```text
HTTP/WebSocket -> 视频帧 -> YOLO -> 人脸识别 -> 决策
Browser UDP -> VAD -> ASR -> audio_state
```

v0.3 中画像运行在 `profile_process_worker.py` 独立进程，`nice=10`；日记运行在网页后台线程或单独 CLI 进程。实时链路只负责追加本地 JSONL。

## 4. 数据模型

### 4.1 交互快照

画像关注字段：

```json
{
  "timestamp": 1785219002.059,
  "user": {"user_id": "user_45649779", "display_label": "known01"},
  "audio": {"asr_text": "我不喜欢巧克力。"}
}
```

日记还会使用同一快照中的：

- `vision`：人物存在、眼神、表情、手势、距离；
- `touch`：是否触摸、类型、位置、时长；
- `physical`：移动、晃动、姿态；
- `decision`：M 通道、刺激、E/U/I 原因；
- `user`：稳定身份、好感、熟悉度、外观文字档案。

### 4.2 画像事实事件

正式事实示例：

```json
{
  "schema_version": 1,
  "event_type": "fact",
  "fact_id": "fact_<sha256-prefix>",
  "subject_user_id": "user_45649779",
  "category": "dislike",
  "predicate": "dislikes",
  "object": "巧克力",
  "evidence": "我不喜欢巧克力。",
  "source_timestamp": 1785219002.059,
  "source_date": "2026-07-28",
  "confidence": 1.0,
  "sensitivity": "personal",
  "diary_usage": "when_relevant",
  "temporal_status": "ongoing"
}
```

`fact_id` 由用户、类别、谓词、对象、证据和来源时间的规范化串计算 SHA-256 前缀，因此同一输入重试不会重复追加。

### 4.3 事件溯源与物化视图

```text
facts.jsonl
  fact(A)
  fact(B)
  supersede([A])
  delete([B])
       │ replay
       v
current_profile.json
```

`facts.jsonl` 是事实源；`current_profile.json` 只是把未被 `supersede/delete` 标记的 active facts 按类别分组后的可重建视图。任何人工修正都追加新事件，不就地改写历史事实。

从 v0.4 起，`current_profile.json` 使用 schema v2 精简物化格式，不再重复 evidence、时间戳、置信度等账本字段：

```json
{
  "schema_version": 2,
  "fact_count": 3,
  "categories": {
    "dislike": ["苹果", "跑步"],
    "habit": ["周日KTV"]
  }
}
```

类别本身已表达语义时只保存对象；关系、计划等谓词承载额外含义的类别可保存为 `谓词：对象`。相同分类值在当前视图内去重，但 `fact_count` 仍表示 active fact 数；详细事实从未删除，日记相关记忆检索也仍读取 `facts.jsonl`。

### 4.4 候选事实

一次行为不足以证明习惯或性格。此类输出进入 `candidates.jsonl`，带 `not_for_diary=true`，不会参与日记检索。该设计防止“一次跑步”被永久记成“喜欢运动”。

## 5. 画像消费算法

### 5.1 文件尾读触发器

画像进程为每个日期维护内存字节 offset：

```text
read file size
if truncated: offset = 0
seek(offset)
read appended bytes
split lines
parse JSON
```

这样复杂度与新增日志量近似线性，而不是每 0.5 秒重扫整日文件。进程启动时先按持久化游标处理停机积压，再把文件 offset 置于当前末尾。

### 5.2 新 ASR 判定

ASR 状态会在后续快照中持续携带最后一句话，不能把每行都当成新发言：

```text
if asr_text == "":
    last_asr[date] = ""
elif asr_text != last_asr[date]:
    trigger(date)
    last_asr[date] = asr_text
```

持久化游标之后如果仍携带游标之前的最后一句，`profile_updater.update_date()` 会再次比较并从待处理副本中清空该文本，避免跨游标重复提取。

### 5.3 逐日事务

在进程内 `_UPDATE_LOCK` 保护下：

1. 读取某日交互。
2. 读取该日画像游标。
3. 选择 `timestamp > cursor` 的记录。
4. 清理持续携带的旧 ASR。
5. 若没有非空 ASR，不调用模型，但推进游标。
6. 若有 ASR，调用画像提取器。
7. 事实和候选成功持久化后，原子写入新游标。
8. 任一异常时不写游标；上层将日期加入重试集合。

注意：当前 `force` 参数保留在接口中，但 v0.3 的核心一致性来自“成功后写游标、失败不写游标”，不是跳过规则。

### 5.4 身份归属

ASR 与视频身份来自不同线程，ASR 落盘的那一帧可能恰好没有人体框。归属算法使用前后 8 秒窗口：

- 当前记录有确认 `user_id`：直接使用。
- 当前记录没有身份：查看邻近窗口。
- 邻近记录只出现一个确认身份：保守归属给该用户。
- 出现两个身份或完全没有身份：不归属、不形成画像。

原则是宁可少记，不能把 A 的自述写到 B 的永久画像。

### 5.5 LLM 结构化提取

模型温度为 0，要求只输出：

```json
{"facts": [...], "candidates": [...]}
```

解析时允许去除 Markdown JSON fence 或截取最外层对象。响应不可解析时，将原输出作为 assistant 消息，并追加“只输出完整 JSON”的修复指令，最多重试一次。

### 5.6 确定性验证

模型输出不是直接可信数据。落盘前检查：

- 类别必须在允许集合，健康、政治、宗教、生物特征、密码等类别直接拒绝。
- 证据必须能对应本轮该用户的真实 ASR。
- 置信度不低于 0.80。
- 否定自述不能被写成肯定计划。
- 新对象不能从旧画像复制后嫁接到无关证据。
- 关系事实按规则提升敏感度。
- `diary_usage` 和时间状态必须合法。
- `supersedes_fact_ids` 只能指向该用户当前 active facts。

若本轮含“我喜欢、我计划、我女朋友”等显式长期自述，模型却返回零个可验证事实，更新器抛错而不是推进游标，避免静默漏记。

### 5.7 延迟与顺序

v0.3 是单消费者、单日期事务、同步等待模型：

- 优点：事实写入顺序稳定，不发生多个模型响应并发覆盖物化视图。
- 缺点：一次模型调用可能耗时 50 秒以上，之后的 ASR 暂时排队。
- 影响范围：只影响画像新鲜度，不影响 ASR、YOLO、网页或日记线程。

## 6. 画像提供给日记的检索算法

日记不读取整份 `current_profile.json`。它按本轮 ASR 构造 query，并对 active facts 做保守检索：

1. `diary_usage=never` 永不返回。
2. 对规范化的谓词和对象生成中文二元字符 token。
3. 计算 token 与本轮 query 的重合量。
4. 按重合分和来源时间轻微加权排序。
5. 普通 `allowed` 事实可作为背景；`when_relevant` 需要话题相关。
6. 敏感或关系事实只有本轮再次命中人名或关系词才返回。
7. 每个用户最多返回 8 条。

提供给模型的画像不含原始证据全文和整份历史，只包含理解本轮对话所需的少量字段。

## 7. 日记数据聚合算法

### 7.1 增量边界

日记 Markdown 元数据记录：

```html
<!-- generated_at: ...; model: ...; source_until: 1785219630.465761 -->
```

再次生成同一天时，只读取 `timestamp > source_until` 的事件和交互。旧版日记没有 `source_until` 时，使用最后一个 `generated_at` 作为一次性兼容边界。

### 7.2 变化优先抽样

原始 JSONL 永久保持完整；模型输入最多选择 24 个关键快照：

1. 数据不超过 24 条时全部保留。
2. 否则先选择 12 个均匀时间锚点。
3. 再加入非空 ASR、触摸以及用户/视觉/物理/决策签名变化点。
4. 超限时优先保留 ASR 和触摸，并在变化点中继续均匀抽样。
5. 递归删除空值、`unknown/none` 和内部字段。
6. 同一句 ASR 只保留一次；已出现在当天日记正文中的原话也会移除。

其目标是在 token 预算内同时覆盖全天和关键变化，但 v0.3 已证明：稳定状态均匀锚点仍可能诱导模型编造，因此下一版需要在抽样之前增加“是否值得写”的本地门控。

### 7.3 外观变化

稳定 `appearance_description` 来自用户库文字档案；“本次比上次变了什么”来自独立 VLM 比较流程。只允许非敏感、高置信度、预定义类别的变化。日记追加时，仅保留 `current_started_at > source_until` 的新会面变化，防止同一外观变化重复出现。

### 7.4 旧日记边界

- 最近三篇更早日期的日记可作为关系连续性参考。
- 当天已有正文不再发送给模型，避免模型换词复述。
- 当天正文仅在本地用于 ASR 去重和生成后重复检测。
- 旧日记不能证明今天发生了任何事件。

## 8. 日记生成与质量控制

### 8.1 模型调用

默认使用 OpenAI 兼容接口，当前本地配置为 Qwen 32B 级模型；参数：

```text
temperature = 0.15
max_tokens = 1200
connect timeout = 5s
read timeout = 300s
```

配置优先级为环境变量高于 `diary/llm_config.json`；密钥正文独立存放在 Git 忽略文件中。

### 8.2 伊埃斯人格约束

v0.3 将角色从“使用绝区零词汇的机器人”调整为“有主观性的邦布生命”：

- 有偏爱、欲望、判断和未解决的情绪。
- 可以生气、难过、嫉妒、嘴硬、不耐烦或幸灾乐祸。
- 可有无伤大雅的坏心眼，但不能伤害、威胁或残酷。
- 不能强行正能量或客服式安慰。
- 应直接说“我不爽、我才不信、我希望”，不能用硬件状态替代情绪。
- 每篇只选择与事实匹配的一两种情绪，不做性格清单表演。

人格自由只适用于伊埃斯自己的感受，不能成为编造用户动作、环境或原话的理由。

### 8.3 无内容协议

同日追加且没有新话语、触摸、事件或外观变化时，模型被要求严格返回 `NO_APPENDABLE_CONTENT`。生成器把它解释为 `None`，只调用 `advance_diary_cursor()` 更新元数据，不追加正文。

### 8.4 重复检测

生成结果与当天已有正文比较：

- 最长公共片段用于捕获大段逐字复制。
- 字符三元组覆盖率用于捕获换词但结构和事实高度重叠的改写。
- 首稿命中问题时，把问题反馈给模型重写一次。
- 第二稿仍大段重复时硬失败，不保存、不清理日志。

### 8.5 原子保存

日记和画像物化视图均采用：

```text
同目录临时文件 -> flush -> fsync -> os.replace
```

同日正常生成使用追加片段格式；`--overwrite` 才会重写整篇。

## 9. 双游标清理协议

日记写入成功不等于原始日志可以全部删除。清理遵循：

```text
diary_cursor   = 本轮日记 source_until
profile_cursor = 画像已成功消费的时间
cleanup_cursor = min(diary_cursor, profile_cursor)
```

锁内逐行保留 `timestamp > cleanup_cursor` 的记录，然后原子替换文件；生成过程中新增的数据不会被旧清理任务覆盖。解析失败的行保留，避免清理扩大数据损失。

若日记已保存但清理失败：报告“保存成功、清理失败”，不把状态谎报成生成失败。日记游标仍能阻止下一次重复消费。

## 10. 故障案例与解决记录

### 10.1 同日日记重复

问题：第二次生成把全天数据和旧正文再次交给模型，产生换词复述。
解决：`source_until`、增量读取、旧正文不入 Prompt、ASR 去重、重复硬拒绝。
剩余：稳定快照仍可能被扩写成新的空洞段落。

### 10.2 画像依赖日记按钮

问题：不写日记就没有画像。
解决：独立画像进程、独立游标、JSONL 尾读、新 ASR 触发。
结果：摄像头持续开启时也可更新；关闭摄像头不是触发条件。

### 10.3 “等待批量”不符合需求

问题：用户要求每条 ASR 都扫描，而非离开或积累一批。
解决：每次新的非空且不同 ASR 立即触发 `update_date()`；无事实则正常跳过。
权衡：模型仍可能慢，后续 ASR 在画像进程内排队。

### 10.4 画像响应结构异常

问题：模型返回非完整 JSON，前端曾显示 `RuntimeError: 用户画像提取响应结构异常`。
解决：解析 fence/最外层对象，失败后携带原响应要求模型只重输完整 JSON；仍失败则保留游标重试。

### 10.5 画像看似不实时

问题：ASR 后一分钟才看到文件变化。
诊断：消费者立即触发，但模型调用耗时约 55 秒；期间交互日志继续增长。
决定：接受模型延迟，不加入本地正则快速写入；保证该延迟只存在于后台画像进程。

### 10.6 网页没有字幕、ASR 不灵敏

问题：网页未渲染 ASR；浏览器 WebAudio RMS 低于本机门槛。
解决：`/status` 暴露字幕状态、前端字幕 DOM、音频包诊断计数、浏览器专用 VAD/RMS/起声/最短音频参数。

### 10.7 日记人格像机器

问题：模型反复写“核心微微一震、接收信号、输入 HDD”，平淡且模板化。
解决：Prompt 增加立场、负面情绪、坏心眼和非报告式表达。
剩余：真实预览仍违背 Prompt，证明需要本地门控与输出校验，不能继续仅靠堆 Prompt。

## 11. 一致性与并发不变量

实现和后续修改必须保持：

1. 画像/日记模型绝不在视频或 ASR 同步链路运行。
2. 画像失败不推进画像游标。
3. 日记保存失败不推进日记游标、不清理日志。
4. 日记不能清理画像尚未消费的数据。
5. `facts.jsonl` 是画像事实源，`current_profile.json` 可删除后重建。
6. 候选事实不能提供给日记。
7. 敏感画像必须由本轮相关话题重新激活。
8. 用户删除/LRU 淘汰应同步删除照片、会面外观、比较缓存和画像目录。
9. 模型输出必须经过确定性验证，不能直接作为数据库写入。
10. 伊埃斯的主观情绪可以自由，外部事实必须可追溯。

## 12. 配置与运维

浏览器 ASR 可调参数：

```text
BOMBU_BROWSER_VAD_THRESHOLD=0.35
BOMBU_BROWSER_NEAR_FIELD_MIN_RMS=0.006
BOMBU_BROWSER_SPEECH_START_FRAMES=2
BOMBU_BROWSER_MIN_ASR_SECONDS=0.20
```

常用诊断：

```bash
# 查看三个主要进程
ps -eo pid,ppid,ni,stat,%cpu,%mem,cmd | \
  rg 'cloud_live_bridge|browser_audio_worker|profile_process_worker'

# 查看画像游标
cat diary/profile_consumer_state.json

# 查看某用户当前画像
python manage_user_profiles.py --show known01

# 日记输入预览，不调用模型
python generate_diary.py --date YYYY-MM-DD --dry-run

# 运行相关回归
python -m unittest test_bomb_diary.py test_profile_updater.py \
  test_user_profile.py test_appearance_memory.py
python test_face_identifier.py
python test_user_library.py
```

## 13. 当前测试基线

截至 v0.3：

| 测试组 | 数量 |
| --- | ---: |
| `test_bomb_diary.py` | 9 |
| `test_profile_updater.py` | 4 |
| `test_user_profile.py` | 9 |
| `test_appearance_memory.py` | 3 |
| `test_face_identifier.py` | 16 |
| `test_user_library.py` | 21 |
| 合计 | 62 |

## 14. v0.4 建议

### P0：本地可写性门控

在调用日记模型前生成 `meaningful_delta`：

```text
new_unique_asr
or new_touch
or new_rule_event
or new_appearance_change
or significant_state_transition
```

为假时本地直接推进游标，不调用模型。该步骤比继续增加 Prompt 更可靠。

### P0：生成后事实校验

建立输出句子到输入证据的最低限度检查，优先拦截时间戳、虚构引号、主动动作和环境光照等高频幻觉。

### P1：日记风格评测集

保存脱敏的输入与人工评级，分别评价：事实性、伊埃斯人格、情绪线、模板词密度、重复度。Prompt 或模型升级必须跑固定样本，不再只凭单次观感调整。

### P2：画像吞吐演进

若未来要求秒级画像，可考虑：

- 轻量本地分类器先判断“是否可能含长期事实”；
- 小模型完成简单偏好提取，32B 只处理复杂纠正和关系；
- 并行提取、单线程有序提交；
- 为游标引入任务 ID/完成表，而不是简单开启多个写线程。

## 15. 安全与隐私边界

- 不把图片、音频、embedding 发送给日记或画像文本模型。
- 不从外观或声音推断敏感属性。
- 不自动记录密码、账号、政治、宗教、健康、生物特征等类别。
- API Key 不写进代码、文档或 Git；配置文件只引用独立密钥文件。
- 运行时画像、照片、日记和 JSONL 属于用户数据，应保持 Git 忽略并定义后续保留/删除策略。

## 16. 2026-07-29 验证状态与计划

v0.4 的画像精简视图和坏邦布 Prompt 已通过代码级自动测试，但尚未跑真实后台模型和完整网页联调。本文中的“通过”若位于测试基线章节，仅表示确定性自动测试通过，不表示生成质量或实时性能已人工验收。

明日必须验证：摄像头持续开启时新 ASR 能生成 schema v2 精简画像；旧 11 条事实和完整 evidence 仍在 `facts.jsonl`；画像请求期间 ASR/字幕/YOLO 不降速；同一输入分别使用 32B 与 72B 生成日记并进行事实性、人格和越界检查。详细用例见 `FULL_WORK_SUMMARY_2026-07-28.md` 第 12 节。
