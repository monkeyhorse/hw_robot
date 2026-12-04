# WHEELTEC 实际硬件平台资料初读记录

记录日期：2026-11-11。资料位置：`F:\WHEELTEC`。用户明确说明这是本项目实际硬件平台资料，后续硬件适配以此为资料入口。

## 外部资料存放约定（2026-11-12 更新）

- **项目工程根目录：`E:\hw\soft\robot`。**
- **硬件原始资料根目录：`F:\WHEELTEC`。** 因存储空间原因，资料放在 F 盘，属于本项目的外部参考资料，不在工程目录内。
- 后续查阅硬件、驱动、ROS、Atlas 或厂商例程时，先查看本文和索引，再去 F 盘读取对应原件；不要因工程目录内没有厂商资料就判断资料缺失。
- 工程内保留索引和分析记录，无需将整个约 56.76 GiB 的资料库复制到工程、提交包或版本库。需要解压源码时，只处理与当前任务相关的包。
- 跨设备交接或 F 盘未挂载时，先确认资料盘位置；CSV 中的 `path` 是相对于 `F:\WHEELTEC` 的路径。若资料迁移，应更新本文、`AGENTS.md` 及交接文档中的入口。
- 文件数量、大小和阅读状态是 2026-11-11 的盘点快照；查阅时以 F 盘当前实际文件为准。`tmp/wheeltec_review/` 是临时提取文本，可能清理，不作为唯一资料来源。

### 按需求查找

| 需要的内容 | F 盘位置（相对于 `F:\WHEELTEC`） |
|---|---|
| 厂商总说明与阅读路径 | 根目录 `！readme先看我！_如何快速部署使用产品_资料说明_ROS大型科研机器人.txt` |
| S100 差速车型接线 | `1.WHEELTEC ROS机器人通用资料\1.ROS机器人整体介绍\2.ROS机器人电气连接介绍\S300-S100 ROS机器人电气连接图.jpg`（示例主控 Orin Nano 4G） |
| S100 模型、导航与回充 | [S100 查阅索引](s100_materials.md)，对应车型 `S100_diff` |
| 瑞芯微板卡候选资料 | `1.WHEELTEC ROS机器人通用资料\9.ROS主控软硬件与镜像资料\鲁班猫4`，适用性待完整板卡型号确认 |
| Atlas 使用、备份与烧录说明 | `1.WHEELTEC ROS机器人通用资料\9.ROS主控软硬件与镜像资料\华为Atlas` |
| Atlas 配套 ROS2 源码 | `1.WHEELTEC ROS机器人通用资料\7.ROS源码\ROS2源码\Humble源码\Atlas_wheeltec_ros2_src_20260901.zip` |
| ROS2 编程、通信、导航、相机及进阶教程 | `1.WHEELTEC ROS机器人通用资料\6.ROS2系列教程` |
| 多点导航例程 | 上述 ROS2 教程的 `2.ROS2机器人应用视频教程：上手使用、雷达与2D导航\8.ROS2 多点导航\nav2_waypoint_cycle.zip` |
| 串口/CAN 协议和运动学 | `1.WHEELTEC ROS机器人通用资料\2.运动底盘的控制与运动学解析` |
| OpenClaw 控制 SDK | `1.WHEELTEC ROS机器人通用资料\10.OpenClaw安装和部署教程\2.openclaw适配相关SDK\robot-controller_ROS2.zip` |
| R680 接线、故障排查、STM32 源码及原理图 | `2.WHEELTEC R680 ROS大型科研机器人系列底盘资料` |

### 工程内相关记录

