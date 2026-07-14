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

表情不再从 PNG 帧库加载。请编辑 [src/motion/FaceTimeline.js](src/motion/FaceTimeline.js) 中的
`FACE_PRIMITIVES`、`FACE_ATOMIC_FRAMES`、`FACE_TRANSITION_SEQUENCES` 和 `ACTION_FACE_TIMELINES`，即可用基础图元编排每个动作码的原子表情帧。过渡帧带有 `role: 'transition'` 标签，且必须以定义的完整顺序连续出现。

如果表情需要和特定 BVH 的帧号严格对齐，请在 `BVH_FRAME_FACE_TIMELINES` 添加该动作码的帧区间。`M1U0I1E0` 已示范：0–32 睁眼、33–51 横条闭眼、52–141 睁眼。
