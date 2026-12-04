# Atlas 实物部署环境准备分析

日期：2026-11-11。用户选择先按华为 Atlas 路线准备；暂以资料中的 Atlas 200I DK A2 为工作假设，未确认实机型号和现有软件版本。本文件是规划，不是安装或实机验证记录。

## 推荐部署分工

- Windows：源码编辑、模型训练/导出、前端构建、数据标注与报告查看。Windows 虚拟环境不能复制到 ARM 板上使用。
- 现有 Ubuntu 22.04 虚拟机：保留 Gazebo 回归；另建隔离的模型转换环境。ATC 转换可按华为文档在 Ubuntu PC/虚拟机完成，目标 SoC 必须与实机匹配。
- Atlas：厂商驱动与 ROS2/Nav2、真实地图定位、任务和报告服务、最终板端视觉推理。
- 机器人屏幕：浏览器访问上位机；项目 React 前端可在电脑构建后部署静态产物，不要求板端安装完整前端开发环境。

优先使用已正常运行的 WHEELTEC Atlas 成品镜像。Ubuntu 22.04 ARM64 + ROS2 Humble + 系统 Python 3.10 是候选部署基线，须用实机盘点结果确认。不要将普通 Ubuntu ISO 当成 Atlas 板卡镜像。

## 先准备可恢复的厂商基线

1. 记录型号、CPU 架构、RAM、存储、Ubuntu/ROS、NPU SoC、驱动、固件、CANN 及厂商源码版本。
2. 备份原系统卡、厂商工作空间、udev、网络、启动脚本和车型/传感器参数。
3. 资料中的 Atlas 专用目录只有使用手册与 Windows 制卡工具，未发现完整镜像。需从实机备份或获取对应厂商镜像，不能以制卡工具存在代替镜像就绪。
4. 厂商手册说镜像用 64G 卡制作；恢复目标卡容量需满足镜像和工具要求，同标称容量也应核对实际可用容量。
5. 网络优先使用独立有线调试或稳定局域网，固定可达地址；相机/推理/任务尽量在板上运行，电脑经 HTTP 看控制台，减少跨虚拟机 DDS 依赖。

## 软件环境分层

| 环境 | 内容 | 约束 |
|---|---|---|
| 厂商 ROS2 环境 | 底盘、雷达、相机、IMU、TF、SLAM、Nav2；rclpy/cv_bridge | 保留系统 Python、厂商驱动和配置，不全局升级 Python/NumPy/OpenCV |
| 项目任务环境 | PatrolMission、真实硬件配置、报告、FastAPI/SQLite | 优先评估系统 Python 3.10 的 `venv --system-site-packages`；安装前约束依赖，验证 cv_bridge/OpenCV ABI |
| 昇腾视觉环境 | 匹配版本的运行时及推理程序；ONNX→OM；前后处理 | 以 SoC、驱动/固件、CANN 的兼容组合为准；独立进程/环境，按需加载环境变量 |
| 电脑开发环境 | 模型训练、导出、前端构建和数据处理 | 不把 PyTorch/Ultralytics/Node 构建链全部搬上机器人 |

厂商 Atlas 手册明确写明原生镜像自带 Conda，为避免影响 ROS2 默认关闭。保持 ROS shell 不自动激活 Conda；视觉可通过独立进程接口衔接。现有 requirements 含 pip OpenCV、宽松 NumPy 范围及固定 ONNX Runtime，不能未经 ARM64/Python/ABI 验证就全部安装到厂商系统。

## 首次只读盘点命令

以下在 Atlas 登录终端执行，不包含运动、烧录、升级或安装：

```bash
cat /etc/os-release
uname -m
python3 --version
free -h
df -h
ls /opt/ros
printenv ROS_DISTRO
command -v python3
command -v conda
npu-smi info
ls /usr/local/Ascend
ip -br addr
lsusb
ls -l /dev/wheeltec*
```

个别命令不存在应记录事实，不据此立即重装。在确认 ROS 和厂商工作空间路径后 source 对应环境，再只读查看 `ros2 doctor --report`、`ros2 node list`、`ros2 topic list -t`、`ros2 action list -t`、TF 和相机 QoS。无节点时，列表为空不表示安装失败。硬件上电前先按随货手册核对使能和自动移动自检行为。

## 当前仓库必须补齐的实机部署工作

