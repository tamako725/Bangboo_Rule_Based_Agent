# 邦布 Windows 轻量采集端

本程序只在 Windows 上采集摄像头和麦克风；VAD、ASR、视觉识别和决策仍在云机运行。

## 首次安装

1. 安装 64 位 Python 3.10 或 3.11，并勾选 `Add Python to PATH`。
2. 进入仓库的 `windows_client` 文件夹，双击 `install.bat`。
3. 编辑 `client_config.json`：
   - `audio_ws_url` 填写云机 6006 的公网 WebSocket 地址，末尾为 `/ws`。
4. 双击 `run.bat`。

程序中的一个按钮会同时启动或停止摄像头和麦克风。

## 常见调整

- 默认麦克风不正确时运行 `.venv\Scripts\python -m sounddevice`，把设备编号填入 `microphone_device`。

当前 Windows 客户端只负责麦克风采集和 ASR 联调，不上传摄像头画面。视觉链由
6008 联调服务或正式 Mac 主进程独立负责。

Windows 本机不会下载 SenseVoice、Silero、InsightFace 等大模型。
