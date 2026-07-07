"""
把 SolidWorks 导出的"small_head_ear（头部urdf（带耳朵））"整理成 Isaac Sim URDF
导入器友好的副本。

原始导出的问题：
    1. mesh 路径是 package://头部urdf（带耳朵）/meshes/xxx.STL，Isaac 导入器解析不了
       ROS 包引用，且路径含中文；
    2. <material name="">，空名，部分解析器会告警/丢材质；
    3. 所有关节 effort="0" velocity="0"（导出时没填）——velocity=0 导入 PhysX 后
       关节速度上限为 0，关节会被直接冻结，必须补成真实值（参考老"脖子结构（带耳朵）"
       URDF 的 0.8 N·m / 30 rad/s）；
    4. robot 名是中文，USD prim 路径处理容易踩编码问题。

处理方式：把 URDF 和 STL 复制到 sim/assets/small_head_ear/ 下（全 ASCII），
mesh 引用改成相对路径，material 补名，effort/velocity 补真实值。
关节名保持原样（pitch_link / roll_link / yaw_link / leftear_pitch_link /
leftear_roll_link / rightear_pitch_link / rightear_roll_link），
后续所有代码都按这套关节名对接。

运行：python sim/prepare_urdf.py
"""

import os
import re
import shutil

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(REPO_ROOT, "Bangboo_Head-main", "assets", "urdf", "small_head_ear")
SRC_URDF = os.path.join(SRC_DIR, "urdf", "头部urdf（带耳朵）.urdf")
SRC_MESHES = os.path.join(SRC_DIR, "meshes")

OUT_DIR = os.path.join(REPO_ROOT, "sim", "assets", "small_head_ear")
OUT_URDF = os.path.join(OUT_DIR, "small_head_ear.urdf")
OUT_MESHES = os.path.join(OUT_DIR, "meshes")

JOINT_EFFORT = 0.8    # N·m，与老"脖子结构（带耳朵）"URDF一致
JOINT_VELOCITY = 30.0  # rad/s，同上


def main():
    os.makedirs(OUT_MESHES, exist_ok=True)
    for name in os.listdir(SRC_MESHES):
        if name.lower().endswith(".stl"):
            shutil.copy2(os.path.join(SRC_MESHES, name), os.path.join(OUT_MESHES, name))

    with open(SRC_URDF, encoding="utf-8") as f:
        text = f.read()

    text = text.replace('name="头部urdf（带耳朵）"', 'name="small_head_ear"')
    text = re.sub(r'package://[^/]+/meshes/', "meshes/", text)

    # 空material名 -> 唯一名（文件里只有material元素用了name=""）
    counter = [0]

    def _add_name(match):
        counter[0] += 1
        return f'name="mat_{counter[0]}"'

    text = re.sub(r'name=""', _add_name, text)

    # effort/velocity=0 -> 真实值
    text, n_eff = re.subn(r'effort="0"', f'effort="{JOINT_EFFORT}"', text)
    text, n_vel = re.subn(r'velocity="0"', f'velocity="{JOINT_VELOCITY}"', text)

    with open(OUT_URDF, "w", encoding="utf-8") as f:
        f.write(text)

    print(f"已生成: {OUT_URDF}")
    print(f"mesh数量: {len(os.listdir(OUT_MESHES))}, material补名: {counter[0]}处, "
          f"effort修复: {n_eff}处, velocity修复: {n_vel}处")


if __name__ == "__main__":
    main()
