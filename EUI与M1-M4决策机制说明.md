# EUI 与 M1-M4 决策机制说明

> 对应代码：`decision_engine.py`（输入来自线路B `line_b_dev.py`、线路C `line_c_dev.py`、线路D `line_d_dev.py`）
> 本文档基于当前代码实现整理，涉及数值的地方均已标注"占位/未实测校准"。
>
> **2026-07更新**：EUIEngine（第3节）已重构，替换了旧版"base+excess"机制，改为
> "氛围层(ambient)+事件层(impulse，刺激-习惯化-饱和模型)"，详见下文。M1-M4判定
> （第4节）、M4空闲随机子状态（第5节）、ActionSelector（第6节）、32种动作编码
> （第7节）均未改动。旧版EUIEngine完整实现备份在 `decision_engine_legacy.py`。

## 1. 整体定位

`RuleBasedDecisionEngine` 是一个不依赖大模型、纯规则的动作决策引擎，输入线路B(视觉)、线路C(听觉+语义)、线路D(触觉/姿态)给出的状态，输出一个最终动作编码（如 `M2U0I1E1`）和对应中文动作名。

整体分三层：

1. **EUIEngine**：把各路输入信号汇总成 E(情绪)/U(不安)/I(兴趣) 三个连续数值，再离散化成0/1的bit。
2. **MResolver**：判断当前应该走哪一个行为通道（M1-M4，以及两个不参与EUI的特殊通道 SAFETY_OVERRIDE / COMMAND_STOP）。
3. **ActionSelector**：把 M + EUI位 拼成最终32选1的动作编码，并处理"切换防抖+循环边界保护+优先级打断"。

每次线路B/C/D数据更新，调用一次 `RuleBasedDecisionEngine.update()`，内部各层自己处理各自的节奏，调用方不需要关心细节。

## 2. 数据流总览

```
vision_state(线路B) ─┐
audio_state(线路C)  ─┼─→ EUIEngine.update() ─→ E/U/I数值 + E_bit/U_bit/I_bit
physical_state(线路D)┘         ↑
events(一次性事件信号) ─────────┘

vision_state / audio_state / touch_state / safety_state / physical_state / events
        └─────────────────→ MResolver.resolve() ─→ M (M1~M4 / SAFETY_OVERRIDE / COMMAND_STOP)

M + EUI位 → build_action_code() → natural_code(如"M4U0I0E1")
natural_code → M4IdleCycler.update() → final_code(M4期间会被随机子状态覆盖)
final_code → ActionSelector.update() → 最终动作编码 + 动作名 + 已播时长
```

## 3. EUI 三层数值机制（2026-07重构版）

> 旧版是"base(慢速氛围追赶) + excess(事件瞬时跳变，按调用次数固定比例回落)"，
> 存在两个问题：①衰减/追赶速度绑定在主循环调用频率上，不是绑定在真实时间上；
> ②事件跳变是"每次触发固定加一个数"，同类刺激反复触发会无限叠加，没有饱和上限。
> 新版把这两层重新设计为"氛围层(ambient) + 事件层(impulse)"，见下文。旧版实现见
> `decision_engine_legacy.py`。

E/U/I 三个维度结构完全对称，各自独立维护，互不共享参数。每个维度的最终值：

```
最终值 = ambient分量 + impulse分量
```

（2026-07更新：以前U维度还有一个独立的`U_shake_bonus`分量，专门处理"剧烈晃动"；
现在归并进了impulse分量，见3.2节末尾"剧烈晃动"的说明，公式统一成上面这一行。）

### 3.1 ambient 分量：慢速氛围追赶（持续/状态型信号）

代表"整体氛围"。2026-07重构：以前是"所有持续型信号先加总成一个target，E/U/I各自
只用一份共享的半衰期整体追一个值"；现在改成**每个信号自己独立维护一份状态，各自
朝自己的目标追赶**（`EUIEngine._update_ambient_signal_states()`），信号成立时目标是
它自己的贡献量，不成立时目标是0，最终 `E_ambient = E_BASELINE + 所有信号状态之和`
（U/I同理）。这样每个信号"回基线"的速度可以互相独立设置，不再共用同一个数。

追赶速度仍然用**基于真实经过时间(dt)的半衰期**表示（`_pursue_half_life()`），不是
"每次调用衰减固定比例"——不管主循环调用得多快/多慢，同一份半衰期参数下，"差距缩小
一半需要多久"是恒定的。上升方向每个维度仍然只有一份共享半衰期：

| 维度 | 上升半衰期 | 下降半衰期(默认，无单独覆盖时) |
|---|---|---|
| E | `E_AMBIENT_RISE_HALF_LIFE_SECONDS`=6.0s | `E_AMBIENT_FALL_HALF_LIFE_SECONDS`=20.0s |
| U | `U_AMBIENT_RISE_HALF_LIFE_SECONDS`=5.0s | `U_AMBIENT_FALL_HALF_LIFE_SECONDS`=24.0s |
| I | `I_AMBIENT_RISE_HALF_LIFE_SECONDS`=6.0s | `I_AMBIENT_FALL_HALF_LIFE_SECONDS`=32.0s |

