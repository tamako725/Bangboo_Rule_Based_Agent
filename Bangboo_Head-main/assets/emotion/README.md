# Emotion Assets

## 内容

`邦布面部表情Lottie动画/` 保存常态、认真、委屈、睡觉、开心、激动、晕等面部表情的 Lottie/HTML 资产。

## 部署要求

资产本身无需部署。预览时可直接用浏览器打开 HTML，或用 Lottie 渲染器加载 `.json` / `.lottie` 文件。

## 接线方式

无硬件接线。表情资产会被显示输出工程转换或嵌入到屏幕动画代码中。

## 使用方式

- 原始表情文件保留在此目录作为资产源。
- ESP32-S3 HUB75 实际显示工程位于 `audio_display_output/audio_and_display/EyeAnimations/`，其中已将部分 Lottie 关键帧固化进 Arduino sketch。
- 如果新增表情，先在此目录保存源文件，再同步更新显示工程中的绘制逻辑或素材转换流程。

