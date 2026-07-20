# EUI 与 M1-M4 决策机制说明

> 对应代码：`decision_engine.py`（输入来自线路B `line_b_dev.py`、线路C `line_c_dev.py`、线路D `line_d_dev.py`）
> 本文档基于当前代码实现整理，涉及数值的地方均已标注"占位/未实测校准"。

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

## 3. EUI 三层数值机制

E/U/I 三个维度结构完全对称，各自独立维护，互不共享参数。每个维度的最终值：

```
最终值 = base分量 + excess分量（+ U维度额外多一个 U_shake_bonus 分量）
```

### 3.1 base 分量：慢速氛围追赶

代表"整体氛围"，朝一个由当前输入信号算出来的 `target` 值追赶，追赶速度由独立的上升/下降速率控制（`_pursue()`）：

| 维度 | 上升速率 | 下降速率 |
|---|---|---|
| E | `E_PURSUIT_RISE_ALPHA`=0.0075 | `E_PURSUIT_FALL_ALPHA`=0.0075 |
| U | `U_PURSUIT_RISE_ALPHA`=0.0075 | `U_PURSUIT_FALL_ALPHA`=0.0075 |
| I | `I_PURSUIT_RISE_ALPHA`=0.0075 | `I_PURSUIT_FALL_ALPHA`=0.0075 |

target 值在每次 `update()` 时由 `_compute_targets()` 重新计算，基准值是三个静息基线：`E_BASELINE=36`、`U_BASELINE=15`、`I_BASELINE=40`，再叠加下面几类信号的贡献：

**I（兴趣）target 贡献：**
- 检测到主要用户(`primary_user_detected`) → +20
- 有眼神接触(`eye_contact`) → +15
- 用户正在靠近(`distance_trend=="approaching"`) → +10

**U（不安）target 贡献：**
- 距离过近(`distance_level=="too_close"`) → +25
- 没有人在场(`not person_present`) → -10（独处没有社交压力，U应该更低）

**E/U 情绪来源（语音情绪 + 表情识别，两路独立贡献、效果叠加）**，见 `_emotion_delta()`：

| 情绪类别 | E增量 | U增量 |
|---|---|---|
| happy / surprise | +15 | 0 |
| sad | -10 | 0 |
| angry | +10 | +15 |
| fear / disgust | 0 | +20 |
| neutral / unknown | 0 | 0 |

**E/U/I 语义意图（线路C.5，仅"情绪修饰类"8个intent生效）**，见 `_intent_delta()`：

| 语义意图 | E增量 | U增量 | I增量 |
|---|---|---|---|
| greeting | 0 | 0 | +10 |
| praise | +10 | -5 | +15 |
| question | 0 | 0 | +10 |
| comfort_seeking | -5 | 0 | +15 |
| emotional_disclosure | 0 | 0 | +10 |
| touch_affection | +10 | -10 | +15 |
| teasing | 0 | +10 | +10 |
| goodbye | -5 | 0 | -15 |

（`command`/`command_stop` 不走这里，直接影响M层；`environmental_play`/`unknown` 不产生贡献）

**E/U/I 物理状态（线路D.3，仅覆盖 being_carried / shaking，fall_detected 直接接 SAFETY_OVERRIDE，idle无贡献）**，见 `_physical_state_delta()`：

| physical_state | E增量 | U增量 | I增量 |
|---|---|---|---|
| being_carried | +5 | +10 | +10 |
| shaking | +10 | +20 | +15 |

**摄像头遮挡（线路B.8）**：当 `vision_state.gesture=="cover_camera"` 时，U 的 target
额外增加 `COVER_CAMERA_U_TARGET_BUMP`=30。遮挡会导致人物检测暂时失败，因此该状态下不会再
叠加“无人时 U-10”的独处修正，避免两种相反语义互相抵消。

所有 target 最后各自 clamp 到 [0,100]。

### 3.2 excess 分量：一次性事件瞬时跳变

代表"一次性刺激的余韵"，事件触发那一帧直接加到 excess 上，不经过追赶，之后朝0单独指数衰减：

| 事件 | 影响维度 | 跳变幅度 |
|---|---|---|
| `loud_noise` | U | `LOUD_NOISE_U_BUMP`=30 |
| `keyword_just_detected` | I | `KEYWORD_I_BUMP`=20 |

> 原来这里还有个 `gesture_just_detected`（线路B.8挥手/伸手动态检测边沿触发，`GESTURE_I_BUMP`=15），
> 随B.8整体移除一起删掉了。挥手/伸手互动信号现在改由 `hand_gesture=="open_palm"` 承担，
> 边沿触发跳变走下面的 `HAND_GESTURE_DELTA` 通用路径（见 `open_palm` 行），不再有单独的事件字段。

