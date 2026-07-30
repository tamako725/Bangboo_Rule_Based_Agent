# 人脸识别与实时用户身份系统技术文档

版本：2026-07-29  
状态：InsightFace buffalo_l 已接入实时主体，双人误认污染问题已修复，等待下一轮真实注册与回切验收

## 1. 目标与边界

该系统负责回答两个问题：

1. 当前主用户是否是用户库中的已知用户？
2. 一个持续互动的 unknown 是否应注册为新用户？

身份识别以人脸为主要依据，不依赖衣服、身体外观或背景。全身/半身画面可以作为上游输入，但最终 embedding 由人脸检测、对齐和识别模型生成。

系统明确区分：

- 人体检测与主用户跟踪：确定当前重点交互对象；
- 人脸身份识别：确定该对象是谁；
- 外观记忆：记录已确认用户每次会面的头部和身体外观；
- 新用户注册：在满足互动与质量门槛后创建持久身份。

人体轨迹 ID、外观相似和人脸身份都不能互相替代。

## 2. 当前模型

### 2.1 模型组成

当前生产识别管线：

```text
InsightFace buffalo_l
├── SCRFD det_10g：人脸检测与五点定位
└── ArcFace w600k_r50：512 维归一化身份向量
```

配置：

```python
RECOGNITION_MODEL_NAME = "buffalo_l"
RECOGNITION_PIPELINE_VERSION = "insightface_buffalo_l_scrfd_arcface_r50_v1"
RECOGNITION_INFER_INTERVAL_SECONDS = 1.0
```

当前运行环境只检测到 `CPUExecutionProvider`。若环境提供 CUDA，代码会优先使用 `CUDAExecutionProvider` 并保留 CPU 回退。

### 2.2 离线评测

人工标注集：

- 32 张图片；
- 10 个身份；
- 包含不同距离、角度、光照、妆容、穿搭与全身照。

固定留一评测结果：

| 指标 | 结果 |
| --- | ---: |
| 检测成功 | 32/32 |
| 分类正确 | 32/32 |
| 准确率 | 100% |
| CPU 延迟中位数 | 1101.6 ms |
| CPU 延迟 P90 | 1799.5 ms |

报告文件：`docs/MODEL_EVALUATION_INSIGHTFACE_BUFFALO_L_V1_2026-07-29.json`。

该结果是闭集固定数据评测，不代表开放集 unknown 判定天然安全。实时系统仍必须执行绝对距离、用户中心、候选间隔、换人任务隔离和模板写入控制。

## 3. 代码结构

主要文件：

| 文件 | 职责 |
| --- | --- |
| `realtime_face_identifier.py` | buffalo_l 初始化、后台推理、结果轮询、generation 隔离 |
| `bombu_live_demo.py` | 实时循环、主用户生命周期、身份结果消费、外观与注册门控 |
| `user_library.py` | 用户索引、embedding 匹配、注册、重复保护、LRU 与持久化 |
| `appearance_memory.py` | 已确认身份后的会面外观保存，不参与身份裁决 |
| `test_user_library.py` | 用户库、匹配、重复保护、10 秒 + M2 注册回归 |

`line_b_dev.py` 中仍保留旧 `FaceIdentifier` 实现与部分历史注释，但 `bombu_live_demo.py` 的生产入口已经使用 `InsightFaceIdentifier`。

## 4. 实时异步架构

### 4.1 为什么必须异步

CPU 单次 buffalo_l 推理约 1.1–1.8 秒。如果直接在视频主线程执行，会导致摄像头画面、手势、情绪、决策和 UI 同时卡顿。

当前流程：

```text
视频主线程
  │
  ├─ 获取 primary_user 与紧凑人脸裁剪
  ├─ 若没有任务运行且达到 1 秒间隔：复制图像并提交
  ├─ 继续执行视觉状态、规则决策与画面渲染
  └─ 后续帧轮询后台结果
                 │
                 ▼
单工作线程
  ├─ 对紧凑裁剪增加 45% 反射边界
  ├─ SCRFD 检测人脸
  ├─ 选择面积大且靠近中心的主脸
  ├─ ArcFace R50 生成 normed_embedding
  └─ 返回 embedding 与检测人脸裁剪
```

同一时间只允许一个任务运行，避免 CPU 较慢时积压过期视频帧。

### 4.2 generation 换人隔离

每个任务提交时记录当前 generation。

