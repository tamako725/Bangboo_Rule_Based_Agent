#!/usr/bin/env bash
# 把 sim/prepare_urdf.py 生成的URDF转换成USD（需要env_isaaclab环境，跑一次即可）
# 注意：conda的activate钩子和set -e不兼容，这里用&&串联代替
cd "$(dirname "$0")/.." || exit 1

source ~/miniconda3/etc/profile.d/conda.sh
conda activate env_isaaclab || exit 1

python -u /home/mytheo/project/IsaacLab/scripts/tools/convert_urdf.py \
  sim/assets/small_head_ear/small_head_ear.urdf \
  sim/assets/small_head_ear/usd/small_head_ear.usd \
  --fix-base --joint-stiffness 40.0 --joint-damping 2.0 --headless
