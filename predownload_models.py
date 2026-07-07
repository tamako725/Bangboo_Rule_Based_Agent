"""
一次性模型预下载脚本。

单独运行这个脚本，把line_c_dev.py运行时需要用到的两个模型(SenseVoice、
bge-small-zh-v1.5)提前下载好、缓存到本地。

为什么要单独下载：ModelScope下载多文件模型时内部会用多进程并行下载，
如果在bombu_live_demo.py里"MediaPipe/YOLO已经初始化过GL上下文和它自己的
线程系统"之后才第一次触发这个下载动作，在macOS上会导致一个已知的
fork-after-thread崩溃(mutex lock failed直接abort整个进程)。
提前在一个干净的、没有任何GL/线程初始化历史的进程里把模型下载完，
之后跑bombu_live_demo.py时这两个模型都已经在本地缓存了，
只是本地加载，不会再触发下载/多进程逻辑，就不会撞上这个问题。

运行方式：
    python predownload_models.py

跑完看到两行"下载完成"就可以了，之后可以放心跑 python line_c_dev.py
或 python bombu_live_demo.py，不需要再跑这个脚本(除非换了新机器/清了缓存)。
"""

from modelscope import snapshot_download

print("下载SenseVoice ASR模型...")
sensevoice_dir = snapshot_download("iic/SenseVoiceSmall")
print(f"下载完成: {sensevoice_dir}")

print("下载bge-small-zh-v1.5语义意图分类模型...")
bge_dir = snapshot_download("BAAI/bge-small-zh-v1.5")
print(f"下载完成: {bge_dir}")

print("\n两个模型都已经在本地缓存好了，现在可以放心跑 line_c_dev.py 或 bombu_live_demo.py 了")
