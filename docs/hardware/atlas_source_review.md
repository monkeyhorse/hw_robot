# Atlas ROS2 源码阅读记录

日期：2026-11-12。源码根目录：

```text
F:\WHEELTEC\1.WHEELTEC ROS机器人通用资料\7.ROS源码\ROS2源码\Humble源码\Atlas_wheeltec_ros2_src_20260901\src
```

本轮只读静态阅读：盘点 4118 个文件、103 个可解析的 `package.xml`，重点阅读启动链、底盘串口、EKF、默认导航参数、相机、循环导航及大模型执行接口，抽查骨架模块构建依赖。没有逐行审计全部第三方源码，未在 ROS/Atlas 上编译或运行，未修改厂商源码。完整包名和相对目录见 [功能包索引](atlas_source_packages.md)。下文路径均相对于上述根目录。

## 1. 工作空间组成

| 分类 | 目录/功能包 | 用途 |
|---|---|---|
| 底盘与传感器启动 | `turn_on_wheeltec_robot` | 串口、车型配置、EKF、静态 TF、相机/雷达启动 |
| 导航 | `wheeltec_robot_nav2`（ROS 包名 `wheeltec_nav2`）、`navigation2-humble`、`nav2_custom_behaviors` | 地图、导航参数、Nav2 源码及扩展 |
| 多点/路线 | `nav2_waypoint_cycle`、`wheeltec_path_follow`、`road_network_planner` | 循环目标、路径记录/跟踪、路网 |
| 建图与定位扩展 | `wheeltec_robot_slam`、`wheeltec_robot_rrt2`、`wheeltec_robot_rtab`、`auto_relocalization` | 多种 SLAM、自主探索、RTAB-Map、重定位 |
| 相机与图传 | `ros2_astra_camera-master`、`usb_cam-ros2`、`web_video_server-ros2` | RGB/深度/USB 相机及网页图传 |
| 其他传感器 | `wheeltec_lidar_ros2`、`wheeltec_imu`、`wheeltec_radar`、`wheeltec_ultrasonic`、`wheeltec_gps` | 雷达、IMU、毫米波、超声波、定位驱动 |
| 跟随与人体 | `simple_follower_ros2`、`wheeltec_robot_kcf`、`wheeltec_bodyreader` | 颜色/雷达跟随、KCF、Astra 骨架 |
| 人机交互 | `wheeltec_robot_keyboard`、`wheeltec_joy`、`qt_ros_test`、`wheeltec_mic`、`wheeltec_mic_aiui`、`tts_make_ros2` | 遥控、界面、语音 |
| 应用扩展 | `largemodel`、`interfaces`、`auto_recharge_ros2`、`wheeltec_multi` | 模型交互、消息接口、回充、多机 |

源码根目录还有 Atlas 用户路径版 `ROS2-V6.0(humble)常用指令-HwHiAiUser.txt`，后续应优先对照该文件，而不是只看通用 V5 教程。里面的命令属于厂商使用入口，本轮未执行。

## 2. 底盘启动与接口

`turn_on_wheeltec_robot/launch/turn_on_wheeltec_robot.launch.py` 组合：

```text
base_serial.launch.py              → wheeltec_robot_node
wheeltec_ekf.launch.py             → 根据运行模式选择 EKF
robot_mode_description.launch.py   → URDF、joint/state publisher、静态 TF
```

`base_serial.launch.py` 设置串口 `/dev/wheeltec_controller`、115200 波特率，机器人参考框架 `base_footprint`，读取 `config/wheeltec_param.yaml` 的车型和 IMU 等配置。

`src/wheeltec_robot.cpp` 核心逻辑：