- [S100资料与源码查阅索引](s100_materials.md)：2026-11-18按新赛事产品图补查S100共用接线、模型、导航与回充配置；区分Orin接线示例及待确认的RK3588配置，附多主控ZIP清单和参数差异。
- [采集部署准备包使用说明](collection_quickstart.md)：已实现独立运行入口、待填Atlas配置、只读盘点、取消和报告、源码打包及视觉CPU基准；Windows测试已通过，ROS/Gazebo实跑和Atlas验收待执行。
- [视觉例程与编译路线整合](atlas_reproduction_guide.md#5-第二阶段资料路线不列入首轮验收)：区分本地Atlas包、Orin/X5示例与华为官方YOLO例程，记录YOLOv8昇腾迁移、验证顺序及交叉编译边界；网络参考不属于已下载原件。
- [Atlas 实物复现资料指南](atlas_reproduction_guide.md)：按硬件盘点、原厂功能、建图定位、导航、多点采图及报告组织资料、源码入口、版本差异与验收证据；当前为资料准备，尚未实机验收。
- [Atlas 解压源码阅读记录](atlas_source_review.md)：启动链、通信接口、导航配置缺口和项目复用建议；[功能包索引](atlas_source_packages.md)列出 103 个 ROS 功能包。
- [完整文件清单](wheeltec_files.csv)：按文件名或关键词检索，再拼接 F 盘根路径打开原件。
- [重点手册阅读索引](wheeltec_reading_index.md)：原始文件路径、页数和提取状态。
- [Atlas 环境准备分析](atlas_environment_plan.md)：部署分工、依赖隔离及阶段验收规划。

PowerShell 查找示例（只读）：

```powershell
Test-Path -LiteralPath 'F:\WHEELTEC'
Import-Csv -LiteralPath 'E:\hw\soft\robot\docs\hardware\wheeltec_files.csv' |
    Where-Object { $_.path -match 'Atlas|多点导航|串口' } |
    Select-Object path
```

## 阅读范围与证据边界

本次完成全目录盘点、根目录说明及厂商目录说明阅读，并对 ROS2、串口/CAN、底盘开发和 OpenClaw 重点文档建立文本索引、按主题初读；重点核读通信、导航、相机文档。R680 随货扫描手册已查看全部两页。只读检查 Atlas/Orin Humble 源码包目录，抽查 Atlas 配置和相机启动代码。

这是一轮资料概览，不表示已经逐页精读全部 371 份 PDF、观看全部视频或审计所有源码。未安装厂商程序、未烧录固件、未连接或控制实机。资料所列能力不等于项目已经实现或实机已经验证。

完整文件清单见 [wheeltec_files.csv](wheeltec_files.csv)，含相对路径、字节数和扩展名；重点手册及提取状态见 [wheeltec_reading_index.md](wheeltec_reading_index.md)。提取文本留在项目 `tmp/wheeltec_review/`，为可重新生成的临时阅读资料。

## 总体规模

实际递归枚举共 **1496 个文件，约 56.76 GiB**（包含隐藏或被搜索工具忽略的文件，因此比普通 `rg --files` 的 1472 项更完整）。其中 PDF 371 份、ZIP 233 个、TXT 192 份、MP4 171 个、Python 文件 69 个、HEX 22 个；另有 RAR、安装工具、图片、配置、ROS bag 等。部分文件后缀为 `.下载`，不可当作完整可用资源。

厂商自带目录清单有旧名称与缺项，以实际文件盘点为准。

## 一、ROS 机器人通用资料

以下路径均相对于 `F:\WHEELTEC\1.WHEELTEC ROS机器人通用资料`。

| 目录 | 内容 | 对本项目的用途 |
|---|---|---|
| `1.ROS机器人整体介绍` | 系统组成、电气连接、接线 PDF、底盘原理、导航机器人搭建 | 确认上下位机、传感器和供电关系 |
| `2.运动底盘的控制与运动学解析` | APP、PS2/USB、多模手柄、航模遥控、串口、CAN；差速、阿克曼、麦轮、四驱、全向、四轮四转等运动学 | 底盘调试与运动接口依据，车型要与实机匹配 |
| `3.STM32底层源码讲解教程` | STM32 基础、电机与 PID、OLED/IMU/ADC/编码器例程、FreeRTOS、初始化、车型选择、自检、遥控、烧录及参数生效 | 下位机诊断和必要的固件开发 |
| `4.ROS相关的ubuntu基础教程` | VMware、Linux、SSH、VNC、NFS、网络、热点、静态 IP、自启动 | 主控部署与远程开发 |
| `5.ROS1系列教程` | 基础、底盘、雷达建图导航、相机、SLAM 原理、视觉、语音、深度学习、仿真及扩展功能 | 旧版本参考，不能直接混用 ROS2 命令 |
| `6.ROS2系列教程` | ROS2 编程、TF/URDF、STM32 通信、建图、Nav2、多点导航、相机、图传、语音、深度学习和 AI 多模态 | 当前项目硬件迁移的主要阅读路径 |
| `7.ROS源码` | ROS1 Melodic/Noetic；ROS2 Foxy/Galactic/Humble；S300 专用代码 | 选择与主控及系统匹配的源码包 |
| `8.软件与驱动` | 烧录工具、ROS APP、蓝牙 APP、镜像烧录工具及驱动 | 辅助部署；本次未运行 |
| `9.ROS主控软硬件与镜像资料` | RDK X3/X5、华为 Atlas、树莓派 4B/5、Jetson/Orin、鲁班猫、USB Hub；硬件手册、镜像说明、烧录/备份及设备树等 | 主控平台依据；包含多种备选，不代表实机全都具备 |
| `10.OpenClaw安装和部署教程` | 安装、应用、AI 机器人中间件、QQBot 接入；`robot-controller_ROS2.zip`、KCF 模型包 | 后续自然语言控制与任务编排参考 |

ROS2 进阶资料还包含自动回充、自主探索、路径跟踪、RTAB-Map、ORB、相机标定、毫米波雷达、自动重定位、GNSS 无地图导航、超声波避障、路网及 Autoware 等。它们是资料覆盖范围，需要对应硬件和部署条件。

## 二、R680 大型科研机器人底盘资料

以下路径相对于 `F:\WHEELTEC\2.WHEELTEC R680 ROS大型科研机器人系列底盘资料`。

| 目录/文件 | 内容 |
|---|---|
| `R680随货手册_2026.9.7.pdf` | 两页扫描快速手册：开机、电压、使能/电源开关、多模手柄及充电说明 |
| `1.硬件说明与底盘问题排查` | 硬件说明、车型接线、OLED、测试代码、阿克曼转向异常、自组底盘、拆装、走直线问题 |
| `2.运动底盘开发手册` | 34 页 STM32 手册：控制器/驱动、电机编码器、底盘坐标、IMU、运动学、PI 控制、流程图、烧录及维护 |
| `3.STM32运动底盘源码` | C50C 默认程序、霍尔编码器特殊版、开环版、8 驱麦轮专用代码、车型 HEX；C50A/B 等旧版源码；烧录软件 |
| `4.芯片数据手册与原理图` | C50C 主控及不同板版本原理图/资源分配、STM32F407VET6、串口转换、CAN、姿态传感器、电机驱动、蓝牙与旧板资料 |
| `5.USB一键下载与蓝牙无烧录教程` | USB 下载、无线烧录说明和配套工具 |

底盘开发手册介绍 C50C、STM32F407VET6、外置 D50A 双路电机驱动和 ICM20948；资料也保留旧板与旧 IMU。最终板卡型号、PCB 版本和编码器类型须核对实物，不能仅凭目录锁定。

随货手册特别提示：开机约 10 秒可能自动向前移动约 15 cm 自检；手册标注低于 20 V 应先充电，并说明使能开关按下失能、弹起使能。此处记录厂商说明，实机操作前仍需核对实际开关标识及电池规格。

## 三、已核读的适配入口

### ROS2 与 STM32

依据 `ROS2-WHEELTEC机器人的ROS和STM32通信过程_20251208.pdf`：

- ROS 主控通过 USB/串口与 STM32 通信；`turn_on_wheeltec_robot` 包负责指令下发和状态回传。
- 文档示例用固定别名 `/dev/wheeltec_controller`；雷达、IMU、语音等也有各自 udev 别名。别名创建方法是厂商方案，尚未在实机执行。
- `wheeltec_robot_node` 订阅 `/cmd_vel`，转换速度为串口控制帧；返回速度、IMU、电压等，ROS 侧生成里程计。
- 文档描述普通上行帧 24 字节、下行帧 11 字节；帧头 `0x7B`、帧尾 `0x7D`。串口与 CAN 的独立协议手册提供字段、校验及示例。
- `config/wheeltec_param.yaml` 选择车型、雷达、IMU、相机等；`robot_model.yaml`、EKF 和 IMU 配置决定相关坐标和融合参数。
- 文档的坐标方向措辞、单位举例存在需要结合源码核对的细节，后续不能仅凭文字实现裸串口控制。

### 导航与相机

厂商 `ROS2-V5.0常用指令.txt` 提供以下入口，均为文档命令，本次未运行：

```bash
ros2 launch turn_on_wheeltec_robot turn_on_wheeltec_robot.launch.py
ros2 launch turn_on_wheeltec_robot wheeltec_camera.launch.py
ros2 launch turn_on_wheeltec_robot wheeltec_lidar.launch.py
ros2 launch turn_on_wheeltec_robot wheeltec_sensors.launch.py
ros2 launch wheeltec_nav2 wheeltec_nav2.launch.py
```

相机手册示例彩色话题为 `/camera/color/image_raw`；实际话题须在连接后枚举。Atlas 源码中的相机启动脚本还包含深度及压缩图像转发。厂商 Nav2 文档介绍 Smac Hybrid-A* 和 Regulated Pure Pursuit，并提供切换算法手册；应以最终版本配置为准。

### 源码版本与默认配置陷阱

Humble 目录有 `Atlas_wheeltec_ros2_src_20260901.zip`、`Orin_wheeltec_ros2_src_20260903.zip`、树莓派 5 和 X5 版本等。已只读列出 Atlas 包 5102 个 ZIP 条目/103 个 `package.xml`，Orin 包 5511 个条目/114 个 `package.xml`，不是所有包均已编译验证。

Atlas 包确有底盘、Nav2、IMU、相机相关代码。抽查其 `wheeltec_param.yaml` 默认值为 `mini_mec`、`ls_M10P_uart`、`stm32`、`astra_pro`，可选车型含 `R680A_4wd_arm` 和 `R680A_mec_arm`。**这些是通用源码默认值与选项，不是本项目实机配置。**

Orin 包内根目录含 `JP6.2` 标识；Humble 说明文本也提示 JetPack 与镜像版本匹配。不能只看外层 ZIP 日期选择系统。

### OpenClaw

应用文档标明 ROS2 Humble / Ubuntu 22.04，描述 OpenClaw 语义编排、HTTP↔ROS2 桥接和执行服务的分层；覆盖运动、导航、视觉、语音、传感器健康等。SDK 的存在与文档说明不构成本项目部署或家庭风险检测效果证明。本轮未审计 SDK 全部实现。

## 四、对项目后续工作的记录

1. 平台资料来源已从未知补充为用户提供的 WHEELTEC/R680 资料包；保留现有任务、感知、报告与硬件解耦边界。
2. 优先复用现有 `PatrolMission` 和 `RobotBackend`，评估将已有 ROS2/Nav2 适配接到厂商导航、相机、TF 接口。此为适配判断，尚未实施。
3. 先核对实机 BOM：R680 子型号/运动学、主控型号、系统/ROS、板卡及固件版本、雷达、相机、麦克风、屏幕、电池与回充配置。
4. 再做只读接口盘点和单点导航/采图验收，保留运行证据；不因资料齐全就改写为硬件已接入。
5. 厂商教程的人体跟随、通用识别及 AI 场景理解不能直接视为本项目跌倒、门窗、电器、身份、烟雾等家庭风险模型已经可靠完成。

本轮仅新增资料记录与索引，未修改运行功能，因此未运行功能单元测试或全量验收。
