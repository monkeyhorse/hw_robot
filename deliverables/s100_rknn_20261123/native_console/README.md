# HOMEGUARD 本地视觉控制台

在鲁班猫 4 的桌面应用列表打开「HOMEGUARD 本地视觉控制台」，也可以使用下面的板端命令。

```bash
bash ~/homeguard/native_console_20261126/run_native_console.sh
```

默认全屏打开实时画面。`--windowed` 用于窗口调试，`--stats` 在标准输出记录相机接收帧率和 Qt 绘制帧率。使用「退出」关闭；全屏时也可用 Esc 返回窗口。

烧录 `STM32/f4ceu6` 固件后，把更新的 `native_console.py` 和 `mq2_serial.py` 放在板端启动脚本所在目录，即可接入 MQ-2（PA3）与 MQ-7（PA4）。串口读取兼容 `STM32/f103cbt6` 的 MQ-2 数据。确认 CH340 对应的设备，关闭占用该设备的串口终端。控制台的 Python 环境需要 `pyserial`（Ubuntu 系统包为 `python3-serial`）。

```bash
bash ~/homeguard/native_console_20261126/run_native_console.sh --mq2-port /dev/ttyUSB0
```

用实测确认的端口替换示例。固定使用同一个 USB 插口时，可选 `/dev/serial/by-path/` 下对应的路径。也可以用 `HOMEGUARD_MQ2_PORT` 为启动环境指定设备。串口参数为 115200、8N1。启用监测前，按模块要求完成预热。

F411 每秒发送一轮，MQ-2 和 MQ-7 各一行，每行 22 字节（含 `\r\n`）。按换行分帧后，以逗号拆成传感器、状态、ADC 毫伏、阈值进度和参考 ppm。状态 `0` 为监测中，`1` 为该路超阈值，`2` 为采样故障。横杠表示该字段不可用。

```text
MQ2,0,0040,002,00001
MQ7,0,0040,002,00001
```

界面显示两路 ADC 电压、阈值进度和参考 ppm。参考 ppm 以整数显示，亚 ppm 结果可能显示为 0。F411 的两路阈值进度均从 0 mV 起算，各路达到 1.70 V 时显示该路阈值告警，回落到 1.65 V 或以下才解除。ADC 饱和时，参考 ppm 显示不可用。ADC 采样故障或满 3 秒未收到有效帧时显示该路传感器不可用。此时若该路上一条有效数据在告警，界面同时提示最后状态。

每次启用一个模式。人脸模式沿用板端 `~/face-test-gallery.json`，姿态模式沿用候选跌倒判断。拍照目录限制在 `~/captures/`，使用网页相同的前缀和自增编号规则。拍照不叠加检测框。

右侧「相机分辨率」提供 640×480、1280×720 裁切和 1280×960 全幅。两个高清档共用 Astra S 的 1280×1024 RGB 传输帧。前 960 行为有效像素，最后 64 行为黑色填充。全幅模式直接使用前 960 行，720 档从有效画面中央取景。两个高清档之间切换只改变输出范围，与 640×480 互切时重连相机。纯预览实测 640×480 约 29.7 FPS，高清源约 6.4 FPS，界面显示实时帧率。单独测试 OpenNI 的 1280×960@7 设置时，设备接受参数，但启动彩色流失败。[奥比中光的 Astra 有效画幅说明](https://github.com/orbbec/ros_astra_camera/issues/32)

直接启动高清全幅模式可运行 `bash ~/homeguard/native_console_20261126/run_native_console.sh --resolution 1280x960`。

Qt 直接接收 ROS 2 RGB 图像并绘制到 HDMI。独立进程使用板端现有 RKNN 运行时和模型，切换时释放上一组模型，窗口最小化时暂停 OpenCV 图像转换、绘制与推理。端口 `8085` 的网页版本可单独启动调试。实机演示使用一个界面以避免重复推理。

原生控制台的 Astra RGB 订阅使用 `RELIABLE + KEEP_LAST(1)`。收帧仍采用单帧缓冲，Qt 和当前模式的后台推理分别读取最新一帧。Astra 发布端的可靠性需要与订阅兼容。

实测依赖为 Ubuntu 22.04.5、Python 3.10.12、Qt 5.15.3、PyQt 5.15.6、ROS 2 Humble、cv_bridge 3.2.1、OpenCV 4.5.4 和 RKNN Lite2 2.3.2。Wayland 使用现有 `wheeltec` 本机桌面会话。

板端 Qt 测试覆盖六个模式、释放模型和中文前缀照片编号。采用原 `BEST_EFFORT` 设置的 HDMI 预览短测中，Astra 接收速率中位数为 18.1 FPS，Qt 绘制速率中位数为 18.3 FPS，最长画面间隔约 0.80 秒。[板端模式测试](../../../runs/s100_native_qt_acceptance/board_qt_modes.json) · [原版 HDMI 样本和环境版本](../../../runs/s100_native_qt_acceptance/board_hdmi_preview.json)

改用可靠订阅后，以 HDMI 全屏运行纯预览、人脸识别和人体姿态各 30 秒。三种模式均约为 29.6 绘制 FPS，最长绘制间隔分别为 55.7、59.2 和 62.8 毫秒，均未出现超过 100 毫秒的绘制间隔。[可靠订阅 HDMI 测试](../../../runs/s100_native_qos_acceptance/board_hdmi_qos.json)

部署目录中的 `vision_modes.py` 来自兄弟目录 `vision_console`，`camera_capture.py` 来自 `face_preview_optimized_20261121`。运行时使用父目录的 `run_model.py`、`rknn_yunet.py`、`rknn_face_identity.py`、`models.json` 和模型清单，以及已部署的 `perception/pose_tracking.py`。板端的 `models` 和 `models.json` 是对既有 RKNN 包的符号链接。