- `Cmd_Vel_Callback()`（约第 97 行）订阅 Twist，线速度/角速度乘 1000 后拆成高低字节，组成带 BCC 的 11 字节下行帧。
- 构造函数实际订阅绝对话题 `/cmd_vel`（约第 790 行）。修改 launch 中同名配置项不应直接假设能改掉该硬编码订阅，必要时用 ROS remapping 并验证。
- `Get_Sensor_Data()`（约第 474 行）逐字节读取并分辨普通、回充和超声波帧，进行帧尾及校验处理。
- `Control()`（约第 628 行）从回传速度积分位姿、处理 IMU 并发布数据。
- 发布话题含 `odom`、`imu/data_raw`、`PowerVoltage`，另有回充状态和超声波 Range。
- 串口读取超时配置为 2000 ms；读取与回调处理位于同一控制流程，需实测串口失联时取消/停机的响应，不能据代码存在承诺时延。
- 析构函数先发底盘零速度帧，再额外发送 `0xAA ... 0xBB` 帧（含类似机械臂目标值）。须结合下位机协议核对额外帧含义和适用车型；软件退出不是物理急停证明。

## 3. 车型与 TF/EKF

`config/wheeltec_param.yaml` 当前实际值：

```yaml
car_mode: mini_mec
ultrasonic_avoid: false
lidar_type: ls_M10P_uart
imu_mode: stm32
camera_mode: astra_pro
```

这些是源码默认配置，不是已确认的实机配置。

`config/ekf.yaml` 数值配置为 10 Hz，融合 `odom` 和 `/imu/data_raw`；框架含 `map`、`odom_combined` 和 `base_footprint`。注意部分注释仍写 20 Hz，数值为准。实际 launch 按模式选用其他 EKF 文件时应继续核对所选文件。

车型描述从 `config/robot_model.yaml` 读取，再按 `{car_mode}_robot.urdf` 选择 URDF，并发布至 laser、camera_link、base_link、gyro_link 等静态变换。我们现有后端默认 `base_link`，对接前需要验证完整 TF 链，不必强制把厂商所有框架改名。

## 4. 导航启动关系及重要配置缺口

`wheeltec_robot_nav2/launch/wheeltec_nav2.launch.py` 会启动：

1. `nav2_waypoint_cycle` 循环点例程。
2. IMU 处理。
3. 底盘、EKF 和模型描述。
4. 雷达。
5. `bringup_launch.py`，进一步启动定位与导航。
6. 可选自动重定位。

默认使用真实时间，地图为 `map/WHEELTEC.yaml`。此启动文件不包含相机启动。运行项目巡检时，不要再重复启动另一套底盘/雷达；相机需按实际进程状态独立启动。正式项目入口建议不加载厂商循环点节点，避免与我们的 Action 目标竞争；该节点还包含 `/dev/tty` 键盘监听，不适合作为无终端服务的默认依赖。

**R680 参数缺口：** `robot_model.yaml` 有 `R680A_4wd_arm` 和 `R680A_mec_arm`，但本次读取的 `param/wheeltec_params` 未找到同名 `param_R680A_*.yaml`。启动代码默认按 `param_{car_mode}.yaml` 拼接。因此切换到这两种车型时，应先获取正确参数或明确指定经过适配的 `params` 文件，不能推断改车型名就可直接导航。

**默认算法与旧教程不一致：** 本次读取的 `param_mini_mec.yaml` 使用 Navfn 全局规划，局部为 RotationShim 包裹 MPPI，MPPI 配置含 `time_steps: 56`、`batch_size: 2000`。不是先前教程描述的 Smac/RPP 组合；其他车型须逐个读取。默认 footprint 约 0.27×0.222 m，显然不能直接当作 R680 尺寸。MPPI 对板端 CPU 的开销也需与推理并发实测。

该工作空间自带 `navigation2-humble` 源码和定制行为，后续编译需明确 overlay 优先级与插件版本，避免系统 apt Nav2 和源码安装混用导致插件不匹配。

## 5. 相机与视觉

`turn_on_wheeltec_robot/launch/wheeltec_camera.launch.py` 根据配置选择 Astra/大白/Gemini 或 USB 路径，并启动彩色 JPEG、深度压缩转发。彩色输入示例为 `/camera/color/image_raw`，深度为 `/camera/depth/image_raw`。实际设备的话题、编码、QoS、时间戳与深度单位需实测。

