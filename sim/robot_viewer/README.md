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
