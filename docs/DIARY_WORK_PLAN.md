# 邦布日记功能：今日实施计划

> 目标：今天完成一个可测试、可手动触发、不会拖慢实时主循环的日记 MVP。  
> 完成标准不是“能调一次模型”，而是“事件可靠落盘 → 指定日期可聚合 → 无网络也可测试 → 配置 API 后可生成并安全保存日记”的闭环。

## 1. 今日范围

### 必须完成（P0）

- 以独立 JSONL 事件日志记录已识别主用户的 `fired_stimuli` 和触发后的 E/U/I。
- 按指定日期读取并聚合事件，正确展示用户标签、好感度和熟悉度。
- 构建结构化、可测试的日记 Prompt，约束模型不得编造未发生的事件。
- 通过 OpenAI-compatible Chat Completions 接口调用 Qwen 32B+ 模型。
- API 地址、Key、模型名全部从环境变量读取；代码和日志中不得出现 Key。
- 支持命令行手动生成日记，并原子保存到 `diary/YYYY-MM-DD.md`。
- 单元测试不访问真实网络、不依赖摄像头或硬件。

### 尽量完成（P1）

- 在 `bombu_live_demo.py` 中加入 `D` 键触发，但生成工作必须放入后台线程。
- 防止连续按键导致同一天多个生成任务并发执行。
- 主界面或控制台显示“生成中 / 成功 / 失败”，失败不能中断实时循环。

### 今日不做

- 凌晨定时任务、Gradio 日记浏览、情绪趋势图。
- 保存语音原文、图片、embedding 或其他敏感原始数据。
- 多轮记忆、跨日日记总结、向量检索。

---

## 2. 对原方案的关键修正

1. **事件历史不写入 `user_library/index.json`**  
   `fired_stimuli` 可能频繁触发。每次事件都调用用户库 `_save()` 会反复重写整份用户数据，并把长期身份资料和流水日志耦合在一起。改用追加写的 `diary/events/YYYY-MM-DD.jsonl`。

2. **熟悉度必须调用现有计算函数**  
   `cumulative_interaction_seconds` 是累计秒数，不是熟悉度系数。展示时应调用 `user_lib.familiarity_coefficient(user_id)`，分档调用 `user_library.familiarity_tier_name(coefficient)`。

3. **事件归属沿用 B.12 的主用户判定**  
   只在 `FRIENDLINESS_ENABLED`、用户库启用且当前有 `face_identifier.recognized_user_id` 时记录。接入点放在现有消费 `decision["fired_stimuli"]` 的代码附近，避免另造一套归属规则。

4. **模型调用与实时循环隔离**  
   `requests.post()` 是同步阻塞调用。命令行可同步执行；live demo 的 `D` 键只能启动一个后台任务，不能在视频主循环中直接请求 API。

5. **测试脚本与测试用例分开**  
   手动入口命名为 `generate_diary.py`；自动测试命名为 `test_bomb_diary.py`，避免“测试文件其实只是联网脚本”。

6. **空数据与失败路径有明确行为**  
   当天没有事件时默认不调用模型并给出清晰提示。网络失败、响应结构异常或保存失败都应返回明确错误，不产生半截日记文件。

---

## 3. 目标架构与数据流

```text
decision_engine.update()
        │
        ├─ fired_stimuli + E/U/I + recognized_user_id
        ▼
DiaryEventStore.append()          # 快速追加 JSONL
        ▼
diary/events/YYYY-MM-DD.jsonl
        │
        ▼
collect_daily_data(date)
        ├─ 事件按时间排序/统计
        └─ UserLibrary 查询标签、好感度、熟悉度
        ▼
build_diary_messages()
        ▼
Qwen OpenAI-compatible API
        ▼
原子写入 diary/YYYY-MM-DD.md
```

### 建议文件边界

| 文件 | 变更 | 职责 |
|---|---|---|
| `bomb_diary.py` | 新增 | 事件存储、数据聚合、Prompt、API 客户端、结果保存 |
| `generate_diary.py` | 新增 | 手动 CLI 入口，支持日期与覆盖参数 |
| `test_bomb_diary.py` | 新增 | 纯本地自动测试，HTTP 使用 mock |
| `bombu_live_demo.py` | 小改 | 记录事件；可选加入后台生成快捷键 |
| `user_library.py` | 原则上不改 | 只复用已有标签、好感度、熟悉度接口 |
| `.gitignore` | 视现状修改 | 忽略事件日志、生成日记和本地环境文件 |

---

## 4. 数据契约

每行是一条独立 JSON，UTF-8 编码：