（2026-07再次更新：I的下降半衰期在上一轮翻倍(8→16)的基础上又翻倍到32.0s，
I回落到基线的速度变成更慢。注意这只影响**氛围层**驱动的I上升——`primary_user_detected`/
`distance_trend=="approaching"`/持续被抱着这3个信号（"持续被晃着"这个氛围信号
已删除，见下文）；`keyword`/8个`intent:*`/`physical_edge:*`这些**事件层**驱动的
I上升，回落速度由各自的`STIMULUS_RECOVERY_HALF_LIFE_SECONDS`(或
`STIMULUS_RECOVERY_HALF_LIFE_OVERRIDES`)决定，且是按刺激类型整体覆盖、不区分
E/U/I，这次没有一并调整。）

下降方向(回落到0/基线)可以按信号名在 `AMBIENT_FALL_HALF_LIFE_OVERRIDES` 里单独覆盖，
不写的信号沿用上表对应维度的默认下降半衰期。比如只想让"一直不看机器人"这个信号的
U回落得比别的信号快，只需要：

```python
AMBIENT_FALL_HALF_LIFE_OVERRIDES = {"no_eye_contact>=10s": 3.0}
```

其余信号（`primary_user_detected`、`distance_trend=approaching`、
`distance_level=too_close`、`cover_camera`、`being_carried(持续)`）都可以用同样的
方式，按`_ambient_contributions()`里用的信号标签单独加一条覆盖，互不影响。现在这个
表默认是空的，所有信号都用统一的默认下降半衰期，行为跟重构前完全一致。

每个信号自己的目标贡献值，由 `_ambient_contributions()` 在基准值 `E_BASELINE=36`、
`U_BASELINE=15`、`I_BASELINE=40` 之上按下面几类**持续型/状态型**信号判断（离散/
一次性信号已经移到3.2的事件层，不在这里）：

**I（兴趣）target 贡献：**
- 检测到主要用户(`primary_user_detected`) → `AMBIENT_I_PRIMARY_USER`=+5（2026-07：
  先是从+20调到+5，之后一度整个去掉，这次又加回来，幅度仍是+5）
- 有眼神接触(`eye_contact`)：仍然**不贡献任何EUI**，纯感知信号，只驱动M判定
  （`MResolver`用它判断M1/M2）。
- 用户正在靠近(`distance_trend=="approaching"`) → `AMBIENT_I_APPROACHING`=+10

**U（不安）target 贡献：**
- 距离过近(`distance_level=="too_close"`) → `AMBIENT_U_TOO_CLOSE`=+25
- 没有人在场：不产生任何贡献，U保持在静息基线，不会比基线更低（独处不代表更放松，只是没有额外的社交压力，不该主动往下拉）
- 摄像头被遮挡且持续成立(`gesture=="cover_camera"`) → `COVER_CAMERA_U_TARGET_BUMP`=+30
- 2026-07新增：主用户在场但一直不看机器人（`eye_contact`持续为False）超过
  `NO_EYE_CONTACT_MIN_SECONDS`=10秒 → `AMBIENT_U_NO_EYE_CONTACT`=+15（2026-07从+30
  调低到+15；判定为"被冷落"，
  只要中途有一帧眼神接触，计时立即清零重新开始；见`EUIEngine._update_no_eye_contact_timer()`）

**持续处于 being_carried 状态的氛围贡献**（不含刚发生那一下的冲击感，那部分在3.2）：

| physical_state | I增量 |
|---|---|
| being_carried（持续） | `AMBIENT_I_BEING_CARRIED_HOLD`=+4 |

（2026-07更新：being_carried不再影响U，只保留I的贡献；"shaking（持续）"这一行
整体删除——"持续被晃着"不再作为氛围信号存在，剧烈晃动改成事件层的`shaking_intense`，
见3.2节末尾说明。）

所有 target 最后各自 clamp 到 [0,100]。

### 3.2 impulse 分量："刺激-习惯化-饱和"模型（离散/边沿触发型信号）

代表巨响、关键词、手势、语义意图、情绪变化、刚被抱起/晃动、触觉等**一次性/边沿触发**的刺激。
设计目标（对应用户反馈的"变化节奏"诉求）：

1. 刺激第一次出现，给一个**明显的瞬间跳变**。
2. **同一类型**的刺激在还没恢复之前反复触发，**每次跳变幅度依次递减**。
3. 递减**有一个严格的饱和上限（ceiling）**：不管同类刺激触发多少次，这一类刺激对
   E/U/I的贡献都不会越过它自己的ceiling；不同类型的刺激各自独立饱和，互不挤占额度
   （比如连续听到巨响导致U饱和，不影响关键词刺激仍能给I一个满幅度跳变）。
4. 刺激停止后，饱和状态按**真实经过时间**指数衰减，恢复到接近0之后再触发，又能拿到
   接近满幅度的响应；恢复速度同样不受主循环调用频率影响。

**实现方式**：每种刺激类型维护一个"已消耗额度" `s_c`（初始0），触发时：

```
s_c = s_c + (ceiling - s_c) × EVENT_STIMULUS_STEP_RATIO
```