以下情况会增加 generation 并清空当前身份：

- `PrimaryUserTracker.identity_version` 变化；
- 主用户人脸消失；
- `FaceIdentifier.reset()` 被调用。

任务完成后只有在“任务 generation == 当前 generation”时才允许应用。否则结果直接丢弃。

该机制解决：上一人的慢推理在摄像头已经切到下一人后才返回，从而把旧身份或旧向量写给下一人的问题。

### 4.3 身份确认门控

只有以下条件成立时，外观会面才允许保存：

```python
recognized_user_id is not None
and identity_locked
and not pending_identity_active
```

当前异步实现即时采纳一次完整匹配结果，`pending_identity_active` 保留为兼容字段。任务过期、检测失败或 unknown 时不会建立已确认身份。

## 5. 用户库与匹配算法

### 5.1 数据结构

`user_library/index.json` 顶层记录：

```json
{
  "embedding_model": "buffalo_l",
  "embedding_pipeline": "insightface_buffalo_l_scrfd_arcface_r50_v1",
  "users": {}
}
```

每位用户包含：

- 最多 8 个 embedding；
- 创建与最近交互时间；
- 注册照片路径；
- known 槽位；
- 好感度与熟悉度；
- 稳定外观描述。

不同模型或管线生成的 embedding 不能混用。今日已将活动库迁移到 buffalo_l。

### 5.2 距离

使用余弦距离：

```text
cosine_distance = 1 - cosine_similarity
```

距离越小越相似。

### 5.3 多样本联合分数

对每位候选用户计算：

- `nearest`：查询向量与该用户所有模板的最小距离；
- `centroid_distance`：查询向量与该用户归一化模板中心的距离；
- `score = 0.65 * nearest + 0.35 * centroid_distance`。

最近模板用于适应角度、妆容与光照变化，用户中心用于避免单个偶然模板独自决定身份。

当前判据：

```python
RECOGNITION_MATCH_THRESHOLD = 0.30
RECOGNITION_CENTROID_THRESHOLD = 0.30
RECOGNITION_MIN_CANDIDATE_MARGIN = 0.08
RECOGNITION_STRONG_MATCH_THRESHOLD = 0.30
```

接受条件：

1. 最近模板距离不超过 0.30；
2. 联合分数不超过 0.30；
3. 若存在多个候选，第一与第二候选至少拉开 0.08；极强命中可按配置放宽 margin。

### 5.4 门槛实测依据

第二轮真实双人会面的清洁模板复算：

| 人物 | 联合距离范围 | 判定 |
| --- | ---: | --- |
| known01 | 0.2422–0.2657 | 接受 |
| 第二位用户 | 0.3759–0.4087 | 拒绝 |

门槛 0.30 位于本次真实正负样本之间。它不是单独安全机制；系统同时依赖多模板、中心分数、候选 margin 和禁止在线污染。

## 6. 身份模板策略

### 6.1 当前 known01

当前唯一活动用户：

```text
user_id: user_45649779
label: known01
templates: 8
source: test_image_classified_manual/person_01_glasses_woman/
```

8 个模板覆盖不同角度、距离和场景，用来降低穿搭、妆容和构图变化造成的漏认。

### 6.2 禁止无条件在线学习

当前配置：

```python
AUTO_UPDATE_RECOGNIZED_EMBEDDINGS = False
```

原因：旧逻辑在每次识别成功后自动追加当前 embedding。如果一次 unknown 被错误识别为 known01，它的向量会进入 known01；随后匹配会越来越偏向错误用户，形成错误自强化。

真实事故表现：

- 清洁模板下第二人联合距离为 0.3759，应当拒绝；
- 模板被实时结果污染后，日志距离降至约 0.184–0.204，被持续误认；
- 8 个滚动槽位最终可能被错误用户覆盖。

修复后，普通识别只读取模板，不修改模板。已识别异步结果只消费一次并清空。未来若恢复模板维护，必须采用受控策略，例如：

- 多次独立会面一致；
- 多帧高质量结果一致；
- 与现有多个模板同时满足严格门槛；
- 保留不可替换的基准模板；
- 新模板先进入候选区，经过复核后再晋升。

不能恢复“命中一次立即写入”。

## 7. 新用户注册

### 7.1 注册资格

unknown 用户只有同时满足以下条件才会尝试注册：