线路B.9的静态手型也走 excess 瞬时跳变，但只在手型标签刚出现的上升沿触发一次，同一手型
持续多帧不会重复叠加：

| `hand_gesture` | E增量 | U增量 | I增量 |
|---|---:|---:|---:|
| `thumbs_up` | +10 | -5 | +10 |
| `victory` | +8 | -5 | +10 |
| `love_you` | +15 | -10 | +20 |
| `thumbs_down` | -10 | +15 | -10 |
| `open_palm` | +5 | -3 | +15 |

`open_palm` 承担了原B.8挥手/伸手互动信号的角色，I增量对齐原来的 `GESTURE_I_BUMP`=15，
E/U给了一个温和的正向修正（张开手掌面对镜头本身偏友善开放，但不如thumbs_up/love_you强烈）。

`fist` 和 `pointing_up` 当前只作为识别结果输出，不参与 EUI 计算。

回落速度（每次 `update()` 调用固定衰减比例，不是按真实时间）：

| 维度 | 衰减系数 |
|---|---|
| E | `E_EVENT_DECAY_ALPHA`=0.05 |
| U | `U_EVENT_DECAY_ALPHA`=0.15 |
| I | `I_EVENT_DECAY_ALPHA`=0.05 |

> 注意：这个衰减是"每次调用乘以固定比例"，回落速度跟主循环调用频率绑定——调用越频繁，单位时间内衰减次数越多，实际回落越快。晃动比例触发的 `U_shake_bonus`（见3.3）因为需要"至少1分钟才回落"这种跟真实时间强相关的效果，特意没有走这条路径，而是单独用基于dt的指数衰减实现。

### 3.3 U_shake_bonus：晃动比例检测专项机制

这是U维度独有的第三个分量，用来处理"被持续/剧烈晃动"的场景，跟上面的base/excess是并行独立的，最终 `U = U_base + U_excess + U_shake_bonus`（clamp到0-100）。

**检测方式（比例版）：**
维护一个 `SHAKING_RATIO_WINDOW_SECONDS`=2秒的滑动窗口，每次 `EUIEngine.update()` 被调用算一"拍"，取线路D `ShakeDetector` 暴露的 `shake_intensity_active`（陀螺仪幅值当前是否超过晃动阈值的连续状态，不受触发冷却门限影响）作为这一拍是否命中"shaking"。窗口内"命中拍数 / 总拍数"算出晃动比例，超过 `SHAKING_RATIO_THRESHOLD`（当前=0.6）判定为"正在被剧烈晃动"。

> 为什么不用触发次数/电平标签：晃动检测本身有冷却时间（`SHAKE_COOLDOWN_SECONDS`=0.3秒），持续摇晃时触发频率最快也只有约3.3Hz，而主循环轮询是几十Hz，两者数量级不匹配，用触发次数算占比永远冲不到阈值。`shake_intensity_active` 是幅值本身是否超阈值的连续状态，真实持续摇晃时会一直保持True，能如实反映占比。

**追赶方式：**
判定为剧烈晃动时，`U_shake_bonus` 快速追向 `SHAKING_BONUS_TARGET`（当前=55，半衰期 `SHAKING_BONUS_RISE_HALF_LIFE_SECONDS`=0.3秒，约1秒内基本到位）；晃动比例回落到阈值以下后，`U_shake_bonus` 朝0慢速衰减，半衰期 `SHAKING_BONUS_FALL_HALF_LIFE_SECONDS`=15秒（60秒/4个半衰期后剩余约6%，意味着回到接近静息水平至少要1分钟左右）。

衰减基于真实经过时间（`now`的差值），不是按调用次数，因此不会受主循环帧率影响。

触发时U大致落在 15~35(base) + 55(bonus) ≈ 70~90，符合"上限到80左右"的预期（具体仍需接真实IMU数据实测校准）。

### 3.4 离散化：双阈值迟滞

E/U/I 最终连续值各自用双阈值迟滞离散化成0/1bit，避免数值在阈值附近来回抖动导致bit跟着抖（`_to_bit()`）：

| 维度 | 上阈值(0→1) | 下阈值(1→0) |
|---|---|---|
| E | `E_HYSTERESIS_UP`=38 | `E_HYSTERESIS_DOWN`=36.5 |
| U | `U_HYSTERESIS_UP`=36 | `U_HYSTERESIS_DOWN`=23 |
| I | `I_HYSTERESIS_UP`=55 | `I_HYSTERESIS_DOWN`=45 |

E/U 阈值明显低于I，是因为I的target天花板明显更高（仅 `primary_user_detected` 一项就能到60），如果三者共用一套阈值，I会比E/U容易触发得多；目前是按"单一典型信号是否应该独立触发"反推出的起点值，尚未实测校准。