`EVENT_STIMULUS_STEP_RATIO`=0.6，即每次触发朝ceiling"迈出"当前剩余差距的60%——第一次
触发就能跳到ceiling的60%，第二次（还没恢复时）再跳剩余40%里的60%，依次递减但严格不会
越过ceiling。不触发时，`s_c` 按半衰期 `STIMULUS_RECOVERY_HALF_LIFE_SECONDS`=40.0秒（`loud_noise`/`keyword`覆盖为24秒；`intent:teasing`/`gesture:thumbs_down`2026-07新增覆盖为200.0秒——默认值的5倍，减慢这两个刺激带来的U上升回落速度；均见 `STIMULUS_RECOVERY_HALF_LIFE_OVERRIDES`）朝0衰减。所有刺激类型的 `s_c` 直接相加，就是 impulse 层这一刻对E/U/I的总贡献。

（注意：这个半衰期是按刺激类型整体覆盖的，不区分E/U/I——`intent:teasing`的E本来就是0，
不受影响；`gesture:thumbs_down`的E(-16)/I(-10)会跟着U一起变慢，不是只有U单独减慢。）

**各刺激类型的ceiling表**（`STIMULUS_CEILINGS`，格式为(E,U,I)，均为占位版本，未实测校准，
幅度分3档：`CEILING_STRONG`=30 / `CEILING_MEDIUM`=18 / `CEILING_WEAK`=10，供统一口径参考）：

| 刺激类型 | 触发条件 | E | U | I |
|---|---|---:|---:|---:|
| `loud_noise` | events.loud_noise | 0 | +30 | 0 |
| `keyword` | events.keyword_just_detected（若同时`semantic_intent=="teasing"`则不触发，见下方说明） | 0 | 0 | +18 |
| `gesture:thumbs_up` | hand_gesture刚变成thumbs_up | +15 | -5 | 0 |
| `gesture:victory` | 刚变成victory | +15 | -5 | 0 |
| `gesture:love_you` | 刚变成love_you | +15 | -5 | 0 |
| `gesture:thumbs_down` | 刚变成thumbs_down | -16 | +40 | -10 |
| `gesture:open_palm` | 刚变成open_palm（原挥手/伸手信号的继任者） | +15 | -5 | 0 |
| `intent:greeting` | semantic_intent刚变成greeting | 0 | 0 | +14 |
| `intent:praise` | 刚变成praise | +20 | -10 | +30 |
| `intent:question` | 刚变成question（2026-07更新：不再引起任何EUI变化，原I+12） | 0 | 0 | 0 |
| `intent:comfort_seeking` | 刚变成comfort_seeking | -8 | 0 | +20 |
| `intent:emotional_disclosure` | 刚变成emotional_disclosure | 0 | 0 | +14 |
| `intent:touch_affection` | 刚变成touch_affection | +16 | -14 | +22 |
| `intent:teasing` | 刚变成teasing | 0 | +50 | -30 |
| `intent:goodbye` | 刚变成goodbye | 0 | 0 | -20 |
| `emotion:speech:happy` / `surprise` | speech_emotion刚变化 | +22 | 0 | 0 |
| `emotion:speech:sad` | 同上 | -16 | 0 | 0 |
| `emotion:speech:angry` | 同上 | +16 | +22 | 0 |
| `emotion:speech:fear` / `disgust` | 同上 | 0 | +28 | 0 |
| `emotion:face:happy`/`surprise`/`sad`/`fear`/`disgust` | face_emotion刚变化，同上5类分别对应 | 同speech | 同speech | 同speech |
| `emotion:face:angry` | face_emotion刚变成angry（2026-07更新：不再跟speech:angry对齐，原来是+16/+22/0） | 0 | +20 | 0 |
| `physical_edge:being_carried` | physical_state刚变成being_carried | +8 | 0 | +10 |
| `physical_edge:shaking` | physical_state刚变成shaking | 0 | 0 | +10 |
| `shaking_intense` | shake_intensity_active滑窗比例超过阈值期间每帧重触发 | -20 | +80 | -20 |
| `touch` | touch_state.touch_detected刚变成True（不区分head/hand/belly哪个部位、tap/pat/hold哪种模式，统一算一次） | +20 | -10 | +5 |

**2026-07新增：keyword与teasing的互斥处理**——如果ASR识别出的这句话`semantic_intent`
被分类成`teasing`（调侃/戏弄），同一句话里即使还命中了`keyword_just_detected`，
`keyword`这个刺激类型也不会触发，只有`intent:teasing`生效。原因是这两个信号经常
同时出现在同一句"调侃+关键词"的话里（比如带唤醒词的调侃），如果都触发会对同一句话
重复计两次分，语义上也说不通——用户一句话的"性质"已经被`intent:teasing`定性了，
`keyword`本身不该再叠加额外的、方向不明确的贡献。见`EUIEngine.update()`里
`keyword_just_detected`判断处新增的`audio_state.get("semantic_intent") != "teasing"`条件。

（`command`/`command_stop` 不走这里，直接影响M层；`environmental_play`/`unknown`
不产生贡献；`fist`/`pointing_up`手型、`fall_detected`同样不参与EUI计算，原因同旧版）

**2026-07更新：`thumbs_up`/`victory`/`love_you`/`open_palm`这4个手势不再影响I**
（原来分别是+16/+16/+28/+22，现在都改成0），只保留各自的E/U效果；`thumbs_down`
的I(-10)不受影响。