```text
连续成为 primary_user >= 10 秒
AND 期间至少进入一次 M2
AND 人脸面积与质量合格
AND 已获得 buffalo_l embedding
```

这保证路人或单纯停留者不会仅凭被摄像头看到就入库。

### 7.2 注册前重复保护

配置：

```python
ENROLLMENT_DUPLICATE_THRESHOLD = 0.35
ENROLLMENT_DUPLICATE_MIN_SAMPLES = 2
```

如果查询与某个既有用户至少两个模板都落在较宽重复区间内，优先复用旧身份，避免同一用户因姿态变化创建 known02。

注册是比普通识别更高影响的写操作，所以不能仅依赖一个最近邻。

### 7.3 当前待验收点

当前只验证了 known01 与第二位用户的区分，还需要真实完成：

1. 第二位用户保持 primary_user；
2. 发生 M2；
3. 连续满 10 秒；
4. 注册为 known02；
5. known01 / known02 多次回切都能识别旧 ID，不重复新建。

## 8. 外观记忆的数据边界

外观记忆不是身份识别器。它只在身份已经确认后，为该 ID 保存一次会面的最佳：

- `face_detail.jpg`；
- `body.jpg`；
- `snapshot.json`；
- 可选 `comparison.json`。

旧事故中曾出现同一个外观会话的 `face_detail` 和 `body` 来自不同人物/时刻。这说明外观会话必须服从身份 generation，不能反过来用于证明身份。

本轮第二位用户误归档会面已从活动目录隔离到：

```text
/tmp/bangboo_template_contamination_20260729/second_user_misfiled_181725
```

## 9. 性能与运行表现

当前 CPU 环境下：

- 推理提交频率上限：1 Hz；
- 单次延迟中位数：约 1.1 秒；
- P90：约 1.8 秒；
- 视频主线程不等待推理；
- 最坏情况下身份标签会晚若干帧出现，但不应拖慢画面；
- 换人期间旧任务结果因 generation 失效，不会污染新用户。

若部署 GPU，应重新测量延迟，但不能因为推理变快而删除 generation 隔离。

## 10. 测试与验证

已完成：

- 固定人工数据集 buffalo_l 评测：32/32 检测、32/32 分类；
- 异步 generation 过期任务隔离；
- 实际异步类 known01 / unknown 端到端测试；
- 两轮真实双人会面复盘；
- 清洁模板下第二位用户拒绝验证：联合距离 0.3759；
- `test_user_library.py` 21 项全部通过；
- Python 编译检查；
- `git diff --check`；
- 用户库最终一致性检查。

下一步建议新增 `test_realtime_face_identifier.py`，用可控假模型覆盖：

- 后台结果正常应用；
- reset 后旧 generation 结果丢弃；
- 检测失败返回 unknown；
- 任务运行期间不重复提交；
- close 后不再接受任务；
- 普通识别不更新用户模板。

## 11. 当前配置摘要

```python
ENROLLMENT_MIN_PRIMARY_SECONDS = 10.0
RECOGNITION_MODEL_NAME = "buffalo_l"
RECOGNITION_PIPELINE_VERSION = "insightface_buffalo_l_scrfd_arcface_r50_v1"
RECOGNITION_MATCH_THRESHOLD = 0.30
RECOGNITION_CENTROID_THRESHOLD = 0.30
RECOGNITION_MIN_CANDIDATE_MARGIN = 0.08
RECOGNITION_STRONG_MATCH_THRESHOLD = 0.30
ENROLLMENT_DUPLICATE_THRESHOLD = 0.35
ENROLLMENT_DUPLICATE_MIN_SAMPLES = 2
RECOGNITION_INFER_INTERVAL_SECONDS = 1.0
EMBEDDINGS_PER_USER = 8
AUTO_UPDATE_RECOGNIZED_EMBEDDINGS = False
```

## 12. 结论

当前系统已经从“离线模型效果较好但实时仍跑旧链路”推进到：

- buffalo_l 真正接入实时主体；
- CPU 推理异步化；
- 换人过期任务隔离；
- 多样本与用户中心联合匹配；
- 10 秒 + M2 注册门槛；
- 禁止无条件在线模板学习；
- known01 模板清洁重建；
- 真实第二人样本可被正确拒绝。

下一轮工作的重点不再是继续盲目调模型，而是完成真实 known02 注册及 known01/known02 往返切换验收，并据实测决定是否需要更保守的多帧身份确认层。
