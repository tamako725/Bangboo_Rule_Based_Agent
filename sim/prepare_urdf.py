"""
把 SolidWorks 导出的"脖子结构（带耳朵）"URDF 整理成 Isaac Sim URDF 导入器友好的副本。

原始导出有三个问题：
    1. mesh 路径是 package://脖子结构.SLDASM/meshes/xxx.STL，Isaac 导入器解析不了 ROS 包引用；
    2. <material> 没有 name 属性，部分解析器会告警/丢材质；
    3. 目录和机器人名是中文，USD 转换与 prim 路径处理里容易踩编码问题。

处理方式：把 URDF 和 STL 复制到 sim/assets/bangboo_head_ears/ 下（全 ASCII），
mesh 引用改成相对路径，robot/material 补上合法命名。关节名保持原样不动
（base_pitch / pitch_roll / roll_yaw / LeftEarPitch_yaw / LeftEarPitch_LeftEarRoll /
RightEarPitch_yaw / RightEarRoll_RightEarPitch），后续所有代码都按这套关节名对接。

运行：python sim/prepare_urdf.py
"""

import os
import re
import shutil

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(REPO_ROOT, "Bangboo_Head-main", "assets", "urdf", "脖子结构（带耳朵）urdf")
SRC_URDF = os.path.join(SRC_DIR, "urdf", "脖子结构.SLDASM.urdf")
SRC_MESHES = os.path.join(SRC_DIR, "meshes")

OUT_DIR = os.path.join(REPO_ROOT, "sim", "assets", "bangboo_head_ears")
OUT_URDF = os.path.join(OUT_DIR, "bangboo_head_ears.urdf")
OUT_MESHES = os.path.join(OUT_DIR, "meshes")


def main():
    os.makedirs(OUT_MESHES, exist_ok=True)
    for name in os.listdir(SRC_MESHES):
        if name.lower().endswith(".stl"):
            shutil.copy2(os.path.join(SRC_MESHES, name), os.path.join(OUT_MESHES, name))

    with open(SRC_URDF, encoding="utf-8") as f:
        text = f.read()

    text = text.replace('name="脖子结构.SLDASM"', 'name="bangboo_head_ears"')
    text = re.sub(r'package://[^/]+/meshes/', "meshes/", text)

    # 给每个匿名<material>按顺序补一个唯一name（URDF要求material带name）
    counter = [0]

    def _add_name(match):
        counter[0] += 1
        return f'<material name="mat_{counter[0]}">'

    text = re.sub(r"<material>", _add_name, text)

    with open(OUT_URDF, "w", encoding="utf-8") as f:
        f.write(text)

    print(f"已生成: {OUT_URDF}")
    print(f"mesh数量: {len(os.listdir(OUT_MESHES))}, material补名: {counter[0]}处")


if __name__ == "__main__":
    main()