**2026-07更新：`physical_edge:being_carried`不再影响U**（原+14→0），只保留E(+8)/I
（原I+14调低到+10）；`physical_edge:shaking`不再影响E/U（原+14/+26→0/0），只保留I
（原+20调低到+10）。"持续剧烈晃动"这个更强烈的信号改走新增的`shaking_intense`
（见下方3.3节），不再跟"刚开始晃动"这个edge信号混在一起。

**边沿检测方式**：手势(`hand_gesture`)、语义意图(`semantic_intent`)、语音/表情情绪
(`speech_emotion`/`face_emotion`)、物理状态(`physical_state`) 各自独立记录"上一帧的值"，
只在值发生变化（切到一个新标签，含从其他标签切回同一个值）的那一刻触发一次，同一个值
持续多帧不会重复触发——避免上游识别结果在平滑窗口内连续输出同一标签时被当成好几次
独立刺激反复叠加。

### 3.3 剧烈晃动比例检测：2026-07归并进事件层

以前这是U维度独有的第三个分量`U_shake_bonus`，跟ambient/impulse并行独立，最终
`U = U_ambient + U_impulse + U_shake_bonus`。2026-07重构：判定为"正在被剧烈晃动"
期间，改成每帧反复触发事件层的`shaking_intense`刺激（见3.2节ceiling表：
E-20/U+80/I-20），不再单独维护一个分量，`U`回到`U = U_ambient + U_impulse`
这一条统一公式。

**检测方式（比例版，未改动）：**
维护一个 `SHAKING_RATIO_WINDOW_SECONDS`=2秒的滑动窗口，每次 `EUIEngine.update()` 被调用算一"拍"，取线路D `ShakeDetector` 暴露的 `shake_intensity_active`（陀螺仪幅值当前是否超过晃动阈值的连续状态，不受触发冷却门限影响）作为这一拍是否命中"shaking"。窗口内"命中拍数 / 总拍数"算出晃动比例，超过 `SHAKING_RATIO_THRESHOLD`（当前=0.6）判定为"正在被剧烈晃动"。

> 为什么不用触发次数/电平标签：晃动检测本身有冷却时间（`SHAKE_COOLDOWN_SECONDS`=0.3秒），持续摇晃时触发频率最快也只有约3.3Hz，而主循环轮询是几十Hz，两者数量级不匹配，用触发次数算占比永远冲不到阈值。`shake_intensity_active` 是幅值本身是否超阈值的连续状态，真实持续摇晃时会一直保持True，能如实反映占比。

**归并后的收敛/回落方式：**
判定为剧烈晃动的每一帧，都调用一次`EUIEngine._fire_stimulus("shaking_intense")`——跟其他事件刺激用的是完全同一套"刺激-习惯化-饱和"机制（`s_c += (ceiling - s_c) * EVENT_STIMULUS_STEP_RATIO`），持续满足条件时反复触发，实测约1-2秒内就收敛到接近ceiling附近（跟原来`SHAKING_BONUS_RISE_HALF_LIFE_SECONDS`=0.3秒的"快升"效果接近，但机制上统一成了跟其他事件一致的收敛曲线，不再是单独的半衰期追赶）。晃动停止后，`shaking_intense`按`STIMULUS_RECOVERY_HALF_LIFE_OVERRIDES`里单独设置的15秒半衰期朝0衰减（60秒/4个半衰期后剩余约6%，回到接近静息水平大约要1分钟左右，效果上与原`SHAKING_BONUS_FALL_HALF_LIFE_SECONDS`=15秒一致）。

衰减基于真实经过时间（`now`的差值），不是按调用次数，因此不会受主循环帧率影响。

触发时U大致落在 15~35(ambient) + 55(bonus) ≈ 70~90，符合"上限到80左右"的预期（具体仍需接真实IMU数据实测校准）。

### 3.4 离散化：双阈值迟滞

E/U/I 最终连续值各自用双阈值迟滞离散化成0/1bit，避免数值在阈值附近来回抖动导致bit跟着抖（`_to_bit()`）：

| 维度 | 上阈值(0→1) | 下阈值(1→0) |
|---|---|---|
| E | `E_HYSTERESIS_UP`=38 | `E_HYSTERESIS_DOWN`=36.5 |
| U | `U_HYSTERESIS_UP`=40 | `U_HYSTERESIS_DOWN`=35 |
| I | `I_HYSTERESIS_UP`=55 | `I_HYSTERESIS_DOWN`=45 |

E/U 阈值明显低于I，是历史遗留的起点值（当时 `primary_user_detected` 单独贡献+20，
I的target天花板明显高于E/U）。这个历史理由这次没有完全恢复：`primary_user_detected`
现在重新贡献I（见3.1节），但幅度是+5而不是当年的+20，氛围层单独能推动I的加起来是
`primary_user_detected`(+5) + `distance_trend=="approaching"`(+10) = target到55，
刚好卡在55的上阈值边缘，仍然大概率需要再叠加事件层（`intent:*`/`emotion:*`等一次性
刺激）才容易稳定触发I_bit。阈值本身这次没有跟着重新校准，仍是未实测的占位值，如果
发现I_bit变得太难/太容易触发，应该优先检查这里。

### 3.5 调试可视化：EUI变化原因