1. 复用 `robotclaw/ros2_nav2_backend.py` 的 NavigateToPose、TF、采图与取消能力，新增独立 Atlas 配置；真实运行 `use_sim_time=false`。
2. 核对 Action、相机话题/QoS、底盘速度话题、map/odom/base 坐标系、图像编码和时间戳。`/camera/color/image_raw` 只是厂商示例。
3. 新增实机任务入口和控制台模式。当前 `operator_ui/worker.py` 写死仿真时间、Gazebo 相机，并只允许虚拟观测；`service.py` 依赖仿真场景预设，不能整套直接用于实物。
4. 实机模式拒绝 gazebo_virtual_risk 和模型状态回读，缺失传感器/模型时明确 UNKNOWN/UNCERTAIN；为真实视觉结果接入 detector/observation 边界。
5. 重建真实场地地图、机器人 footprint、雷达/相机外参和主/备用观察位；不复用 TurtleBot/Gazebo 的碰撞尺寸、地图坐标和材质检测阈值。
6. 取消与软件零速度不能代替物理急停。核对底盘失联看门狗、速度源仲裁、Nav2 取消后停止行为，防止遥控或其他节点继续发速度。

## 昇腾视觉迁移顺序

2026-11-12整合更新：详细的本地视觉资料、官方例程、V0–V5验收与编译路线统一见 [实物复现资料指南第5节](atlas_reproduction_guide.md#5-第二阶段资料路线不列入首轮验收)。先完成首轮导航采图，再用华为官方YOLOv5例程检查推理通路，随后迁移现有YOLOv8n/姿态。本地Atlas源码未附YOLO，不代表华为官方没有配套例程；实机预装样例仍待检查。当前Ultralytics提供Ascend集成参考，是否复用取决于与原厂CANN和项目依赖的兼容验证，不直接全局升级。

Python源码部署不需要交叉编译；C++初期优先板端本机编译，必要时才规划PC→ARM64工具链和sysroot。SSH执行板端colcon仍是本机编译；ONNX→OM属于独立的模型转换环节。

先选择最小闭环需要的一个轻量模型，不把 YOLO、姿态、人脸和 CLIP 同时迁移。可先评估现有 YOLOv8n 检测/姿态基线，家庭状态仍需专用数据和验证。

先在电脑固化 ONNX 输入输出、预处理、NMS/关键点解码和基准样本；再按板卡 SoC 与 CANN 版本执行 ATC→OM，使用匹配的 AscendCL/推理接口接入。转换成功后，比较相同图像输出，再测板端耗时、内存、温度和导航并发负载。不能因为安装 onnxruntime 就称为已使用昇腾 NPU。

CPU ONNX 或电脑推理可作为早期联调候选，须实测可安装性与性能；若有临时异机推理，报告需明确推理位置，断网不得返回正常结果。最终部署位置还应核对赛事当期执行约束。

## 阶段验收

| 阶段 | 完成依据 |
|---|---|
| E0 配置和恢复 | 版本清单、可恢复备份、镜像来源、板卡和传感器身份明确 |
| E1 厂商底层 | 原厂相机/雷达/IMU数据有效；受控低速运动、里程计、物理停机和失联行为验证 |
| E2 真实导航 | 真实地图定位、一个目标点成功，取消、不可达和障碍响应有运行证据 |
| E3 项目闭环 | 同一 PatrolMission 完成到点、真实采图、结果记录与 HTML 报告；可先只采集，结论保持未评估 |
| E4 真实风险 | 一个真实视觉目标的正常/异常/遮挡案例与主动换位复核；独立测试数据 |
| E5 集成展示 | 多点巡检、板端推理、屏幕告警、语音、故障恢复与持续运行实测 |

按项目现有策略，视觉优先，燃气/烟雾传感器后置；六类仿真流程不能直接转成六类真实感知成果。语音/屏幕可在闭环稳定后接入，OpenClaw 作为后续交互选项，不设为首轮环境依赖。

## 资料依据

- 本地：WHEELTEC《昇腾Atlas 200I DK A2开发者套件使用手册》（V2.0，2026-07-14）、Atlas Humble 源码包及本项目适配器/worker/依赖文件。
- 华为官方《Atlas 200I DK A2 开发者套件：转换模型》（23.0.RC3，2025-09-11）：https://www.hiascend.com/doc_center/source/zh/Atlas200IDKA2DeveloperKit/23.0.RC2/Application%20Development%20Guide/tmuacop/%E8%BD%AC%E6%8D%A2%E6%A8%A1%E5%9E%8B.pdf

本轮仅分析并新增文档，未安装/修改环境、未连接实机、未改变功能，未运行功能测试。
