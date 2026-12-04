# S100 人脸预览优化版

此目录是 Windows 本地保存的板端更新。运行时复用机器人现有的 Astra S ROS 2 驱动、YuNet/SFace 模型和登记库。历史版本位于 ../face_board_backup_20261121/。

## 处理方式

- 单个 ROS 订阅以深度 1 接收最新帧。视频编码和人脸推理各有一条工作线程，视频发送无需等待推理。
- 每帧 JPEG 只编码一次，所有浏览器连接共用最新结果。慢连接可跳过旧帧，每个客户端仍各自占用发送带宽。
- 浏览器进入后台时关闭视频连接并暂停检测请求。无视频连接时停止 JPEG 编码，检测请求停止约 2 秒后暂停推理。原厂相机驱动继续运行。
- 预览默认宽度上限 640、JPEG 质量 70、帧率上限 30 FPS。检测默认最多 6 FPS，使用原始分辨率。框超过 0.6 秒自动清除。
- 网页、视频和人脸坐标都走同一个端口。原厂 web_video_server 不是此入口的运行依赖。

## 日后部署与启动

将 ros_face_web.py、face_preview.html 和 run_face_web.sh 复制到板端现有目录 ~/wheeltec_ros2/src/face/，保留现有模型及依赖文件。关闭旧版预览进程，再在板端执行：

```bash
bash ~/wheeltec_ros2/src/face/run_face_web.sh
```

PC 打开 http://192.168.1.142:8081/。如需进一步降低带宽，可改为：

```bash
bash ~/wheeltec_ros2/src/face/run_face_web.sh --width 480 --quality 65 --video-fps 20 --detect-fps 5
```

也可通过 --gallery 指定登记库或通过 --port 更换端口。运行端口用于同一局域网内的预览。

## 已验证及待实测

Windows 回环测试用合成帧和两条 HTTP 视频连接，确认一次 JPEG 编码为两个客户端供图、阻塞推理期间仍能取到画面、预览缩放不影响推理输入，以及关流后闲置处理停止。通过 Python 3.10 语法和网页 JavaScript 语法检查。

板端实测帧率、USB 直连的采集收益、MPP H.264 到浏览器及 RKNN 推理尚未验证。本版使用共享 MJPEG。更新只保存于 Windows。

## 独立相机拍照页

拍照入口使用同一套共享 MJPEG 预览，不需要识别模型或登记库。将
`run_camera_capture.sh`、`camera_capture.py`、`camera_capture.html`、
`ros_face_web.py` 和 `astra_rgb_only.launch.py` 放到板端同一目录。示例：

```bash
bash ~/wheeltec_ros2/src/face/run_camera_capture.sh
```

在 PC 打开 http://192.168.1.142:8082/，在网页填写板端保存目录和文件名前缀，再点 **拍照**。默认目录为 `~/captures`，默认前缀为 `photo`。输入 `~/captures/windows` 和 `窗户` 后，首次保存为 `窗户_0001.jpg`，再次拍照递增。每个目录和前缀独立编号，网页记住上次成功使用的设置。
重启时从目录内同前缀的最大序号继续，不覆盖照片。点击保存的是板端收到的最新
全分辨率彩色帧，浏览器预览可略有传输延迟。超过 2 秒无新帧会拒绝保存，避免把旧画面拍成新照片。

程序优先复用正在发布彩色话题的驱动，无发布者时启动 Astra 的纯 RGB 模式。
`Ctrl+C` 会关闭预览及本程序启动的驱动。网页默认只能填写当前板端用户主目录下的保存位置。使用其他挂载盘时，可在启动时用 `--output-root` 指定允许的目录根。也可以用 `--port` 改端口。
测试使用 Windows 本地的模拟相机帧，源码尚未部署到板端。
