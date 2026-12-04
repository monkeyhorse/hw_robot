# HOMEGUARD 工作台文件索引

核对日期为 2026-11-28。这里的「工作台」涵盖 S100 本地和网页视觉控制台、Ubuntu/Gazebo 巡检上位机、Windows 视觉验证工具，以及它们直接使用的启动脚本、依赖、模型和运行记录。板端路径通过 SSH 只读核对。

## 常用入口

| 要做什么 | 启动入口 | 界面 |
| --- | --- | --- |
| 在机器人 HDMI 上看画面、检测、拍照或查看 MQ-2 | 板端 `/home/wheeltec/homeguard/native_console_20261126/run_native_console.sh` | 「HOMEGUARD 本地视觉控制台」 |
| 在电脑浏览器看 S100 实时画面、检测和拍照 | 板端 `/home/wheeltec/homeguard/vision_console_20261126_actions/run_vision_console.sh` | [S100 网页视觉控制台](http://192.168.0.8:8085/) |
| 在 Ubuntu/Gazebo 启动巡检、看地图、轨迹、告警和报告 | Ubuntu 项目副本中的 `~/hw_soft_robot/scripts/run_operator.sh` | Ubuntu 虚拟机的 8000 端口 |
| 在 Windows 导入图片或视频做视觉验证 | [run_pc_vision_console.bat](E:/hw/soft/robot/scripts/run_pc_vision_console.bat) | [Windows 视觉验证工具](http://127.0.0.1:8001/) |

板端启动参数、分辨率和单独测试的命令集中在 [S100 项目启动命令](E:/hw/soft/robot/docs/hardware/s100_project_commands.md)。

## S100 双端视觉控制台

### 界面与启动

| 功能 | Windows 源文件 | 板端运行文件 |
| --- | --- | --- |
| Qt 侧栏、实时画面、检测框、置信度、拍照和 MQ-2 状态 | [native_console.py](E:/hw/soft/robot/deliverables/s100_rknn_20261123/native_console/native_console.py) | `/home/wheeltec/homeguard/native_console_20261126/native_console.py` |
| 最新帧缓冲、相机分辨率切换、后台推理和拍照取帧 | [native_pipeline.py](E:/hw/soft/robot/deliverables/s100_rknn_20261123/native_console/native_pipeline.py) | `/home/wheeltec/homeguard/native_console_20261126/native_pipeline.py` |
| 读取 STM32 的 MQ-2 串口数据，输出电压、告警和传感器状态 | [mq2_serial.py](E:/hw/soft/robot/deliverables/s100_rknn_20261123/native_console/mq2_serial.py) | `/home/wheeltec/homeguard/native_console_20261126/mq2_serial.py` |
| Qt 启动脚本，载入 ROS 2 环境、板端 Python 和 Wayland 参数 | [run_native_console.sh](E:/hw/soft/robot/deliverables/s100_rknn_20261123/native_console/run_native_console.sh) | `/home/wheeltec/homeguard/native_console_20261126/run_native_console.sh` |
| Linux 桌面应用入口，当前会传入 MQ-2 串口参数 |  | `/home/wheeltec/.local/share/applications/homeguard-native-console.desktop` |
| 网页布局、视频层、Canvas 检测框、置信度控件和拍照设置 | [console.html](E:/hw/soft/robot/deliverables/s100_rknn_20261123/vision_console/console.html) | `/home/wheeltec/homeguard/vision_console_20261126_actions/console.html` |
| 网页 HTTP 服务、模式控制、检测结果和拍照 API | [vision_console.py](E:/hw/soft/robot/deliverables/s100_rknn_20261123/vision_console/vision_console.py) | `/home/wheeltec/homeguard/vision_console_20261126_actions/vision_console.py` |
| 网页启动脚本，指定模型、Astra 相机和 ROS 环境 | [run_vision_console.sh](E:/hw/soft/robot/deliverables/s100_rknn_20261123/vision_console/run_vision_console.sh) | `/home/wheeltec/homeguard/vision_console_20261126_actions/run_vision_console.sh` |
| 两端共用的模式表、门模型选择、模型加载和释放、置信度默认值 | [vision_modes.py](E:/hw/soft/robot/deliverables/s100_rknn_20261123/vision_console/vision_modes.py) | 两套板端控制台目录各有一份 `vision_modes.py` |

灯具框色在 `native_console.py` 和 `console.html`，亮灯金黄色 `#ffdc62`，熄灯浅蓝色 `#76bfff`。置信度「−」「+」按钮在同两个界面文件，阈值配置在 `vision_modes.py`。

### 相机、拍照和传感器

| 功能 | Windows 源文件 | 板端文件或位置 |
| --- | --- | --- |
| Astra RGB 驱动启动配置 | [astra_rgb_only.launch.py](E:/hw/soft/robot/deliverables/face_preview_optimized_20261121/astra_rgb_only.launch.py) | 本地端用 `/home/wheeltec/homeguard/native_console_20261126/astra_rgb_only.launch.py`，网页端用 `/home/wheeltec/homeguard/current/camera/astra_rgb_only.launch.py` |
| RGB 接入、MJPEG 共享预览和网页流处理 | [ros_face_web.py](E:/hw/soft/robot/deliverables/face_preview_optimized_20261121/ros_face_web.py) | `/home/wheeltec/homeguard/vision_console_20261126_actions/ros_face_web.py`，独立相机页另有 `/home/wheeltec/homeguard/current/camera/ros_face_web.py` |
| 照片保存、目录约束、文件名前缀和序号 | [camera_capture.py](E:/hw/soft/robot/deliverables/face_preview_optimized_20261121/camera_capture.py) | 两套板端控制台目录和 `/home/wheeltec/homeguard/current/camera/` 均有 `camera_capture.py` |
| 拍照产物目录 | Windows 上已导入的照片可查 [data/captures](E:/hw/soft/robot/data/captures) | `/home/wheeltec/captures/` |
| 人脸登记库 |  | `/home/wheeltec/face-test-gallery.json` |
| MQ-2 模块采样、阈值与串口遥测固件 | [Core/Src/main.c](E:/hw/soft/robot/STM32/f103cbt6/Core/Src/main.c)、[CubeMX 配置](E:/hw/soft/robot/STM32/f103cbt6/f103cbt6.ioc) | STM32 固件通过 USB 串口向板端 `mq2_serial.py` 提供数据 |

### 模型、解码和运行环境

板端 `/home/wheeltec/homeguard/current` 当前指向 `/home/wheeltec/homeguard/door_mixed_web300_20261128`。两套控制台目录的 `models` 和 `models.json` 均链接到 `current/rknn/` 下的对应位置。

| 功能 | Windows 源文件或目录 | 板端位置 |
| --- | --- | --- |
| 模型注册、尺寸、类别和模型来源 | [本地基础 models.json](E:/hw/soft/robot/deliverables/s100_rknn_20261123/models.json)、[当前发布清单](E:/hw/soft/robot/deliverables/s100_door_mixed_web300_20261128/models.json) | `/home/wheeltec/homeguard/current/rknn/models.json` |
| RKNN 权重校验、推理和后端加载 | [run_model.py](E:/hw/soft/robot/deliverables/s100_rknn_20261123/run_model.py) | 两套控制台各用本目录的 `run_model.py`，单图测试另用 `/home/wheeltec/homeguard/current/rknn/run_model.py` |
| 三尺度检测头解码 | [rknn_heads.py](E:/hw/soft/robot/deliverables/s100_rknn_20261123/rknn_heads.py) | `/home/wheeltec/homeguard/current/rknn/rknn_heads.py` |
| YOLO 检测框、姿态关键点、可见框 NMS 与开关状态互斥 | [板端打包源 yolov8.py](E:/hw/soft/robot/deliverables/s100_rknn_20261123/perception/yolov8.py)、[工程共用 yolov8.py](E:/hw/soft/robot/perception/yolov8.py) | `/home/wheeltec/homeguard/current/rknn/perception/yolov8.py` |
| 感知基类、公共图像读取与检测结果类型 | [base.py](E:/hw/soft/robot/deliverables/s100_rknn_20261123/perception/base.py) | `/home/wheeltec/homeguard/current/rknn/perception/base.py` |
| 持续跟踪人体并判断疑似跌倒或横躺 | [pose_tracking.py](E:/hw/soft/robot/perception/pose_tracking.py) | `/home/wheeltec/homeguard/current/rknn/perception/pose_tracking.py` |
| YuNet 人脸框、五点和人脸 NMS | [rknn_yunet.py](E:/hw/soft/robot/deliverables/s100_rknn_20261123/rknn_yunet.py) | 两套控制台均有本地副本，`/home/wheeltec/homeguard/current/rknn/rknn_yunet.py` 另有一份 |
| SFace 对齐、特征提取和登记匹配 | [rknn_face_identity.py](E:/hw/soft/robot/deliverables/s100_rknn_20261123/rknn_face_identity.py) | 两套板端控制台目录各有一份 `rknn_face_identity.py` |
| 生成 RK3588 模型和转换清单 | [compile_rknn.py](E:/hw/soft/robot/deliverables/s100_rknn_20261123/compile_rknn.py)、[compile_yunet.py](E:/hw/soft/robot/deliverables/s100_rknn_20261123/compile_yunet.py)、[compile_sface.py](E:/hw/soft/robot/deliverables/s100_rknn_20261123/compile_sface.py) | 生成产物放至 `/home/wheeltec/homeguard/current/rknn/models/` |
| 板端 Python、ROS 发行版和厂商工作区环境 |  | `/home/wheeltec/homeguard/current/runtime/venv`、`/opt/ros/humble/setup.bash`、`/home/wheeltec/wheeltec_ros2/install/setup.bash` |
| 单图推理入口、样图与发布哈希 |  | `/home/wheeltec/homeguard/current/run_rknn.sh`、`/home/wheeltec/homeguard/current/rknn/samples/`、`/home/wheeltec/homeguard/current/deployment_sha256.json` |

以下九个模型均位于板端 `/home/wheeltec/homeguard/current/rknn/models/`，每份 `.rknn` 对应一份同名 `.rknn.json` 校验清单。在 Windows 修改模型时优先使用下表对应版本的交付目录。

| 板端模型文件 | 用途 | Windows 交付文件 |
| --- | --- | --- |
| `door.rknn` | 门开、门关，场地版 | [yolov8n3 场地版](E:/hw/soft/robot/deliverables/s100_door_yolov8n3_20261127/models/door.rknn) |
| `door_mixed.rknn` | 门开、门关，99 张网图混训版 | [99 张混训版](E:/hw/soft/robot/deliverables/s100_door_mixed_20261127/models/door_mixed.rknn) |
| `door_mixed_web300.rknn` | 门开、门关，300 张网图混训版 | [300 张混训版](E:/hw/soft/robot/deliverables/s100_door_mixed_web300_20261128/models/door_mixed_web300.rknn) |
| `window.rknn` | 窗开、窗关，板端现用 yolov8n4 | [yolov8n4 窗户版](E:/hw/soft/robot/deliverables/s100_window_yolov8n4_20261127/models/window.rknn) |
| `window_door.rknn` | 门窗四类 | [门窗权重](E:/hw/soft/robot/deliverables/s100_rknn_20261123/models/window_door.rknn) |
| `light.rknn` | 亮灯、熄灯 | [灯具权重](E:/hw/soft/robot/deliverables/s100_light_roboflow_20261128/models/light.rknn) |
| `person_pose.rknn` | 人体框和 17 个姿态关键点 | [人体姿态权重](E:/hw/soft/robot/deliverables/s100_rknn_20261123/models/person_pose.rknn) |
| `yunet.rknn` | 人脸检测和五点定位 | [YuNet 权重](E:/hw/soft/robot/deliverables/s100_rknn_20261123/models/yunet.rknn) |
| `sface.rknn` | 人脸特征提取 | [SFace 权重](E:/hw/soft/robot/deliverables/s100_rknn_20261123/models/sface.rknn) |

### 独立页面、测试与回退

| 用途 | 路径 |
| --- | --- |
| 独立拍照页，默认 8082。板端 ROS 工作区入口转发到 `current/run_camera_capture.sh`，页面和后端由 `current/camera/` 提供 | 板端 `/home/wheeltec/wheeltec_ros2/src/face/run_camera_capture.sh`，Windows 源文件 [run_camera_capture.sh](E:/hw/soft/robot/deliverables/face_preview_optimized_20261121/run_camera_capture.sh) 和 [camera_capture.html](E:/hw/soft/robot/deliverables/face_preview_optimized_20261121/camera_capture.html) |
| 独立门检测页，默认 8084，包含 `run_door_preview.sh`、`door_preview.py` 和 `door_preview.html` | 板端 `/home/wheeltec/homeguard/door_live_20261126/`，Windows 源目录 [door_live](E:/hw/soft/robot/deliverables/s100_rknn_20261123/door_live) |
| 独立人脸预览及早期版本，包含 `run_face_web.sh`、`ros_face_web.py` 和 `face_preview.html` | 板端 `/home/wheeltec/wheeltec_ros2/src/face/`，Windows 备份 [优化版](E:/hw/soft/robot/deliverables/face_preview_optimized_20261121) 和 [早期版](E:/hw/soft/robot/deliverables/face_board_backup_20261121) |
| NMS、两端置信度按钮的回放记录与板端安装清单 | [s100_console_nms_20261128](E:/hw/soft/robot/runs/s100_console_nms_20261128) |
| YOLO 去重、姿态逻辑与 MQ-2 遥测回归测试 | [test_yolov8.py](E:/hw/soft/robot/tests/test_yolov8.py)、[test_console_fall_tracking.py](E:/hw/soft/robot/tests/test_console_fall_tracking.py)、[test_mq2_serial.py](E:/hw/soft/robot/tests/test_mq2_serial.py) |
| 涉及 NMS 的替换前文件备份 | 板端 `/home/wheeltec/homeguard/console_nms_20261128.hXRxfiKI/rollback/` |
| 亮灯／熄灯框色修改前的 Qt 和网页文件备份 | 板端 `/home/wheeltec/homeguard/console_light_colors_psk2iuav/` |

## Ubuntu/Gazebo 巡检上位机

下表是 Windows 工程里的源文件路径。Ubuntu 启动后使用该机器的 8000 端口。项目根目录的 [打开巡检控制台.url](E:/hw/soft/robot/打开巡检控制台.url) 保存的是旧 VM 地址，连接时以实际 VM 地址为准。

| 功能 | 文件 |
| --- | --- |
| 启动 FastAPI，检查端口，载入仿真网络配置与 Python 依赖 | [run_operator.sh](E:/hw/soft/robot/scripts/run_operator.sh)、[check_operator_port.py](E:/hw/soft/robot/scripts/check_operator_port.py)、[requirements-ui.txt](E:/hw/soft/robot/requirements-ui.txt) |
| 启动或重连 Gazebo 查看器、等待世界就绪 | [open_sim_view.sh](E:/hw/soft/robot/scripts/open_sim_view.sh)、[ensure_operator_world.py](E:/hw/soft/robot/scripts/ensure_operator_world.py) |
| Gazebo 世界入口、任务列表、地图布局和场景预设应用 | [launch_home_sim.sh](E:/hw/soft/robot/scripts/launch_home_sim.sh)、[scenarios.json](E:/hw/soft/robot/simulation/scenarios.json)、[layout.json](E:/hw/soft/robot/simulation/home/layout.json)、[apply_preset.py](E:/hw/soft/robot/simulation/apply_preset.py)、[场景文件目录](E:/hw/soft/robot/simulation/home) |
| REST、WebSocket、进程管理、场景预设、事件和历史数据库 | [service.py](E:/hw/soft/robot/operator_ui/service.py) |
| 执行巡检及采图、收集遥测、处理取消，调用巡检核心和 ROS 适配器 | [worker.py](E:/hw/soft/robot/operator_ui/worker.py)、[patrol.py](E:/hw/soft/robot/mission/patrol.py)、[ros2_nav2_backend.py](E:/hw/soft/robot/robotclaw/ros2_nav2_backend.py) |
| 汇总任务结果和风险状态 | [global_report.py](E:/hw/soft/robot/operator_ui/global_report.py) |
| React 外壳、错误处理、地图、任务状态和主样式 | [index.html](E:/hw/soft/robot/operator_ui/web/index.html)、[main.tsx](E:/hw/soft/robot/operator_ui/web/src/main.tsx)、[App.tsx](E:/hw/soft/robot/operator_ui/web/src/App.tsx)、[style.css](E:/hw/soft/robot/operator_ui/web/src/style.css) |
| 场景方案、风险状态设置、按观察点展示证据和回放 | [PresetPanel.tsx](E:/hw/soft/robot/operator_ui/web/src/PresetPanel.tsx)、[RiskControls.tsx](E:/hw/soft/robot/operator_ui/web/src/RiskControls.tsx)、[ObservationEvidence.tsx](E:/hw/soft/robot/operator_ui/web/src/ObservationEvidence.tsx)、[replay.tsx](E:/hw/soft/robot/operator_ui/web/src/replay.tsx) |
| npm 依赖锁定、TypeScript 配置和构建产物 | [package.json](E:/hw/soft/robot/operator_ui/web/package.json)、[package-lock.json](E:/hw/soft/robot/operator_ui/web/package-lock.json)、[tsconfig.json](E:/hw/soft/robot/operator_ui/web/tsconfig.json)、[dist](E:/hw/soft/robot/operator_ui/web/dist) |
| 前后端回归测试与操作说明 | [App.test.tsx](E:/hw/soft/robot/operator_ui/web/src/App.test.tsx)、[test_operator.py](E:/hw/soft/robot/tests/test_operator.py)、[test_presets.py](E:/hw/soft/robot/tests/test_presets.py)、[上位机文档](E:/hw/soft/robot/docs/operator_console.md) |

Ubuntu 运行后，`~/hw_soft_robot/runs/operator/` 保存 `history.sqlite`、`world.log` 和各任务目录。单次任务目录内有进度和巡检报告。

## Windows 视觉验证工具

| 功能 | 文件 |
| --- | --- |
| Windows 启动入口和 FastAPI 服务入口 | [run_pc_vision_console.bat](E:/hw/soft/robot/scripts/run_pc_vision_console.bat)、[run_pc_vision_console.ps1](E:/hw/soft/robot/scripts/run_pc_vision_console.ps1)、[serve_pc_vision.py](E:/hw/soft/robot/scripts/serve_pc_vision.py) |
| 上传、任务提交与取消、人脸登记、状态参考样本接口 | [service.py](E:/hw/soft/robot/pc_vision/service.py) |
| 验证任务执行、帧记录、录像和报告 | [session.py](E:/hw/soft/robot/pc_vision/session.py) |
| 网页和交互，含检测区域选择、状态参考样本和人脸预览 | [web.html](E:/hw/soft/robot/pc_vision/web.html)、[controls.js](E:/hw/soft/robot/pc_vision/controls.js) |
| 场景视觉流程、状态参考匹配和人脸登记处理 | [scene_vision.py](E:/hw/soft/robot/perception/scene_vision.py)、[visual_state.py](E:/hw/soft/robot/perception/visual_state.py)、[face_identity.py](E:/hw/soft/robot/perception/face_identity.py) |
| 小型／增强 ONNX 推理配置、模型目录和命令行入口 | [vision_profiles.json](E:/hw/soft/robot/configs/vision_profiles.json)、[models/yolov8](E:/hw/soft/robot/models/yolov8)、[run_pc_vision.py](E:/hw/soft/robot/scripts/run_pc_vision.py) |
| Python 依赖、API 和任务测试、使用说明 | [requirements-pc-vision.txt](E:/hw/soft/robot/requirements-pc-vision.txt)、[requirements-pc-vision-dev.txt](E:/hw/soft/robot/requirements-pc-vision-dev.txt)、[test_pc_vision_api.py](E:/hw/soft/robot/tests/test_pc_vision_api.py)、[test_pc_vision.py](E:/hw/soft/robot/tests/test_pc_vision.py)、[电脑视觉验证说明](E:/hw/soft/robot/docs/pc_vision_validation.md) |

运行证据在 [runs/pc-vision](E:/hw/soft/robot/runs/pc-vision)。Windows 端的本地人脸、状态参考库按功能写入 `E:/hw/soft/robot/runs/private_vision/face_gallery.json` 和 `E:/hw/soft/robot/runs/private_vision/state_gallery.json`。
