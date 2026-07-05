# Assets

这个目录只存放机器人头部系统使用的静态资产，不包含运行时工程代码。

## 内容

| 路径 | 内容 |
| --- | --- |
| `motion/` | 头部待机动作 BVH |
| `emotion/` | 面部表情 Lottie JSON、`.lottie` 和 HTML 预览 |
| `urdf/` | 颈部结构 URDF、mesh、ROS launch 和配置 |

## 部署要求

资产本身无需部署。查看或转换时可按需要安装：

- Lottie：浏览器、LottieFiles、After Effects/Lottie 插件或任意 Lottie 渲染器。
- BVH：Blender、MotionBuilder、Isaac Sim/Isaac Lab 或自定义动作转换脚本。
- URDF：ROS、RViz、Gazebo 或支持 URDF 的仿真/可视化工具。

## 接线方式

资产目录没有硬件接线。它们会被显示、动作控制或仿真工程引用。

## 使用方式

- 表情资产用于生成或校验 `audio_display_output/audio_and_display/EyeAnimations/` 中的 ESP32-S3 眼睛动画。
- 动作资产用于头部动作预览、仿真或机器人动作库制作。
- URDF 资产用于机械结构可视化、碰撞/关节检查和仿真接入。