`EUIEngine.update()` 每次都会额外返回两个只读字段，供调试/可视化展示用，不影响任何
内部状态：

- `reasons`（`RuleBasedDecisionEngine.update()`里对应 `eui_reasons`）：一份"当前正在
  影响EUI"的原因列表，按对E/U/I的总影响力（|E|+|U|+|I|）从大到小排序，不区分维度，
  见 `EUIEngine._build_reasons()`。
- `reasons_by_dimension`（对应 `eui_reasons_by_dimension`）：把同一份数据按E/U/I拆开，
  每个维度分别给出"氛围"来源列表和"事件"来源列表，见 `EUIEngine._build_reasons_by_dimension()`。
  `bombu_live_demo.py` 左上角的调试面板用的是这个字段，E/U/I各占两行，固定6行：

  ```
  E 氛围: (无)
  E 事件: emotion:face:happy+13(余59%), gesture:thumbs_up+9(余59%)
  U 氛围: no_eye_contact>=10s 已停止，还需回落5.3
  U 事件: gesture:thumbs_up-5(余59%)
  I 氛围: primary_user_detected+5
  I 事件: gesture:thumbs_up+9(余59%)
  ```

  （上面U氛围这一行是"用户之前一直不看机器人超过10秒触发了`no_eye_contact>=10s`，
  U被推高了一段，然后用户刚恢复眼神接触，这个信号已经不再active"那一刻的例子：
  条件本身已经不成立了，所以不会出现在"当前成立的条件"里，但它自己的状态值还没
  按半衰期衰减到0，所以单独展示成"已停止，还需回落N"，而不是"(无)"。这条提示是
  按信号分别给的（见`_ambient_gap_entries()`），不是整个维度笼统一个数——如果同时
  还有别的氛围信号处于同样的"已停止但还没退干净"状态，会各自出现一行。）

两类来源的含义和数值口径：

- **氛围行**：当前成立的持续型信号(跟3.1节判断逻辑`_ambient_contributions()`是
  同一份，不会出现"面板显示"和"实际算出来的目标"对不上)，数值是这一帧这个信号
  对该维度目标的贡献量。剧烈晃动比例检测（3.3节`shaking_intense`）2026-07起归并
  进了事件层，不再单独出现在氛围行里，会跟其他事件刺激一样出现在下面的事件行中。

  **氛围行还可能包含"signal_key 已停止，还需回落/上升N"**（`_ambient_gap_entries()`），
  专门覆盖"某个氛围信号自己已经不成立了(它自己的目标已经变回0)，但它自己的状态值
  还没衰减完"的情况——2026-07重构后每个氛围信号独立维护自己的状态、可以有各自不同
  的回落速度（`AMBIENT_FALL_HALF_LIFE_OVERRIDES`），这条提示因此也按信号分别给，
  避免"面板里条件消失了但数值还在变"却看不出是哪个信号的困惑。残留值小于0.3时
  不显示（视为已追平）。
  **需要特别说明的是：氛围行不是"条件一成立就瞬间把这个数值加到E/U/I上"**——它只是
  这一帧target的贡献量，target本身确实是条件成立那一刻就瞬间改变的，但EUIEngine
  实际展示的E/U/I数值并不会瞬间跳到新target，而是按 `_pursue_half_life()`
  的半衰期慢慢追上去（见3.1节的追赶半衰期表）。真正会"瞬间跳变"的是下面的事件行。
- **事件行**：还没衰减到可忽略的刺激类型（3.2节"刺激-习惯化-饱和"模型），数值是
  这个刺激类型当前对这个维度的贡献量（`s_c`），**"余NN%"是这个数值相对该刺激类型
  在这个维度上的ceiling的百分比**——也就是"这次触发在这个维度上造成的效果，
  还剩多少百分比没有按`STIMULUS_RECOVERY_HALF_LIFE_SECONDS`衰减回去"，不是概率、
  也不是触发置信度。比如`余80%`表示这个刺激类型的效果还有80%没退，会随时间继续
  衰减；如果在完全衰减之前又被同类刺激再次触发，会朝ceiling再迈近一步（离ceiling
  的差距缩小`EVENT_STIMULUS_STEP_RATIO`比例），但"余NN%"这个百分比数字不会因为
  没触发过而虚高——它就是`s_c`本身除以ceiling，是事件真实还剩多少的直接读数。

### 3.6 SpeechAttentionGate："用户没面对机器人时，speech全部不算数"

2026-07新增。用`eye_contact`（线路B.7对视检测）当"是否面对机器人"的代理指标，
但不能直接用"ASR结果落地那一刻的eye_contact"去判断——线路C的ASR是在VAD判断
"这段话说完了"之后才跑完的（有处理耗时），等`keyword`/`semantic_intent`/
`speech_emotion`这些字段真正更新时，`speech_detected`往往已经变回False，用户很
可能已经把头转开了。只看那一刻的`eye_contact`，这条规则会因为时序错位而形同虚设。

所以`SpeechAttentionGate`跟踪的是**"这一段话（从VAD判断开始说话，到下一段话开始
之前）期间，有没有任意一帧同时满足`speech_detected`+`eye_contact`"**，只要说话
期间对视过一次就算数（`speech_counts=True`），不要求ASR结果出来的那一刻恰好也在
对视；下一段话开始时会重新计算，不沿用上一段话的结果。