## 4. M1-M4 判定逻辑（MResolver）

判定顺序（一旦命中就返回，不再往下判断），也是最终的优先级顺序（数字越小优先级越高，见 `PRIORITY` 常量）：

| 优先级 | 通道 | 触发条件 |
|---|---|---|
| 0 | SAFETY_OVERRIDE | `safety_state.is_triggered`（目前是线路D占位参数，实际触发逻辑等D线接入后补上；fall_detected设计上也走这里） |
| 1 | COMMAND_STOP | `events.command_stop_just_detected`（用户语音明确要求"停止"，一次性事件信号） |
| 2 | M3（接触反馈） | `touch_state.touch_detected`（D.2手指触摸）、`physical_state.physical_state` 为 `being_carried`/`shaking`（D.3抱起/晃动），或摄像头持续被遮挡至少 `COVER_CAMERA_M3_MIN_SECONDS`=0.5秒，任一满足即可 |
| 3 | M2（非接触反馈） | 强信号（`keyword != "none"` 或 `hand_gesture == "open_palm"` 或 `semantic_intent == "command"`）**或** 弱信号（`speech_detected` 且 `eye_contact`），且必须**连续满足 `M2_CONFIRM_SECONDS`=0.5秒**才真正判定进入M2（见下方说明）。原来这里的"手势为wave/reach"随B.8挥手/伸手动态检测整体移除，改为`hand_gesture=="open_palm"` |
| 4 | M1（主动注意） | `primary_user_detected` 或 `distance_trend=="approaching"` 或 `events.loud_noise` 或 检测到节拍刚开始(`beat_detected`上升沿) 或 `events.environmental_play_just_detected`，任一满足 |
| 5 | M4（休息，默认兜底） | 以上都不满足时的默认状态 |

**M2确认延迟的原因**：M2优先级高于M1/M4，`ActionSelector` 对"更高优先级"的切换是立即生效、不经过任何防抖的。如果 `MResolver` 不自己加一道确认延迟，手势/关键词刚检测到那一帧就会立刻抢断当前动作，显得"抢答"。所以M2信号需要连续满足0.5秒才真正返回M2，否则继续往下判断M1/M4。

**遮挡确认延迟的原因**：摄像头遮挡同样会进入高优先级的M3，因此要求连续遮挡0.5秒后才确认，
避免手掌偶然掠过镜头就立即打断当前动作。

**当前已知限制**：
- M3内部的手指触摸、抱起/晃动和持续遮挡三个来源不分优先级、不分强弱。
- `speech_directed_to_robot` 目前是线路C占位实现，M2弱信号暂用 `speech_detected + eye_contact` 顶替，等这个字段做好后应该替换。
- `safety_state` 目前是占位参数。

## 5. M4 空闲期随机子状态（M4IdleCycler）

只要 `MResolver` 判定进入M4，`M4IdleCycler` 就会接管，用加权随机在8个M4子状态之间切换，不再要求EUI位精确算出对应组合才展示某个子状态，也避免长时间卡在"睡觉"不动。

**触发时机**：一旦 `m=="M4"` 立刻接管（不需要"先卡在睡觉状态"这个前置条件）。

**随机权重**（`M4_IDLE_CYCLE_WEIGHTS`，当前配置）：

| 动作编码 | 中文名 | 权重 |
|---|---|---|
| M4U0I0E0 | 睡觉 | 0.05 |
| M4U0I0E1 | 待机 | 0.55 |
| M4U0I1E0 | 半梦半醒 | 0.08 |
| M4U0I1E1 | 安静陪伴 | 0.12 |
| M4U1I0E0 | 厌倦休息 | 0.06 |
| M4U1I0E1 | 不安待机 | 0.06 |
| M4U1I1E0 | 装睡偷看 | 0.04 |
| M4U1I1E1 | 犹豫陪伴 | 0.04 |

**睡觉限流**：从别的M状态进入M4开始计时，`M4_SLEEP_SUPPRESS_SECONDS`=180秒（3分钟）内完全不会随机选到睡觉，不管权重表给了多少；过了这个窗口，睡觉才按权重表比例（5%）参与随机。

**重新掷骰子的时机**：每次选中一个子状态后，用随机数（`M4_IDLE_CYCLE_MIN_LOOPS`=15 ~ `M4_IDLE_CYCLE_MAX_LOOPS`=25之间）决定这个动作要完整循环几次才重新掷骰子，不是固定等多少秒——等待秒数 = 循环次数 × 该动作自己的时长，动作时长以后换成真实值也会自动按比例调整。

**重置时机**：一旦系统离开M4（被M1/M2/M3/安全事件打断），`M4IdleCycler` 的状态整体重置，下次重新进入M4会重新开始计算"进入M4多久了"，睡觉限流窗口也重新开始。

