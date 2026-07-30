# 绝区零日记知识库与范例检索技术设计

文档版本：v0.2
代码日期：2026-07-28
模块：`diary_lore.py`、`diary_knowledge/`

## 1. 目标

该模块解决两个不同问题：

1. 日记模型需要理解伊埃斯、法厄同、邦布、空洞、新艾利都等基础世界观。
2. 仅有世界观知识仍写不出有生命感的日记，需要展示如何从结构化事实形成情绪推进。

设计目标不是让模型背诵百科，而是按当天真实互动检索少量相关背景和写作方法，同时维持事实边界。

## 2. 为什么不使用巨型 System Prompt

把大量资料固定塞入 Prompt 会导致：

- 每次生成重复消耗 token；
- 当天真实交互被背景资料稀释；
- 模型为了使用设定而编造空洞、六分街或委托；
- 资料更新、纠错和来源审计困难；
- 当前 32B 模型对长规则并不稳定服从。

因此采用轻量 RAG：固定 Prompt 只定义角色和安全规则，动态上下文只加入当前话题相关知识。

## 3. 目录与版本

```text
diary_knowledge/
├── README.md
├── lore/
│   ├── core_lore_v1.json
│   └── characters_v1.json
└── examples/
    └── diary_examples_v1.json
```

语料文件包含 `schema_version` 和 `corpus_version`。当前核心语料版本为 `2026-07-28.1`，角色层为 `2026-07-28.characters.1`，范例层为 `2026-07-28.2`，包含：

- 15 张核心世界观卡与 39 张独立角色卡，共 54 张知识卡；
- 12 个原创日记范例，其中问候、夸奖、被忽视、用户难过四类已升级为坏邦布 v2；
- 每张知识卡的来源与禁止推断；
- 每个范例的适用事实、写作动作和禁止复制项。

## 4. 知识卡 Schema

```json
{
  "id": "hollows",
  "title": "空洞：危险且会改变环境的异常区域",
  "kind": "world",
  "tags": ["空洞", "Hollow", "危险"],
  "triggers": ["空洞", "迷路", "救援"],
  "facts": ["经过摘要的稳定世界观事实"],
  "allowed_usage": ["现实事件相关时可作一次克制联想"],
  "forbidden_claims": ["不能声称今天真的进入空洞"],
  "sources": ["官方资料URL"]
}
```

### 4.1 `facts`

只保存短摘要，不保存大段官方原文。它回答“这个概念是什么”，不回答“今天发生了什么”。

### 4.2 `allowed_usage`

明确知识可如何影响日记，例如身体尺度、责任感或一次比喻。

### 4.3 `forbidden_claims`

把已知高频幻觉直接放进卡片，例如：

- 地点卡不能证明今天到了该地点；
- HDD 不能成为所有情绪的硬件替身；
- 萝卜不能泛指用户说的每句话；
- 以骸不能用于描述现实陌生人；
- 角色卡不能证明今天见到了游戏角色。

### 4.4 `sources`

来源用于维护者审计，不发送给日记模型。当前基础资料优先参考：