**受这条规则约束的信号**（都需要`speech_counts`为True才生效）：
- `MResolver._is_M2()`：`keyword`/`semantic_intent=="command"`两个"强信号"、以及
  `speech_detected`那个"弱信号"。
- `EUIEngine`：`keyword_just_detected`事件跳变、`semantic_intent`"情绪修饰类"
  intent跳变、`speech_emotion`跳变。

**不受约束的例外**：
- `COMMAND_STOP`（用户语音明确喊停）：安全相关信号，即使用户没有看着机器人，喊停
  也应该立刻生效，见`MResolver.resolve()`里COMMAND_STOP的判断顺序（在`_is_M2()`
  之前，完全独立）。
- `hand_gesture`属于`M2_STRONG_GESTURES`（`open_palm`/`thumbs_up`/`victory`/`love_you`/
  `thumbs_down`，M2视觉强信号）、`face_emotion`（EUI表情贡献）：都是视觉信号，
  跟"是不是在对机器人说话"无关。
- `environmental_play_just_detected`：环境声音/音乐线索，不算"用户对机器人说的话"，
  按已有测试设计（C4），允许在完全无人时也能触发M1。

## 4. M1-M4 判定逻辑（MResolver）

判定顺序（一旦命中就返回，不再往下判断），也是最终的优先级顺序（数字越小优先级越高，见 `PRIORITY` 常量）：

| 优先级 | 通道 | 触发条件 |
|---|---|---|
| 0 | SAFETY_OVERRIDE | `safety_state.is_triggered`（目前是线路D占位参数，实际触发逻辑等D线接入后补上；fall_detected设计上也走这里） |
| 1 | COMMAND_STOP | `events.command_stop_just_detected`（用户语音明确要求"停止"，一次性事件信号） |
| 2 | M3（接触反馈） | `touch_state.touch_detected`（D.2手指触摸）、`physical_state.physical_state` 为 `being_carried`/`shaking`（D.3抱起/晃动），或摄像头持续被遮挡至少 `COVER_CAMERA_M3_MIN_SECONDS`=0.5秒，任一满足即可 |
| 3 | M2（非接触反馈） | 强信号（`keyword != "none"` 或 `hand_gesture in M2_STRONG_GESTURES` 或 `semantic_intent == "command"`）**或** 弱信号（`speech_detected` 且 `speech_counts`），且必须**连续满足 `M2_CONFIRM_SECONDS`=0.5秒**才真正判定进入M2（见下方说明）。原来这里的"手势为wave/reach"随B.8挥手/伸手动态检测整体移除，改为`hand_gesture=="open_palm"`；2026-07再更新，`M2_STRONG_GESTURES`扩展为`open_palm`/`thumbs_up`/`victory`/`love_you`/`thumbs_down`共5个手势。2026-07更新：`keyword`/`command`这两个语音强信号不再是"不需要眼神接触"，改成跟弱信号统一用`speech_counts`（`SpeechAttentionGate`算出的"这段话期间是否对视过机器人"）判定，只有`M2_STRONG_GESTURES`里的视觉手势信号不受约束，见3.6节 |
| 4 | M1（主动注意） | `primary_user_detected` 或 `distance_trend=="approaching"` 或 `events.loud_noise` 或 检测到节拍刚开始(`beat_detected`上升沿) 或 `events.environmental_play_just_detected`，任一满足 |
| 5 | M4（休息，默认兜底） | 以上都不满足时的默认状态 |

**M2确认延迟的原因**：M2优先级高于M1/M4，`ActionSelector` 对"更高优先级"的切换是立即生效、不经过任何防抖的。如果 `MResolver` 不自己加一道确认延迟，手势/关键词刚检测到那一帧就会立刻抢断当前动作，显得"抢答"。所以M2信号需要连续满足0.5秒才真正返回M2，否则继续往下判断M1/M4。

**遮挡确认延迟的原因**：摄像头遮挡同样会进入高优先级的M3，因此要求连续遮挡0.5秒后才确认，
避免手掌偶然掠过镜头就立即打断当前动作。

**M1最长持续时间**：第一次判定为M1时启动20秒互动窗口。M2/M3持续期间每一帧都会把
窗口起点刷新为当前时刻，因此互动结束后仍有完整20秒M1时间。达到20秒时立即切入M4并
启动完整M4流程，不再等待M1循环边界。若原M1信号持续存在，M1保持超时锁定；发生M2/M3、
人物离开后重新出现，或锁定后出现新的目光对视上升沿（`eye_contact: false → true`）时，
解除锁定并重新计时。锁定前已经持续为True的对视不会立即解除锁定，安全强制和停止命令也
不会刷新或清除该窗口。

**2026-07新增：`MResolver.resolve()` 现在返回 `(m, reason)` 二元组**，`reason` 是一句
人类可读的文本，说明具体是哪个信号触发了这次M判定（比如`"keyword=邦布"`、
`"primary_user_detected"`、`"physical_state=being_carried"`、`"无信号(默认兜底)"`），
纯粹是展示用途、不影响判定逻辑本身。`RuleBasedDecisionEngine.update()` 把它放进返回
字典的 `m_reason` 字段，`bombu_live_demo.py` 显示成 `M=M2[keyword=邦布]` 这样的格式，
方便直接从画面上看出"为什么现在是这个M状态"。M2的reason判断顺序跟`_is_M2()`内部
完全一致（强信号优先于弱信号），见`MResolver._m2_reason()`。