## 6. ActionSelector：最终动作合成与切换保护

把 `M4IdleCycler` 输出的 `final_code`，进一步做切换确认+循环边界保护+优先级打断，输出真正会被执行的动作编码。

**优先级打断**：新目标优先级高于当前动作，立即打断，不受任何防抖/循环边界限制。

**同/低优先级切换**：需要同时满足两个条件才真正切换：
1. **候选稳定**：新目标连续被算出 `ACTION_SWITCH_CONFIRM_SECONDS`=0.6秒（避免候选本身在抖动）。
2. **跨过循环边界**：当前动作必须先完整播完"新一轮循环"，不能从循环中途打断（因为确认等待的0.6秒很可能落在下一轮播放到一半的位置）。

**动作时长**：每个动作编码对应 `ACTION_DURATIONS` 里的执行时长（目前全部是占位值3秒，后续动画师给出真实时长后直接改这个字典即可，不用动其他代码）。`SAFETY_OVERRIDE`/`COMMAND_STOP` 单独配置了更短的最短锁定时间（各0.5秒），只为避免信号本身闪烁导致跳变。

## 7. 32种动作编码

由 `M{1-4}` + `U{0,1}` + `I{0,1}` + `E{0,1}` 组合而成，共32种，每种都有对应中文名（见 `ACTION_NAMES`），例如 `M2U0I1E1` = "积极回应"，`M4U0I0E1` = "待机"。完整列表见代码。

## 8. 已知限制 / 占位参数清单（原样摘录自代码注释）

- M3恒可能触发但内部"手指触摸"和"抱起/晃动"两个来源不分优先级、不分强弱，两者对EUI的贡献数值（`_physical_state_delta()`）也是占位版本，未实测校准。
- `speech_directed_to_robot` 是线路C占位实现，M2弱信号暂用 `speech_detected + eye_contact` 顶替。
- `safety_state` 是占位参数，等线路D真正接入后补上真实触发逻辑。
- `_intent_delta()` 里的数值是按类别语义直觉写的占位版本，未用真实交互数据校准。
- E/U的迟滞阈值（E为38/36.5、U为36/23）是按"单一典型信号该不该独立触发"反推出的起点值，未实测校准。
- 静态手型对E/U/I的跳变数值，以及遮挡摄像头对U和M3的阈值，均为占位版本，未实测校准。
- 晃动相关的所有数值（`SHAKING_RATIO_THRESHOLD`、`SHAKING_BONUS_TARGET`、两个半衰期）都是占位版本，未用真实IMU数据校准。
- `ACTION_DURATIONS` 里32个动作时长全部是占位值3秒，等动画师提供真实时长后替换。

## 9. 关键可调参数速查表

| 想调整什么 | 改哪个参数 |
|---|---|
| 静息基线 | `E_BASELINE` / `U_BASELINE` / `I_BASELINE` |
| 氛围变化快慢 | `{E,U,I}_PURSUIT_{RISE,FALL}_ALPHA` |
| 事件跳变后回落快慢 | `{E,U,I}_EVENT_DECAY_ALPHA` |
| bit触发的灵敏度 | `{E,U,I}_HYSTERESIS_{UP,DOWN}` |
| 巨响/关键词的瞬时跳变幅度 | `LOUD_NOISE_U_BUMP` / `KEYWORD_I_BUMP` |
| 静态手型对E/U/I的影响 | `HAND_GESTURE_DELTA` |
| 遮挡摄像头对U的影响/触发M3的时长 | `COVER_CAMERA_U_TARGET_BUMP` / `COVER_CAMERA_M3_MIN_SECONDS` |
| 晃动比例检测的窗口/灵敏度 | `SHAKING_RATIO_WINDOW_SECONDS` / `SHAKING_RATIO_THRESHOLD` |
| 晃动触发后U的峰值 | `SHAKING_BONUS_TARGET` |
| 晃动U上升/回落快慢 | `SHAKING_BONUS_RISE_HALF_LIFE_SECONDS` / `SHAKING_BONUS_FALL_HALF_LIFE_SECONDS` |
| M2判定所需的确认时长 | `M2_CONFIRM_SECONDS` |
| 动作切换确认时长 | `ACTION_SWITCH_CONFIRM_SECONDS` |
| 各动作播放时长 | `ACTION_DURATIONS` |
| M4子状态出现的权重分布 | `M4_IDLE_CYCLE_WEIGHTS` |
| 进入M4后禁止睡觉的时长 | `M4_SLEEP_SUPPRESS_SECONDS` |
| M4子状态平均停留时长范围 | `M4_IDLE_CYCLE_MIN_LOOPS` / `M4_IDLE_CYCLE_MAX_LOOPS` |
| 各通道优先级顺序 | `PRIORITY` |
