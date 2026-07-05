# ESP32-S3 HUB75 眼睛动画方案说明

这个 sketch 用 ESP32-S3 在 96x48 HUB75 RGB 点阵屏上循环播放两个 Lottie 导出的眼睛动画：

- `瞳孔放大缩小4秒.json`
- `委屈眨眼2次.json`

动画内容已经转换成 `EyeAnimations.ino` 里的轻量绘图代码。ESP32 运行时不解析 JSON 文件。

## 最终可工作方案

当前稳定方案使用：

- ESP32-S3 开发板，串口为 `/dev/ttyACM0`
- 96x48 HUB75 点阵屏，单屏链路
- `ESP32-HUB75-MatrixPanel-DMA` 显示库
- DMA 连续刷新
- 双缓冲
- ESP32-S3 GDMA 帧尾同步翻页
- 面板驱动配置为 `FM6124`
- 动画帧率为 25 FPS
- 全局亮度为 `40`
- 圆环边缘使用 4x4 子像素覆盖率抗锯齿

手动逐行扫描只作为接线诊断使用。它可以证明屏幕、供电和 HUB75 信号基本正常，但会有明显闪烁和撕裂。最终动画使用 DMA 连续刷新方案，和原例程的显示思路一致。

## 编译和烧录

在 `ESP32` 目录下执行：

```sh
arduino-cli compile --upload --fqbn 'esp32:esp32:esp32s3:CDCOnBoot=cdc' --port /dev/ttyACM0 --libraries libraries EyeAnimations
```

工作目录为：

```text
/home/mytheo/project/RGB-Matrix-P2.5-96x48-F-Demo/ESP32
```

测试时可工作的 ESP32 Arduino core 版本为：

```text
esp32:esp32 2.0.6
```

## 接线定义

当前 sketch 使用下面这套 ESP32-S3 HUB75 引脚定义：

| HUB75 信号 | ESP32-S3 GPIO |
| --- | --- |
| R1 | 4 |
| G1 | 5 |
| B1 | 6 |
| R2 | 7 |
| G2 | 8 |
| B2 | 9 |
| A | 10 |
| B | 11 |
| C | 12 |
| D | 13 |
| E | 14 |
| LAT / STB | 15 |
| OE | 16 |
| CLK | 17 |

所有 HUB75 GND、ESP32-S3 GND、屏幕电源 GND 必须共地。

## Sketch 关键配置

`EyeAnimations.ino` 中的关键配置如下：

```cpp
#define PANEL_RES_X 96
#define PANEL_RES_Y 48
#define PANEL_CHAIN 1

static const HUB75_I2S_CFG::i2s_pins CUSTOM_S3_PINS = {
  4, 5, 6, 7, 8, 9,
  10, 11, 12, 13, 14,
  15, 16, 17
};

mxconfig.double_buff = true;
mxconfig.clkphase = false;
mxconfig.gpio.e = 14;
mxconfig.driver = HUB75_I2S_CFG::FM6124;

display->setBrightness8(40);
```

动画循环里先通过 `flipDMABuffer()` 显示上一帧已经画好的后缓冲，然后再把下一帧画入新的后缓冲。这样不会在 DMA 正在刷新的缓冲区里直接绘图。

## 圆环绘制方案

圆形眼睛不再使用硬边水平线填充。当前实现会对圆环边缘做覆盖率抗锯齿：

1. 对每个候选像素做 4x4 子像素采样。
2. 计算该像素被外椭圆覆盖的比例。
3. 再减去该像素被内椭圆覆盖的比例，得到圆环实际覆盖率。
4. 覆盖率为 100% 的像素使用代码中定义的眼睛颜色。
5. 边缘部分覆盖的像素按覆盖率降低 RGB 值。

这样边缘像素不会被简单裁掉，圆形在 96x48 点阵上会更平滑，也能减少圆环看起来发方的问题。

眼睛基础颜色定义在 `EyeAnimations.ino`：

```cpp
static constexpr uint8_t EYE_GREEN_R = 178;
static constexpr uint8_t EYE_GREEN_G = 239;
static constexpr uint8_t EYE_GREEN_B = 76;
```

## ESP32-S3 DMA 补丁

补丁位置：

```text
libraries/ESP32-HUB75-MatrixPanel-DMA/src/platforms/esp32s3/gdma_lcd_parallel16.cpp
```

问题原因：ESP32-S3 后端原本在 `flip_dma_output_buffer()` 中立即切换 DMA 描述符链。对 HUB75 屏来说，如果切换发生在一次扫描过程的中间，就会出现撕裂。实际现象是一条自上而下移动的亮线。

修复思路参考 ESP32 I2S 后端的更稳妥做法：

1. 给每个 DMA 描述符链的最后一个描述符设置 `suc_eof = 1`。
2. 注册 GDMA TX EOF 回调。
3. 在回调里递增 EOF 计数器。
4. `flip_dma_output_buffer()` 中先把当前活动链路接到目标缓冲，再等待下一次 EOF，最后闭合目标缓冲自己的循环链路。

简而言之：双缓冲翻页现在发生在 DMA 一帧刷新结束的位置，而不是发生在屏幕扫描中途。

## 添加新表情

当前程序不会在 ESP32-S3 上运行时解析 Lottie JSON。新增表情时，推荐把 JSON 中的关键帧提取成 C++ 数组，直接加入 `EyeAnimations.ino`。

基本步骤：

1. 把新的 Lottie JSON 放在仓库根目录，和现有两个 JSON 同级。
2. 从 JSON 中提取左右眼的位置、缩放和透明度关键帧。
3. 新增 `Key2` / `Key1` 数组，例如 `happyRightPos`、`happyLeftPos`、`happyScale`。
4. 新增对应的 `EyeKeys`。
5. 写一个新的绘制函数，例如 `drawHappyAnimation(uint16_t frame)`。
6. 修改 `loop()` 中的 `animationIndex` 轮播逻辑，把新表情加入循环。

如果新表情仍然是圆环眼睛，可以复用 `drawEye()`，它会自动使用当前的覆盖率抗锯齿圆环绘制。如果新表情包含闭眼线、斜线、特殊眼型，则需要新增对应的绘图函数。

## 排查记录

- 全黑：检查上面的 ESP32-S3 引脚定义、屏幕供电、共地，以及烧录命令是否带了 `CDCOnBoot=cdc`。
- 简单红绿白蓝测试能显示，但动画闪烁：确认 `mxconfig.double_buff = true` 已启用。
- 闪烁减轻但有一条自上而下的亮线：确认 S3 DMA EOF 同步补丁仍然存在。
- 圆形边缘发方：确认当前 `drawEllipseRing()` 使用的是 4x4 子像素覆盖率计算，而不是旧的 `drawFastHLine()` 硬边填充。
- 烧录失败：确认当前用户能访问 `/dev/ttyACM0`。使用 snap 版 Arduino CLI 时，串口权限可能需要重新连接 snap 接口或重新插拔设备。

## 诊断记录

开发过程中曾使用手动扫描测试刷新红、绿、白、蓝画面，用于确认 HUB75 信号和供电路径基本正确。该测试不是最终显示方案，因此当前仓库已只保留眼睛动画项目和必要库文件。
