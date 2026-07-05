# URDF Assets

## 内容

| 路径 | 内容 |
| --- | --- |
| `脖子结构3507urdf/` | 不带耳朵版本的颈部结构 URDF、mesh、launch |
| `脖子结构（带耳朵）urdf/` | 带耳朵版本的颈部结构 URDF、mesh、launch |

## 部署要求

作为资产保存时无需部署。如需在 ROS 中查看：

- ROS + `robot_state_publisher`
- RViz 或 Gazebo
- 一个 catkin 工作空间

可以将目标 URDF 包复制或软链接到 `catkin_ws/src/` 后执行 `catkin_make`。

## 接线方式

URDF 没有电气接线。它描述机械结构、link、joint 和 mesh。真实硬件接线需要以电机驱动器和控制板文档为准。

## 使用方式

示例：

```sh
cd ~/catkin_ws/src
ln -s /home/mytheo/project/HEAD/assets/urdf/脖子结构3507urdf .
cd ~/catkin_ws
catkin_make
source devel/setup.bash
roslaunch 脖子结构3507urdf display.launch
```

带耳朵版本同理，将包路径替换为 `脖子结构（带耳朵）urdf`。

