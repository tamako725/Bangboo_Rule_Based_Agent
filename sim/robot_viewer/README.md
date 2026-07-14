# 邦布网页运动查看器

这是邦布专用的 Three.js 前端，不再支持通用机器人文件加载、USD、MJCF、MuJoCo、编辑器或模型结构图。

它由 `../robot_viewer_server.py` 提供页面和 API；不要单独用 Vite 开发服务器运行，因为动作与模型资源由该服务提供。

```bash
npx --yes pnpm@9.15.9 install
npx --yes pnpm@9.15.9 build
cd ../..
python sim/robot_viewer_server.py
```

浏览器端仅依赖 `three` 与 `urdf-loader`。

表情不再从 PNG 帧库加载，但每个基础图元和原子帧都按原始 `emotion_frames` 的 640×262 帧库校准。请编辑 [src/motion/FaceTimeline.js](src/motion/FaceTimeline.js) 中的 `FACE_PRIMITIVES`、`SOURCE_FACE_TIMELINES`、`FACE_ATOMIC_FRAMES` 与 `ACTION_FACE_TIMELINES`。七类源表情均严格保留 `frame_00 → frame_15` 的 4 FPS 顺序；只有原始素材实际变化的帧才标为 `role: 'transition'`。

修改后运行 `npm run verify:face`，它会校验七类均完整保留 16 帧、动作码类别映射和 M1 闭眼条的镜像对称关系。

其中 `M4U0I0E0`（睡觉）只循环 `sleepy/frame_07–14`，`M4U0I1E0`（半梦半醒）则循环完整的 `sleepy/frame_00–15`。

如果表情需要和特定 BVH 的帧号严格对齐，请在 `BVH_FRAME_FACE_TIMELINES` 添加该动作码的帧区间。`M1U0I1E0` 已示范：0–32 睁眼、33–51 横条闭眼、52–141 睁眼。