**当前已知限制**：
- M3内部的手指触摸、抱起/晃动和持续遮挡三个来源不分优先级、不分强弱。
- `speech_directed_to_robot` 本身仍是线路C的占位实现，恒返回`unknown`；`speech_counts`
  (`SpeechAttentionGate`)是跨线路B+C的替代方案，用"这段话期间是否对视过机器人"
  部分补上了这个语义，但不是真正的"这句话是不是对着机器人说的"判断(比如背对机器人
  但恰好在对视窗口内说话，现在的实现无法区分)。
- `safety_state` 目前是占位参数。

## 5. M4 空闲期随机子状态（M4IdleCycler）

只要 `MResolver` 判定进入M4，`M4IdleCycler` 就会接管，用加权随机在8个M4子状态之间切换，不再要求EUI位精确算出对应组合才展示某个子状态，也避免长时间卡在"睡觉"不动。

**触发时机**：一旦 `m=="M4"` 立刻接管（不需要"先卡在睡觉状态"这个前置条件）。

**随机权重**（`M4_IDLE_CYCLE_WEIGHTS`，当前配置）：

| 动作编码 | 中文名 | 权重 |
|---|---|---|
| M4U0I0E0 | 睡觉候选 | 0.4000 |
| M4U0I0E1 | 待机 | 0.3587 |
| M4U0I1E0 | 半梦半醒 | 0.0522 |
| M4U0I1E1 | 安静陪伴 | 0.0783 |
| M4U1I0E0 | 厌倦休息 | 0.0391 |
| M4U1I0E1 | 不安待机 | 0.0391 |
| M4U1I1E0 | 装睡偷看 | 0.0261 |
| M4U1I1E1 | 犹豫陪伴 | 0.0065 |

**睡觉限流**：从别的M状态进入M4开始计时，`M4_SLEEP_SUPPRESS_SECONDS`=40秒内完全不会随机选到睡觉；剩余7个动作保持表中的相对比例并自动归一化。40秒后睡觉候选按40%参与随机，其余动作按原相对比例缩放到合计60%。`M4U1I1E1`犹豫陪伴在前40秒的有效概率约为1.09%，40秒后约为0.65%。

**睡觉候选门控**：抽中睡觉候选并不会立即睡觉。系统先完整播放一次8秒的`M4U0I1E0`半梦半醒，然后以50%概率进入`M4U0I0E1`待机、50%概率进入`M4U0I0E0`睡觉。因此每次重抽最终进入睡觉的概率为20%。半梦半醒进入睡觉时跳过半梦半醒渐出和睡觉渐入，直接从睡觉循环中选择与当前7关节姿态最近的帧。

**睡眠锁存与唤醒**：真正进入睡觉后不再参与15～25周期重抽。摄像头继续采集并在UI显示，但决策引擎忽略全部视觉输入。任意`speech_detected`或`touch_detected`会锁存对应M2/M3目标，跳过睡觉渐出以及半梦半醒的渐入/循环，直接播放`M4U0I1E0`的287～354帧渐出段（约2.83秒），随后进入锁存目标；安全强制与停止命令仍立即生效。

**重新掷骰子的时机**：每次选中一个子状态后，用随机数（`M4_IDLE_CYCLE_MIN_LOOPS`=15 ~ `M4_IDLE_CYCLE_MAX_LOOPS`=25之间）决定这个动作要完整循环几次才重新掷骰子，不是固定等多少秒——等待秒数 = 循环次数 × 该动作自己的时长，动作时长以后换成真实值也会自动按比例调整。

**重置时机**：一旦系统被语音、触摸或紧急事件唤醒并离开M4，`M4IdleCycler` 的状态整体重置；下次重新进入M4会重新计算40秒睡觉限流窗口。

## 6. ActionSelector：最终动作合成与切换保护

把 `M4IdleCycler` 输出的 `final_code`，进一步做切换确认+循环边界保护+优先级打断，输出真正会被执行的动作编码。

**优先级打断**：新目标优先级高于当前动作，立即打断，不受任何防抖/循环边界限制。

**同/低优先级切换**：需要同时满足两个条件才真正切换：
1. **候选稳定**：新目标连续被算出 `ACTION_SWITCH_CONFIRM_SECONDS`=0.6秒（避免候选本身在抖动）。
2. **跨过循环边界**：当前动作必须先完整播完"新一轮循环"，不能从循环中途打断（因为确认等待的0.6秒很可能落在下一轮播放到一半的位置）。

**动作时长**：每个动作编码对应 `ACTION_DURATIONS` 里的执行时长；多数动作当前为3秒，半梦半醒为8秒。`SAFETY_OVERRIDE`/`COMMAND_STOP` 单独配置了更短的最短锁定时间（各0.5秒），只为避免信号本身闪烁导致跳变。

## 7. 32种动作编码

