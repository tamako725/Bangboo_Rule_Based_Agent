1.该例程要求opencv版本要在3.2以上，使用python3运行，运行指令
python3 camera.py
2.例程默认打开设备号为0的摄像头，可以设置参数i指定打开摄像头的设备号
指定方法为：
python3 camera.py -i (设备号)
或者
python3 camera.py --id (设备号)
3.如何获取摄像头设备号：先在不插入摄像头的时候输入指令ls /dev/video*,再在接入摄像头时输入相同指令，对比两次指令结果，找到多出来的两个”/dev/video(设备号)“，选取这两个中设备号较小的设备。例如，多出来的两个设备是”/dev/video0“，”/dev/video0“则使用
python3 camera.py -i 0
打开摄像头。

4.录制视频（Linux/GStreamer，无需opencv）：
本仓库提供record_camera_gst.sh脚本，默认使用/dev/video0，录制10秒，输出到仓库recordings目录。
运行指令：
./5.Python例程/record_camera_gst.sh
指定设备、时长、输出文件：
./5.Python例程/record_camera_gst.sh /dev/video0 10 recordings/test.avi
连续录制，按Ctrl+C停止：
./5.Python例程/record_camera_gst.sh /dev/video0 0 recordings/manual_stop.avi
指定分辨率和帧率：
WIDTH=1280 HEIGHT=720 FPS=30 ./5.Python例程/record_camera_gst.sh /dev/video0 10 recordings/720p.avi

5.最高画质实时预览（Linux/GStreamer，无需opencv）：
默认使用/dev/video0，1920x1080@30fps，并旋转180度修正倒置画面。
运行指令：
./5.Python例程/preview_camera_gst.sh
指定设备：
./5.Python例程/preview_camera_gst.sh /dev/video0
如果不需要旋转：
ROTATE=0 ./5.Python例程/preview_camera_gst.sh /dev/video0
如果电脑性能不足，可降到720p：
WIDTH=1280 HEIGHT=720 FPS=30 ./5.Python例程/preview_camera_gst.sh /dev/video0

6.录制脚本现已默认使用1920x1080@30fps，并旋转180度修正倒置画面。
如需保持原始方向：
ROTATE=0 ./5.Python例程/record_camera_gst.sh /dev/video0 10 recordings/raw_direction.avi

7.HK-MIC麦克风阵列实时采集（Linux/ALSA）：
系统识别到的设备为HK-MIC，标准USB Audio采集接口为2通道、48000Hz、16-bit。即使硬件是四麦阵列，当前Linux标准音频接口只暴露双声道输入。
录制5秒：
./5.Python例程/capture_hkmic_alsa.sh 5 recordings/hkmic_test.wav
连续录制，按Ctrl+C停止：
./5.Python例程/capture_hkmic_alsa.sh 0 recordings/hkmic_live.wav
只实时查看输入电平，不保存文件：
./5.Python例程/monitor_hkmic_level.sh
如果设备号变化，可指定ALSA设备名：
AUDIO_DEVICE=plughw:CARD=HKMIC,DEV=0 ./5.Python例程/capture_hkmic_alsa.sh 5 recordings/hkmic_test.wav

8.同步实时预览并录制摄像头+HK-MIC音频：
默认使用/dev/video0和HK-MIC，视频为1920x1080@30fps，旋转180度修正倒置画面，音频为48000Hz双声道。启动后会显示实时预览窗口和一个停止按钮，点击Stop and save后输出带声音的视频文件。默认输出MP4，视频为H.264，音频为AAC。
运行指令：
./5.Python例程/record_av_preview_gst.sh
指定输出文件：
./5.Python例程/record_av_preview_gst.sh recordings/av_test.mp4
如果电脑性能不足，可降到720p：
WIDTH=1280 HEIGHT=720 FPS=30 ./5.Python例程/record_av_preview_gst.sh recordings/av_720p.mp4
如果不需要旋转：
ROTATE=0 ./5.Python例程/record_av_preview_gst.sh recordings/av_raw_direction.mp4
如需保留原始MJPEG/PCM封装，也可以指定MKV输出：
./5.Python例程/record_av_preview_gst.sh recordings/av_raw_quality.mkv

9.先录制最高画质MKV，再转换为MP4并删除原始文件：
record_av_preview_gst.sh 默认输出MP4时，会先录制最高画质MKV原始文件，停止后使用ffmpeg转换为无损H.264视频+ALAC音频的MP4，校验分辨率、帧率、音频参数和帧数一致后才删除原始MKV。
运行指令：
./5.Python例程/record_av_preview_gst.sh recordings/final.mp4
如果ffmpeg未安装，脚本会保留原始MKV并提示安装：
sudo apt install ffmpeg
如需只保留原始MKV，不转换：
./5.Python例程/record_av_preview_gst.sh recordings/raw_only.mkv
