# ESP32-S3 + 2x MAX98357 双 I2S 测试工程

这个工程用另一块 ESP32-S3 N16R8 驱动两块 MAX98357 单声道功放。MAX98357 是 I2S 数字音频功放，不是 I2C 设备。

当前版本把左右两个功放的针脚完全区分开：左功放使用一组 I2S，右功放使用另一组 I2S。两个功放不共享 `LRC`、`BCLK`、`DIN`，也不需要给右声道 `SD` 串 210kΩ 电阻。

默认上电后会循环播放：

1. 左功放 440 Hz
2. 右功放 660 Hz
3. 左右功放同时播放

这样可以直接确认两块功放、两只扬声器和左右接线是否正确。

## 烧录

在 `ESP32` 目录执行：

```sh
arduino-cli compile --upload --fqbn 'esp32:esp32:esp32s3:CDCOnBoot=cdc' --port /dev/ttyACM0 Max98357StereoTest
```

如果你的板子不是 `/dev/ttyACM0`，先用下面命令查看端口：

```sh
arduino-cli board list
```

## 左右功放完整接线

### 左功放

| 左 MAX98357 引脚 | ESP32-S3 GPIO / 电源 |
| --- | --- |
| LRC | GPIO4 |
| BCLK | GPIO5 |
| DIN | GPIO6 |
| GAIN | 先悬空 |
| SD | GPIO7，直接接 |
| GND | ESP32 GND / 电源 GND |
| Vin | 3.3V 临时低音量测试，正式建议外部 5V |

### 右功放

| 右 MAX98357 引脚 | ESP32-S3 GPIO / 电源 |
| --- | --- |
| LRC | GPIO8 |
| BCLK | GPIO9 |
| DIN | GPIO10 |
| GAIN | 先悬空 |
| SD | GPIO11，直接接 |
| GND | ESP32 GND / 电源 GND |
| Vin | 3.3V 临时低音量测试，正式建议外部 5V |

代码里的默认定义：

```cpp
static constexpr int PIN_LEFT_LRC = 4;
static constexpr int PIN_LEFT_BCLK = 5;
static constexpr int PIN_LEFT_DIN = 6;
static constexpr int PIN_LEFT_SD = 7;

static constexpr int PIN_RIGHT_LRC = 8;
static constexpr int PIN_RIGHT_BCLK = 9;
static constexpr int PIN_RIGHT_DIN = 10;
static constexpr int PIN_RIGHT_SD = 11;
```

## 为什么现在不用 210kΩ 电阻

旧接法是一条 I2S 总线同时喂两个功放，所以需要通过 `SD` 电压让一块功放取左声道、另一块取右声道。

现在是双 I2S 总线：

- 左功放只接收左功放自己的 I2S 数据。
- 右功放只接收右功放自己的 I2S 数据。
- 两块 MAX98357 都用 `SD=HIGH` 的左槽模式。
- 代码分别把左音频写入左 I2S，把右音频写入右 I2S。

因此两个 `SD` 都可以直接接 GPIO，高电平启用，低电平关断。

## 只接一个功放测试

如果你现在只接一块功放，建议先按左功放接线：

| MAX98357 引脚 | ESP32-S3 |
| --- | --- |
| LRC | GPIO4 |
| BCLK | GPIO5 |
| DIN | GPIO6 |
| SD | GPIO7 |
| GND | GND |
| Vin | 3.3V，低音量临时测试 |
| GAIN | 悬空 |

烧录后在左功放阶段和左右同时播放阶段会出声，右功放阶段静音是正常的。

## 扬声器接线

每块 MAX98357 只接一个扬声器。功放输出通常标为 `+` / `-`，这是桥接输出：

- 不要把扬声器负极接 GND。
- 不要把左右两个功放的负极短接到一起。
- 每块功放的两个输出端只接它自己的一个扬声器。

## GAIN

先让两块功放的 `GAIN` 悬空，默认增益适合排查接线。确认正常后再按模块说明调增益。第一次测试时音量保持低，代码默认音量也比较保守。

## 串口命令

打开 115200 串口监视器后可输入：

| 命令 | 作用 |
| --- | --- |
| `a` | 自动循环：左、右、双声道 |
| `l` | 只播放左功放 |
| `r` | 只播放右功放 |
| `s` | 左右同时播放 |
| `m` | 静音并关断功放 |
| `u` | 取消静音并启用功放 |
| `+` | 增大音量 |
| `-` | 减小音量 |
| `?` | 打印帮助 |

## 供电建议

只为排查信号时，可以用 ESP32 的 `3.3V` 给一块 MAX98357 低音量短测。两块功放一起工作或音量变大时，建议使用独立 5V 电源，并且必须与 ESP32 共地。