由 `M{1-4}` + `U{0,1}` + `I{0,1}` + `E{0,1}` 组合而成，共32种，每种都有对应中文名（见 `ACTION_NAMES`），例如 `M2U0I1E1` = "积极回应"，`M4U0I0E1` = "待机"。完整列表见代码。

## 8. 已知限制 / 占位参数清单（原样摘录自代码注释）

- M3恒可能触发但内部"手指触摸"和"抱起/晃动"两个来源不分优先级、不分强弱，`STIMULUS_CEILINGS`里physical_edge:*/`shaking_intense`的跳变幅度、`AMBIENT_I_BEING_CARRIED_HOLD`的持续氛围幅度也都是占位版本，未实测校准。
- `speech_directed_to_robot` 是线路C占位实现，M2弱信号暂用 `speech_detected + eye_contact` 顶替。
- `safety_state` 是占位参数，等线路D真正接入后补上真实触发逻辑。
- `STIMULUS_CEILINGS` 里intent:*/emotion:*/`touch`的数值是按类别语义直觉写的占位版本，未用真实交互数据校准。
- E/U/I的迟滞阈值（E为38/36.5、U为40/35、I为55/45）是按"单一典型信号该不该独立触发"反推出的起点值，未实测校准。
- `EVENT_STIMULUS_STEP_RATIO`（每次触发朝ceiling迈出的比例）、`STIMULUS_RECOVERY_HALF_LIFE_SECONDS`（饱和状态恢复速度）目前是统一给的占位值，未按不同刺激类型的"该多快恢复"分别校准。
- 晃动相关的所有数值（`SHAKING_RATIO_THRESHOLD`、`shaking_intense`的ceiling、`STIMULUS_RECOVERY_HALF_LIFE_OVERRIDES["shaking_intense"]`）都是占位版本，未用真实IMU数据校准。
- `ACTION_DURATIONS` 里32个动作时长全部是占位值3秒，等动画师提供真实时长后替换。

## 9. 关键可调参数速查表

| 想调整什么 | 改哪个参数 |
|---|---|
| 静息基线 | `E_BASELINE` / `U_BASELINE` / `I_BASELINE` |
| 氛围层追赶快慢(默认，按维度) | `{E,U,I}_AMBIENT_{RISE,FALL}_HALF_LIFE_SECONDS` |
| 氛围层单个信号的回基线速度覆盖 | `AMBIENT_FALL_HALF_LIFE_OVERRIDES`（按信号名单独设置，见3.1节，默认空） |
| 氛围层各持续信号的target贡献幅度 | `AMBIENT_I_PRIMARY_USER` / `AMBIENT_I_APPROACHING` / `AMBIENT_U_TOO_CLOSE` / `AMBIENT_U_NO_EYE_CONTACT` / `AMBIENT_I_BEING_CARRIED_HOLD`（`eye_contact`本身仍不贡献EUI；"持续被晃着"已删除，见3.1节） |
| 一直不看机器人判定为"被冷落"所需时长 | `NO_EYE_CONTACT_MIN_SECONDS` |
| bit触发的灵敏度 | `{E,U,I}_HYSTERESIS_{UP,DOWN}` |
| 事件层每次触发跳变的"猛烈程度" | `EVENT_STIMULUS_STEP_RATIO`（越大第一下跳得越接近ceiling） |
| 事件层饱和状态恢复快慢 | `STIMULUS_RECOVERY_HALF_LIFE_SECONDS` / 单独刺激类型覆盖见 `STIMULUS_RECOVERY_HALF_LIFE_OVERRIDES` |
| 各刺激类型对E/U/I的饱和上限 | `STIMULUS_CEILINGS`（巨响/关键词/手势/语义意图/情绪变化/抱起晃动冲击感/剧烈晃动/触觉touch统一在这张表里） |
| 遮挡摄像头对U的影响/触发M3的时长 | `COVER_CAMERA_U_TARGET_BUMP` / `COVER_CAMERA_M3_MIN_SECONDS` |
| 晃动比例检测的窗口/灵敏度 | `SHAKING_RATIO_WINDOW_SECONDS` / `SHAKING_RATIO_THRESHOLD` |
| 剧烈晃动(shaking_intense)的E/U/I幅度 | `STIMULUS_CEILINGS["shaking_intense"]`（2026-07起归并进事件层，不再是独立的`U_shake_bonus`分量） |
| 剧烈晃动停止后回落快慢 | `STIMULUS_RECOVERY_HALF_LIFE_OVERRIDES["shaking_intense"]`（当前15秒，约1分钟回到基线附近） |
| M2判定所需的确认时长 | `M2_CONFIRM_SECONDS` |
| M1最长互动窗口 | `M1_MAX_DURATION_SECONDS` |
| 动作切换确认时长 | `ACTION_SWITCH_CONFIRM_SECONDS` |
| 各动作播放时长 | `ACTION_DURATIONS` |
| M4子状态出现的权重分布 | `M4_IDLE_CYCLE_WEIGHTS` |
| 进入M4后禁止睡觉的时长 | `M4_SLEEP_SUPPRESS_SECONDS` |
| M4子状态平均停留时长范围 | `M4_IDLE_CYCLE_MIN_LOOPS` / `M4_IDLE_CYCLE_MAX_LOOPS` |
| 各通道优先级顺序 | `PRIORITY` |
