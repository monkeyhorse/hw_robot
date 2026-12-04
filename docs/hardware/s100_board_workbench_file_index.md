# S100 板端控制台文件路径及功能

2026-11-29 18:01（北京时间）通过 SSH 只读核对。下列路径位于 S100 的鲁班猫 4，系统用户为 `wheeltec`。核对时，本地控制台与它启动的网页控制台均在运行，网页监听 8085。

## 启动入口

| 功能 | 板端路径 | 查看位置 |
| --- | --- | --- |
| 本地视觉控制台 | `/home/wheeltec/homeguard/native_console_20261126/run_native_console.sh` | 板端 HDMI |
| 本地桌面应用入口，启动时传入 MQ-2 串口参数 | `/home/wheeltec/.local/share/applications/homeguard-native-console.desktop` | 应用列表中的「HOMEGUARD 本地视觉控制台」 |
| 网页视觉控制台，日常由本地控制台的「网页控制台」开关启停，脚本也可单独启动 | `/home/wheeltec/homeguard/vision_console_20261126_actions/run_vision_console.sh` | [网页控制台](http://192.168.0.8:8085/) |
| 独立拍照 | `/home/wheeltec/wheeltec_ros2/src/face/run_camera_capture.sh` | [拍照页](http://192.168.0.8:8082/) |
| 独立门检测 | `/home/wheeltec/homeguard/door_live_20261126/run_door_preview.sh` | [门检测页](http://192.168.0.8:8084/) |
| 早期独立人脸预览 | `/home/wheeltec/wheeltec_ros2/src/face/run_face_web.sh` | 单独排查旧版人脸预览 |

## 本地视觉控制台

| 板端文件 | 功能 |
| --- | --- |
| `/home/wheeltec/homeguard/native_console_20261126/native_console.py` | PyQt 界面、实时画面绘制、检测框、置信度加减、门窗模型选择、分辨率选择、网页开关、拍照和 MQ-2 显示 |
| `/home/wheeltec/homeguard/native_console_20261126/native_pipeline.py` | 将共用的 RGB 流接到 Qt 显示、后台推理和本地拍照 |
| `/home/wheeltec/homeguard/native_console_20261126/mq2_serial.py` | 读取 STM32 串口，处理 MQ-2 电压、告警和连接状态 |
| `/home/wheeltec/homeguard/native_console_20261126/astra_rgb_only.launch.py` | 本地端 Astra RGB 驱动配置 |
| `/home/wheeltec/homeguard/native_console_20261126/camera_capture.py` | 摄像头接入和基础拍照逻辑，包括目录、前缀与自增序号 |
| `/home/wheeltec/homeguard/native_console_20261126/rgb_stream.py` | 管理 Astra 驱动、重启相机、处理三档有效画幅并清理切换前的帧 |
| `/home/wheeltec/homeguard/native_console_20261126/rgb_control.py` | 通过本机 Unix 套接字接收网页的档位请求，并返回相机状态 |
| `/home/wheeltec/homeguard/native_console_20261126/vision_modes.py` | 模式和模型映射、置信度默认值及模型加载、释放 |
| `/home/wheeltec/homeguard/native_console_20261126/run_model.py` | YOLO RKNN 模型加载、校验、推理和后处理入口 |
| `/home/wheeltec/homeguard/native_console_20261126/rknn_yunet.py` | YuNet 人脸检测、五点和人脸 NMS |
| `/home/wheeltec/homeguard/native_console_20261126/rknn_face_identity.py` | 人脸对齐、SFace 特征提取和登记匹配 |

## 网页视觉控制台

| 板端文件 | 功能 |
| --- | --- |
| `/home/wheeltec/homeguard/vision_console_20261126_actions/console.html` | 浏览器界面、视频层、检测框、门窗模型和分辨率下拉菜单、置信度按钮及拍照设置 |
| `/home/wheeltec/homeguard/vision_console_20261126_actions/vision_console.py` | HTTP 服务与模式、分辨率、检测、置信度和拍照 API。由本地端启动时订阅本地相机，独立启动时管理 Astra |
| `/home/wheeltec/homeguard/vision_console_20261126_actions/ros_face_web.py` | 缓存最新帧、按浏览需求编码共享 MJPEG，并在切换档位时清除旧帧和检测结果 |
| `/home/wheeltec/homeguard/vision_console_20261126_actions/astra_rgb_only.launch.py` | 网页独立运行时使用的 Astra 三档 RGB 启动配置 |
| `/home/wheeltec/homeguard/vision_console_20261126_actions/camera_capture.py` | 摄像头适配和拍照处理，控制保存目录、前缀和编号 |
| `/home/wheeltec/homeguard/vision_console_20261126_actions/rgb_stream.py` | 共用三档规格与画幅处理，支持网页独立运行时切换相机 |
| `/home/wheeltec/homeguard/vision_console_20261126_actions/rgb_control.py` | 转发网页分辨率请求到本地控制台，并读取当前档位 |
| `/home/wheeltec/homeguard/vision_console_20261126_actions/vision_modes.py` | 模式和模型映射、置信度默认值及模型加载、释放 |
| `/home/wheeltec/homeguard/vision_console_20261126_actions/run_model.py` | YOLO RKNN 模型加载、校验、推理和后处理入口 |
| `/home/wheeltec/homeguard/vision_console_20261126_actions/rknn_yunet.py` | YuNet 人脸检测、五点和人脸 NMS |
| `/home/wheeltec/homeguard/vision_console_20261126_actions/rknn_face_identity.py` | 人脸对齐、SFace 特征提取和登记匹配 |
| `/home/wheeltec/homeguard/vision_console_20261126_actions/local_switch.log` | 本地开关启动网页时的服务日志，供排查端口、启动和推理错误 |

分辨率三档为 **640×480、1280×720 裁切、1280×960 全幅**。网页由本地端启动时，两边显示同一档位，任一端切换都会同步。亮灯使用金黄色框 `#ffdc62`，熄灯使用浅蓝色框 `#76bfff`。

## 共用发布目录与 NPU 模型

`/home/wheeltec/homeguard/current` 当前指向 `/home/wheeltec/homeguard/window_v8m_selector_20261129`。两套控制台各自目录中的 `models` 和 `models.json` 都链接到当前发布目录的 `rknn/` 下。

| 板端文件或目录 | 功能 |
| --- | --- |
| `/home/wheeltec/homeguard/current/rknn/models.json` | 模型注册、类别、输入规格和权重来源 |
| `/home/wheeltec/homeguard/current/rknn/perception/yolov8.py` | 检测框与姿态关键点后处理、可见框 NMS、门窗灯的开关状态去重 |
| `/home/wheeltec/homeguard/current/rknn/perception/pose_tracking.py` | 人体跟踪和疑似跌倒、持续横躺判断 |
| `/home/wheeltec/homeguard/current/rknn/perception/base.py` | 公共图像读取和检测结果类型 |
| `/home/wheeltec/homeguard/current/rknn/rknn_heads.py` | YOLO 三尺度输出解码 |
| `/home/wheeltec/homeguard/current/run_rknn.sh` 和 `/home/wheeltec/homeguard/current/rknn/run_model.py` | RKNN 单图推理入口和执行脚本 |
| `/home/wheeltec/homeguard/current/rknn/samples/` | 板端推理测试样图 |
| `/home/wheeltec/homeguard/current/deployment_sha256.json` | 发布文件的 SHA-256 清单 |

每个 `.rknn` 文件旁都有一份同名 `.rknn.json` 转换及校验清单。

| 板端模型文件 | 功能 |
| --- | --- |
| `/home/wheeltec/homeguard/current/rknn/models/door.rknn` | 门开、门关，场地版 yolov8n3 |
| `/home/wheeltec/homeguard/current/rknn/models/door_mixed.rknn` | 门开、门关，99 张网图混训版 |
| `/home/wheeltec/homeguard/current/rknn/models/door_mixed_web300.rknn` | 门开、门关，300 张网图混训版 |
| `/home/wheeltec/homeguard/current/rknn/models/window.rknn` | 窗开、窗关，默认场地版 YOLOv8n（yolov8n4） |
| `/home/wheeltec/homeguard/current/rknn/models/window_v8m.rknn` | 窗开、窗关，混入 26 张精选网图原图的 YOLOv8m 可选版 |
| `/home/wheeltec/homeguard/current/rknn/models/window_door.rknn` | 门开、门关、窗开、窗关 |
| `/home/wheeltec/homeguard/current/rknn/models/light.rknn` | 亮灯、熄灯 |
| `/home/wheeltec/homeguard/current/rknn/models/person_pose.rknn` | 人体框和 17 点骨架 |
| `/home/wheeltec/homeguard/current/rknn/models/yunet.rknn` | 人脸检测和五点定位 |
| `/home/wheeltec/homeguard/current/rknn/models/sface.rknn` | 人脸特征提取 |

## 相机、照片、环境和备份

| 板端文件或目录 | 功能 |
| --- | --- |
| `/home/wheeltec/homeguard/current/camera/astra_rgb_only.launch.py` | 当前发布目录中供独立拍照等入口使用的 Astra RGB 驱动配置 |
| `/home/wheeltec/homeguard/current/run_camera_capture.sh` | 独立拍照页在当前发布目录中的启动脚本 |
| `/home/wheeltec/homeguard/current/camera/camera_capture.html` 和 `/home/wheeltec/homeguard/current/camera/camera_capture.py` | 独立拍照页面和后端 |
| `/home/wheeltec/homeguard/door_live_20261126/door_preview.py` 和 `/home/wheeltec/homeguard/door_live_20261126/door_preview.html` | 独立门检测服务和页面 |
| `/home/wheeltec/captures/` | 两套控制台的默认照片保存根目录 |
| `/home/wheeltec/face-test-gallery.json` | 板端人脸登记库 |
| `/home/wheeltec/homeguard/current/runtime/venv` | 启动脚本使用的 Python 运行环境 |
| `/opt/ros/humble/setup.bash` 和 `/home/wheeltec/wheeltec_ros2/install/setup.bash` | ROS 2 Humble 与板端 ROS 工作区环境 |
| `/home/wheeltec/homeguard/console_nms_20261128.hXRxfiKI/rollback/` | NMS 和置信度按钮修改前的板端文件备份 |
| `/home/wheeltec/homeguard/console_light_colors_psk2iuav/` | 亮灯与熄灯框色修改前的本地及网页文件备份 |
| `/home/wheeltec/homeguard/camera_switch_20261129.F0mgGs3n/rollback/` | 本地相机接管与网页启停开关改动前备份 |
| `/home/wheeltec/homeguard/web_resolution_20261129.K6hSe6MG/rollback/` | 网页分辨率功能改动前备份 |