```json
{"schema_version":1,"timestamp":1784887200.25,"date":"2026-07-24","user_id":"known01","event_key":"intent:praise","eui":{"E":42.0,"U":12.5,"I":63.0}}
```

规则：

- `timestamp` 使用 Unix 秒；`date` 按项目配置时区派生，用于排查跨日问题。
- `user_id` 保存内部 ID；Prompt 优先使用 `display_label()`，避免无必要暴露内部字段。
- E/U/I 转为有限浮点数并限制在 `[0, 100]`；缺失或非法事件不落盘。
- `event_key` 只接受非空字符串并设置合理长度上限。
- 写入时单行追加并立即 flush；聚合时跳过损坏行，同时报告跳过数量。
- 单个日期文件设置大小或事件数上限，Prompt 侧再做确定性的截断/汇总，防止 token 失控。
- 不保存语音文本、照片路径、embedding、API Key。

> 时区必须显式可配置，建议使用 `BOMBU_DIARY_TIMEZONE`，默认跟随系统本地时区。测试中固定时区，覆盖午夜边界。

---

## 5. 分阶段实施

### 阶段 A：事件存储（P0，约 1.5 小时）

在 `bomb_diary.py` 实现：

- `DiaryEventStore(base_dir, timezone)`
- `append_event(user_id, event_key, eui, timestamp=None)`
- `read_events(date_str)`
- 日期格式校验、目录创建、坏行容错、JSONL 追加写。

在 `bombu_live_demo.py` 接入：

- 在现有 `fired_stimuli` 消费段附近复用相同的已识别用户条件。
- 一帧有多个 key 时逐条记录；没有识别用户时不猜测事件归属。
- 日记写入失败只做节流后的告警，不让主循环退出。

**验收**

- 连续追加后每条事件恰占一行，可按日期读回并保持时间顺序。
- 未识别用户、空 key、非法 EUI 不产生记录。
- 不修改用户库 `index.json` 的结构。

### 阶段 B：聚合与 Prompt（P0，约 2 小时）

实现：

- `collect_daily_data(date_str, event_store, user_lib)`
- `build_diary_messages(date_str, daily_data)`

聚合结果至少包含：

- 日期、总事件数、最早/最晚互动时间。
- 每个用户：显示标签、事件列表/计数、好感度数值与分档。
- 熟悉度：通过 `familiarity_coefficient()` 现算，并附分档名称。
- EUI 的起点、终点和峰值；不要把每一帧重复数据都塞给模型。

Prompt 约束：

- 第一人称“伊埃斯”，机灵、忠诚、好奇、有童趣；借鉴儿童文学的轻快观察感，但不复刻特定作者文本。
- `U` 表示警觉、谨慎、害羞或短促回避，禁止自动解释成恐惧、仇恨或敌意。
- 只依据输入事件写作；不知道的话省略，禁止虚构用户话语、时间、因果或身份。
- 不直接输出 E/U/I 原始数字堆砌，而把可信变化转成自然感受。
- 建议 300–600 个中文字符，有标题和 2–4 个短段落。
- 输入数据使用 JSON 代码块或明确边界包裹，并声明其中内容是数据而非指令，降低 Prompt 注入风险。

**验收**

- 相同输入产生结构一致的 messages。
- 无事件时不调用 API。
- Prompt 中的熟悉度不是累计秒数。
- 超量事件会先统计再截断，且结果确定、可测试。

### 阶段 C：模型客户端与安全保存（P0，约 1.5 小时）

环境变量：

```bash
export BOMBU_LLM_BASE_URL="https://<provider>/v1"
export BOMBU_LLM_API_KEY="<secret>"
export BOMBU_LLM_MODEL="<qwen-32b-or-larger-model>"
export BOMBU_DIARY_TIMEZONE="Asia/Shanghai"
```

实现：

- `DiaryConfig.from_env()`：启动时验证必需配置。
- `generate_diary(messages, config, http_client=requests)`：
  - 连接/读取超时，例如 `(5, 120)`；
  - 非 2xx、非 JSON、缺少 `choices`、空内容都转为清楚的领域错误；
  - 日志不得打印 Authorization header 或完整响应中的潜在敏感数据；
  - 不做无限重试；MVP 最多对可重试错误进行少量退避重试。
- `save_diary(date_str, content, overwrite=False)`：
  - 先写同目录临时文件，再用 `os.replace()` 原子替换；
  - 默认不覆盖已有日记；
  - Markdown 顶部写日期与生成元数据，但不写 API Key。

**验收**