`wheeltec_bodyreader/bodyreader/CMakeLists.txt` 链接 `astra`、`astra_core`、`astra_core_api` 等 SDK 库，属于 Astra 骨架体系，不是我们 YOLO17 的即插即用替代品；相机支持和二进制架构需要确认。

本轮按文件名检索未发现 YOLO、Ascend、ACLlite 或 `.om` 模型。该结果不能证明所有源码都没有昇腾调用，但目前尚未找到本项目可直接复用的本地 NPU 检测运行器。需要继续实现 ONNX→OM 及推理适配。

2026-11-12补充：进一步检查Atlas源码ZIP中的模型扩展名和文本关键词，未找到YOLO/ONNX/OM视觉模型及对应推理入口；两个`.bin`为语音资源与ORB词典。此结论仅限本地Atlas包，不覆盖整个WHEELTEC资料库或实机系统。Orin包有`ultralytics_ros2`，X5资料有BPU YOLOv8例程；它们不能直接作为Atlas NPU产物。华为官方另有Atlas YOLOv5样例，Ultralytics官方另有YOLOv8 Ascend参考；来源、核查状态和迁移步骤统一见 [复现指南第5节](atlas_reproduction_guide.md#5-第二阶段资料路线不列入首轮验收)。网络样例尚未下载运行。

## 6. 大模型与多点例程

`largemodel/largemodel/action_service.py` 包含 NavigateToPose Action 客户端、命名目标点、当前位姿、拍照、速度控制、导航/建图进程管理及跟随功能，可参考动作组织方式。

`utils/large_model_interface.py` 使用 DashScope 与 OpenAI 兼容接口（包括阿里云兼容地址）。因此包名中的“大模型”不意味着本地 Atlas NPU 已运行大模型。部署前应明确网络与配置来源，文档不复制任何账号凭据。

该执行器还包含 `pkill` 和 subprocess 启停 ROS 功能，不建议直接纳入我们的服务管理；底盘/导航进程由统一启动入口负责。

`nav2_waypoint_cycle` 通过 `/goal_pose` 及 Action 状态列表推进目标，状态判断有 `>= STATUS_SUCCEEDED`，会把取消/失败等终态也纳入推进分支；另直接访问 `status_list[-1]`，空列表缺少保护。这是需要改进的演示代码，不能照搬为正式任务成功判据。我们继续使用现有后端的逐目标 Action 结果与取消流程。

`wheeltec_path_follow/scripts/follow_path.py` 使用 BasicNavigator，从文件读取 map 坐标下路径，含硬编码 `/home/wheeltec/...` 默认路径；Atlas 常用命令文档则使用 `/home/HwHiAiUser/...`。后续路径统一配置化，避免直接复制默认路径。

## 7. 我们项目的对接结论

- 保留厂商底盘、传感器、定位和导航底层；复用我们的 PatrolMission、Ros2Nav2Backend、检测接口与报告。
- 新增 Atlas 独立启动及配置：真实时间、相机、TF、地图、车型导航参数，默认不加载厂商循环点或大模型控制器。
- 不修改任务核心去直接访问串口，先通过 ROS Action/话题适配。
- 先跑通真实导航与采图，再接一个昇腾视觉模型；虚拟观测与仿真答案不进入实机判定。
- 上板前优先解决 R680 参数、真实 footprint/外参、速度源仲裁、串口失联响应及 SDK/插件兼容。

建议后续精读顺序：`wheeltec_param.yaml` → `robot_model.yaml` → `base_serial.launch.py`/`wheeltec_robot.cpp` → 所选车型导航 YAML/bringup → 相机启动 → 我们的硬件适配配置。第三方 Nav2 和各传感器驱动按实际所选硬件再深入，不必先修改整个工作空间。
