# Raspberry Pi HUB75 RGB Matrix Output

这个目录是 Raspberry Pi 驱动 HUB75 RGB LED 点阵屏的输出库。原始上游说明已保留在 `UPSTREAM_README.md`，完整接线图在 `wiring.md`。

## 部署要求

- Raspberry Pi OS Lite 或 DietPi。
- Raspberry Pi 2/3/4/Zero/Compute Module 等带 GPIO 的型号。
- `make`、`g++`。
- HUB75 RGB 点阵屏。
- 独立 5V 大电流电源。按经验估算，单块 32x32 点阵全白可接近 3.5A，更多屏幕需要按块数增加电源余量。

安装基础编译工具：

```sh
sudo apt update
sudo apt install -y make g++
```

## 接线方式

- 点阵屏逻辑口使用 HUB75 输入接口，不要接到输出口。
- 点阵屏供电使用独立 5V 电源。
- Raspberry Pi GND 必须与点阵屏电源 GND 共地。
- 默认使用 `regular` GPIO mapping，完整表格见 `wiring.md`。
- 如果使用 Adafruit HAT/Bonnet 或自制转接板，运行时通过 `--led-gpio-mapping` 选择对应映射。

常用参数：

```text
--led-rows=<行数>
--led-cols=<列数>
--led-chain=<串接屏数量>
--led-parallel=<并行链数量>
--led-gpio-mapping=<regular|adafruit-hat|...>
--led-slowdown-gpio=<0..4>
```

## 使用方式

编译并运行 demo：

```sh
make -C examples-api-use
sudo examples-api-use/demo -D0 --led-rows=64 --led-cols=64 --led-chain=1
```

如果屏幕闪烁或花屏，优先检查：

- 5V 电源电流是否足够。
- Pi GND 与屏幕电源 GND 是否共地。
- HUB75 线是否接到输入口。
- `--led-rows`、`--led-cols`、`--led-chain` 是否匹配屏幕。
- Raspberry Pi 较快时尝试 `--led-slowdown-gpio=2` 或更高。