- [绝区零官方网站](https://zenless.hoyoverse.com/en-us/main)
- [绝区零官方 HoYoLAB 发布内容](https://www.hoyolab.com/article/30560243)
- [官方 Eous/Bangboo 活动说明](https://www.hoyolab.com/article/44929769)
- [官方版本 3.0 更新说明](https://www.hoyolab.com/article/45488578)
- [官方 PlayStation 发布 FAQ（六分街语境）](https://www.hoyolab.com/article/30525133)

`project-authored-character-design-v0.3` 表示本项目自行定义的伊埃斯人格扩展，不冒充官方事实。

## 5. 原创范例 Schema

```json
{
  "id": "being_shaken_angry",
  "title": "被晃动后的真实生气",
  "tags": ["晃动", "生气", "委屈"],
  "triggers": ["shake", "being_moved"],
  "input_facts": ["物理状态明确检测到晃动或被移动"],
  "writing_moves": ["允许不高兴", "只写被动感受"],
  "example": "原创示范文本",
  "do_not_copy": ["不能编造反击动作"]
}
```

范例全部由项目原创，不复制游戏文本。其职责是示范：

- 情绪如何因事实而变化；
- 伊埃斯如何表达偏心、嘴硬、委屈或小算盘；
- 如何不把负面情绪强行治愈；
- 什么情况下必须返回 `NO_APPENDABLE_CONTENT`。

范例中的 `<display_label>` 是占位符，不是身份事实。

## 6. 查询构建

`_meaningful_context()` 只读取已经进入日记数据的结构化字段：

```text
interaction_timeline.audio.asr_text
interaction_timeline.audio.semantic_intent
interaction_timeline.touch
interaction_timeline.physical
interaction_timeline.decision.fired_stimuli
users.event_counts
appearance_changes
relevant_profile_memories
```

不读取图片、音频、embedding 或整份用户画像。

同时产生信号集合：

```text
asr / touch / physical / event / appearance
```

完全没有这些信号时，查询被标记为 `stable_only no_new_event`。

## 7. v1 检索算法

### 7.1 评分

每张卡和范例按以下信号加权：

```text
trigger完整命中 = 12 + 长度奖励
tag完整命中     = 8 + 长度奖励
中文二元字符重合 = 每个0.8，最高12
```

低于 8 分的结果不返回；最终按分数和语料原始顺序稳定排序。

### 7.2 数量限制

```text
MAX_LORE_CARDS = 5
MAX_STYLE_EXAMPLES = 2
```

这限制了 token 消耗，也避免世界观覆盖当天事实。

### 7.3 场景资格门控

关键词相似不等于范例适用。范例进入排序前还必须满足确定性条件：

- “矛盾喜好”要求同一对象同时出现肯定和否定表达；
- “轻触”要求 `touch_detected=true`；
- “晃动生气”要求物理状态确有晃动/移动；
- “外观变化”要求 `appearance_changes` 非空；
- “没吃饭”要求真实 ASR 出现没吃/没有吃；
- “被忽视”要求明确未回应证据，稳定注视不能触发；
- “边界”要求用户明确说不要、拒绝或不想；
- “无内容”只在没有任何有意义信号时触发。

该层解决“一句不喜欢巧克力却召回矛盾范例”的误检问题。

## 8. Prompt 注入边界

`generate_diary.py` 在画像检索和外观变化收集完成后调用：

```python
data.update(diary_lore.retrieve_diary_knowledge(data))
```

加入三个字段：

```json
{
  "retrieved_lore": [],
  "retrieved_diary_examples": [],
  "retrieval_meta": {"corpus": "...", "signals": []}
}
```

发送前 `_public_lore()` 会移除 tags、triggers 和 sources，只保留模型真正需要的摘要与边界。

System Prompt 明确规定：

- 知识卡不是当天事实；
- 不能据此声明今天去了某地、见了某角色或执行委托；
- 范例只学习方法，不得复制标题、原话、人物、动作和环境；
- 适用条件不符时忽略范例；
- `forbidden_claims` 优先于文风需求。

## 9. 稳定状态保护

只有人物存在、注视、中性表情或稳定距离时：

```text
retrieved_lore = []
retrieved_diary_examples = [no_content_guard]
```

这样知识库不会反过来诱导模型把静默状态写成“空洞任务”“HDD信号”或“六分街灯光”。

注意：v0.1 仍依赖模型遵守 `NO_APPENDABLE_CONTENT`。更强的本地可写性门控仍是后续 P0。

## 10. 失败降级

知识或范例文件缺失、损坏、结构异常时，检索器返回空列表，日记主链路继续运行。知识检索是增强项，不能因为语料错误阻断日志消费。

## 11. 测试

`test_diary_lore.py` 当前覆盖 9 项：

1. 语料数量、版本和短摘要约束；
2. 返回数量限制与来源URL剥离；
3. 喜好矛盾范例的正负证据门控；
4. 稳定状态只返回无内容示例；
5. 触摸范例必须有触摸字段；
6. 本地无内容增量门控；
7. 角色语料规模、别名命中与单层关系扩展；
8. 坏邦布范例包含偏心和无害小报复，而非通用安慰；
9. Prompt 明确知识/范例不是事实。

运行：

```bash
python -m unittest test_diary_lore.py test_bomb_diary.py
```

## 12. 扩容流程

新增知识卡时：

1. 优先查官方站点、官方 HoYoLAB 或游戏内可核验资料；
2. 用自己的语言写短摘要，不复制长段文本；
3. 写明允许用途和至少一个禁止推断；
4. 增加能命中的触发词，也增加不应命中的反例测试；
5. 不把版本剧情推测写成基础事实；
6. 更新 `corpus_version`。

新增范例时：

1. 先写结构化输入事实；
2. 明确该范例的资格门控；
3. 范例必须原创；
4. 列出不能复制或不能推断的细节；
5. 用脱敏固定输入跑风格与事实性评测。

## 13. 后续版本

### v0.2：可写性门控

在调用模型前本地判断是否存在新 ASR、触摸、事件、外观变化或显著状态转换；没有则直接推进游标。

### v0.3：混合向量检索

知识卡达到数百张后，可离线预计算 BGE embedding：

```text
final_score = lexical_score + semantic_similarity * weight
```

日记进程只加载预计算矩阵或轻量检索服务，不能复用/阻塞实时 ASR 子进程。

### v0.4：人工风格评测集

建立固定输入、期望知识卡、期望范例和人工评分，分别评估事实性、人格、情绪推进、模板词密度和重复率。


## 角色知识层（characters.1）

首版新增 `lore/characters_v1.json`，包含 39 张独立角色卡，覆盖法厄同、狡兔屋、白祇重工、维多利亚家政、治安局刑侦特勤组、对空六课、卡吕冬之子、奥波勒斯小队、天琴座、反舌鸟与云岿山等主要关系簇。连同核心世界观，默认语料现有 54 张知识卡。

角色卡并非只有姓名和简介，还包含：

- 中英文别名与所属阵营；
- 适合日记理解的保守事实；
- 指向同伴、搭档、师徒等对象的关系边；
- `eous_attitude`：项目定义的伊埃斯私人态度，与官方事实分离；
- `spoiler_level`、允许用途、禁止推断和来源。

检索器默认扫描 `lore/*.json`。命中角色后，如果上下文预算尚有空位，只沿明确关系边补充一名关系人，不做无界图遍历；最终仍受最多 5 张知识卡限制。这样可以继续扩充角色数量，而不会令每次日记请求携带整本角色百科。

当前版本以稳定、低剧透人物认知为主。后续增加剧情阶段卡时，应使用更高 `spoiler_level`，并在检索入口加入用户剧情进度过滤，避免角色知识意外泄露主线转折。

## 验证状态（2026-07-28 收尾）

当前 v0.2 只完成静态检查、自动化测试和少量纯代码召回抽样，尚未完成真实日记模型的人工质量验收。特别是以下结论不能仅由单元测试推出：

- 32B 模型是否会真正采用更坏、更偏心的伊埃斯口吻；
- 角色卡是否会诱导“今天见到游戏角色”等事实幻觉；
- 角色关系扩展是否在长对话中始终保持相关；
- 54 张卡的加载与 Prompt 注入是否对完整后台时延没有可感知影响；
- 72B 是否比 32B 更稳定遵守事实边界和人格要求。

上述项目统一在 2026-07-29 使用固定输入和真实后台链路验证。验收用例与 A/B 方法见 `FULL_WORK_SUMMARY_2026-07-28.md` 第 12 节。