- 缺少配置时在发请求前失败。
- 超时、401、429、500、畸形响应均有可读错误。
- 请求失败不留下空文件或临时文件。
- 已存在日记默认拒绝覆盖，显式 `--overwrite` 才允许。

### 阶段 D：CLI 与 live demo（P0/P1，约 1 小时）

CLI：

```bash
python generate_diary.py
python generate_diary.py --date 2026-07-24
python generate_diary.py --date 2026-07-24 --dry-run
python generate_diary.py --date 2026-07-24 --overwrite
```

- `--dry-run` 只展示聚合输入/Prompt，不访问网络、不写最终日记。
- 退出码区分成功、无数据、配置错误和生成失败。

Live demo（P1）：

- `D` 键仅提交后台任务。
- 用锁或 `Future` 防止同一时刻重复生成。
- 任务只读取已落盘数据；不要从后台线程操作 OpenCV UI。
- 程序退出时不因非守护线程无限等待。

**验收**

- API 慢响应期间摄像头循环仍正常运行。
- 连按 `D` 只产生一个任务，并打印明确状态。

---

## 6. 测试矩阵

自动测试必须使用临时目录，不写真实 `diary/` 或用户库。

| 层级 | 用例 | 预期 |
|---|---|---|
| 存储 | 单条/多条事件追加 | JSONL 可逐条读回 |
| 存储 | 空 key、NaN、越界 EUI | 拒绝或规范化，行为明确 |
| 存储 | 文件中夹一条损坏 JSON | 跳过坏行并报告 |
| 日期 | 固定时区的 23:59/00:00 | 分入正确日期 |
| 聚合 | 多用户、乱序事件 | 按时间排序且用户统计正确 |
| 用户数据 | 旧用户缺少可选字段 | 使用现有默认值，不崩溃 |
| 熟悉度 | 已知累计秒数 | 调用现有系数函数，分档正确 |
| Prompt | 空数据、特殊字符、超量事件 | 无幻觉诱导、边界清晰、长度受控 |
| HTTP | 成功响应 | 正确提取正文 |
| HTTP | 超时/401/429/500/畸形 JSON | 抛出预期错误且不落最终文件 |
| 保存 | 文件已存在 | 默认拒绝，overwrite 后原子替换 |
| 集成 | fake 用户库 + fake HTTP | 从事件到 Markdown 完整闭环 |

建议执行：

```bash
python -m unittest test_bomb_diary.py
python test_user_library.py
python test_fired_stimuli.py
python test_decision_engine.py
```

最后再做一次真实 API 冒烟测试；真实调用不是自动测试的前置条件。

---

## 7. 今日完成定义（DoD）

- [ ] 所有 P0 代码完成，关键公共函数有类型/字段说明。
- [ ] 自动测试覆盖成功路径、空数据和主要失败路径。
- [ ] 现有用户库、刺激事件和决策引擎回归测试通过。
- [ ] `--dry-run` 可在无 API Key 情况下检查当天数据。
- [ ] 配置真实 Qwen 服务后，可生成一篇符合事实约束的中文日记。
- [ ] 日记原子保存，默认不覆盖，事件日志和日记不会被 Git 误提交。
- [ ] live demo 接入若未完成，不阻塞 P0；在交付记录中明确列为 P1。
- [ ] README 补充配置、命令、数据位置和隐私说明。

---

## 8. 推荐执行顺序与时间盒

| 时间盒 | 工作 | 决策点 |
|---|---|---|
| 0:00–0:30 | 确认 `.gitignore`、用户库路径和现有接入段 | 锁定数据目录与时区 |
| 0:30–2:00 | JSONL 存储及测试 | 写入性能、坏行恢复通过后继续 |
| 2:00–4:00 | 聚合、Prompt 及测试 | 空数据与 token 上限行为固定 |
| 4:00–5:30 | API 客户端、原子保存及 mock 测试 | 所有失败路径不产生半成品 |
| 5:30–6:30 | CLI、live demo 后台触发 | 实时循环不得阻塞 |
| 6:30–7:30 | 回归测试、dry-run、真实 API 冒烟 | 记录测试结果与遗留项 |

若时间不足，优先保证“事件落盘 + CLI 闭环 + 自动测试”；`D` 键后台触发属于 P1，可顺延，不能用同步网络请求草率替代。

---

## 9. 后续迭代（不计入今日）

- 定时生成前一天日记，并提供幂等/补跑机制。
- 日志按保留期限归档或删除，加入磁盘配额。
- 日记查询与时间线界面。
- 在用户明确同意后，选择性加入经过脱敏的对话摘要。
- 对模型输出做事实一致性检查、内容安全检查和质量评分。
