# HOMEGUARD 家庭安全巡检机器人技术复盘

核对日期为 2026-12-04（北京时间）。本文面向华为嵌入式软件大赛实物组赛题一的技术答辩与工程维护。以工作区保留的启动脚本、源码、配置、权重清单和任务产物互相印证。运行结论注明发行版和证据环境。

## 1. 审计范围与版本基线

对工作区 283 份可检索 Markdown 做全文主题扫描，主题含硬件和总线、导航、视觉、Qt、语音/网络及验收，排除虚拟环境、node_modules 和 Git 元数据。源码先全工作区按目录与扩展名盘点，再沿实际入口深入。项目主干、STM32 应用、板端备份、代表性 S100 交付包及测试目录的结构化扫描覆盖 829 份源码或配置候选，按文件内容去重为 585 份，Python 静态语法解析得到 4,651 个类、函数和方法定义。数量包括重复发行版及少量生成配置。K230 教程、Ultralytics、厂商 HAL、第三方 ROS 依赖、迁移镜像与前期果园项目按来源和调用关系筛选。逐级入口与证据链接列在下文。

| 证据线 | 实际边界 |
| --- | --- |
| 核心原型 | Windows 的 A*、图像规则、换位复核与报告；Ubuntu Gazebo 通过 ROS 2 Nav2 适配器真实导航和采集虚拟相机。入口在 [scripts](scripts)、[mission](mission)、[robotclaw](robotclaw)、[simulation](simulation) |
| S100 联合控制台 | Qt/Python 直接连接 ROS 2，拥有独立任务执行器、位置与停稳检查、Astra RGB 和 RKNN 接口。两份源码均从 run_phase2.sh 进入。12-03 备份时服务 inactive，最后启动为 [rgbfix](deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261201_pose_route_rgbfix)，[point_safe_zone](deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone) 是同期较新备份，当天曾短时运行 |
| 有完整状态序列的车上证据 | 12-01 的 rgb_tf 与 gallery_hd 发行目录线索。两次四点门窗和两次单点任务有导航终态、停稳、检查与返位事件。12-03 两份源码备份的整车复验待补。[任务摘录](tmp/report_board_baseline/samples) · [证据工单](deliverables/HOMEGUARD_结项底稿/01_证据与素材.md) |
| 板端静态/离线实验 | Astra 实帧、固定样图 NPU、临时库或合成帧离屏和 PC 训练各自独立。点位安全区、气体和新版移动端的系统级证据分别核实。[备份说明](deliverables/s100_joint_console_board_backup_20261203/README.md) · [模型数据总表](deliverables/HOMEGUARD_结项底稿/02_模型与数据.md) |

文中 **R 版**指 rgbfix，**S 版**指 point_safe_zone，**B 目录**指备份的 board 根。板端路径以其下的 homeguard 或 hec_extension_20261123 为参照。终端服务、模型目录和设备身份以当时清单为准。

## 2. 总体架构、硬件和环境

~~~text
S100 轮速/IMU/电压 ─串口→ wheeltec_robot.cpp ─ /odom、/imu/*、PowerVoltage ─┐
2D 激光雷达 ─串行设备→ 厂商雷达节点/scan 适配器 ─ LaserScan ──────────────┼→ EKF + AMCL / SLAM
                                                                      └→ Nav2 costmap
地图 + 点位 → Qt Phase2Panel → Navigation / Nav2 Action → 控制器与速度仲裁 → 底盘 UART
Astra S ─USB→ Astra ROS 2组件 ─RGB→ 取帧/推理线程 → RK3588 RKNN → Qt / JPEG / 任务证据
MQ 传感器 ─ADC→ 独立 STM32 气体节点 ─ I²C 或 USB-UART 分支→ 状态/告警显示
浏览器/家庭入口 ─ HTTP/JSON/JPEG→ WebConsole/Vehicle/FamilyLink → Qt/ROS
~~~

| 硬件 | 接入及依据 | 现场应补的身份 |
| --- | --- | --- |
| WHEELTEC S100 差速 Plus、左右轮驱动 | 鲁班猫 4 通过 /dev/wheeltec_controller 与原厂运动控制器通信。ROS Twist 表达车体纵向速度和偏航角速度。y 字段保留通用协议槽位；差速运动由纵向与偏航执行。车控反馈带轮速、惯性量、电压及状态 | 电机电流环、编码器 PID、执行器规格和安全固件由原厂控制器实现，参数需补原厂资料或实物核验 |
| 鲁班猫 4、RK3588 系列 | Linux/ROS 2 管任务、导航、界面，板载 NPU 做 RKNN。本地 HDMI/触屏、PC 浏览器经网络查看与操作 | 精确 SoC 后缀、开发板修订、内存及触控连接按铭牌和系统盘点 |
| 2D 激光雷达及里程计/IMU | /dev/wheeltec_lidar；适配器名称 n10p_fixed_scan.py。停车定位从 scan、/odom 及校准陀螺输入计算 TF，雷达安装 TF 在独立 launch 示例为 x=0.10115 m、z=0.23618 m | N10P 适配器名与产品资料的 M10P 不能反推实车铭牌。雷达串口速率、IMU 型号和转接接线以设备和厂商工作区实物核实 |
| Astra S | USB 相机，驱动从 Astra 参数继承并覆盖 RGB，关闭深度、红外。RGB-D 启动文件单独存在；联合视觉经 /camera/color/image_raw | 深度流与标定另行验收；现场还应登记相机安装高度/俯角 |
| MQ-2 / MQ-7 独立采集板 | F103CBT6 USART 与 F411 I²C 分支；模拟电压由 ADC 采样。S 版 Qt 启动走 USB-UART，R 版入口禁用 MQ 端口。与车控 UART 是两个逻辑设备 | 模块电路、供电/分压、烧录固件与检测环境。I²C 说明给出 3.3 V 上拉和公共地，接线前按板端复核 |
| 麦克风、扬声器及其他附件 | Qt 工具栏显示外部语音服务状态并管理 tmux 会话；车端还有人体跟随相机租约。厂家资料含语音、超声、回充 | 备份未携带完整语音工作区或实机语音处理日志。SPI、CAN、MIPI、回充及超声进任务均需实际接口和日志 |

来源为 [硬件资料索引](docs/hardware/wheeltec_materials.md)、[S100 资料](docs/hardware/s100_materials.md)、[实车启动入口](docs/hardware/s100_project_commands.md)、[独立停车定位 launch][parking]、[MQ I²C 协议](STM32/f4ceu6/I2C_TELEMETRY.md)。厂商原资料在 F:/WHEELTEC。已确认资料盘可访问，实车型号与使用方式依本机备份和任务记录。前期 Jetson Nano/果园履带平台、Atlas/R680 和 K230 例程用于沿革及对照，其接线和参数各自属于独立系统。

### 2.1 软件环境和进程顺序

| 环境 | 已记录版本或依赖 |
| --- | --- |
| 板端参考实测组合 | Ubuntu 22.04.5、Python 3.10.12、ROS 2 Humble、Qt 5.15.3、PyQt 5.15.6、cv_bridge 3.2.1、OpenCV 4.5.4、RKNN Lite2/Toolkit2 2.3.2。12-03 备份中模型回放日志另记录 NPU driver 0.9.8。Linux 用户级 systemd 管服务；图形在 Wayland 或 X11/XCB；Qt/ROS 进程使用板端 venv 和厂商安装工作区 |
| Windows 核心与导出 | Python 3.10+、NumPy ≥1.24,<3，OpenCV ≥4.8,<5；YOLO runtime 文件要求 OpenCV ≥4.10。专用导出环境锁 Ultralytics 8.3.228、ONNX 1.19.1、Torch 2.8.0、Torchvision 0.23.0、ONNX Runtime 1.23.2；12-03 窗实验另用其模型清单实际 exporter 8.4.7 |
| 历史仿真、桌面工具 | Ubuntu ROS 2 Humble / Gazebo / Nav2；FastAPI ≥0.115,<1 和 Uvicorn ≥0.30,<1；React 19、Vite 6、TypeScript 5.7 声明以 package.json 为准。PC 视觉模块可单独用 ONNX 和 OpenCV，报告中包含仿真结果 |
| 自研气体 MCU | STM32F103C(8-B)Tx / STM32F411C(C-E)Ux 的 CubeMX .ioc、HAL 主循环与中断。气体应用入口中未见 FreeRTOS 调度，也未见独立硬件看门狗初始化。厂家运动控制 MCU 固件与其 watchdog 配置待另取 |

[Qt 板端依赖实测](deliverables/s100_rknn_20261123/native_console/README.md) · [核心依赖](requirements.txt) · [导出依赖](requirements-yolo-export.txt) · [Web 声明](operator_ui/web/package.json) · [12-03 样图日志](deliverables/s100_window_n3_hard_negatives_20261203/board_sample_result.log)

R/S 的 run_phase2.sh 置 HOMEGUARD_PHASE2，后续 run_phase1.sh 加载地图 profile、ROS 与厂商工作区，按发行目录 → 共享 native_console → current/rknn、camera → patrol 拼接 PYTHONPATH，用 current/runtime/venv 的 Python 导入 homeguard_phase1.console。ROS 域默认 42、LOCALHOST_ONLY=1。Astra 容器另走显式 Fast DDS 配置，子进程设置 LOCALHOST_ONLY=0，XML 指定 loopback UDP 和共享内存。存在多个同名模块，应在答辩前保存 import 的实际 __file__、已加载权重哈希与已启动单位。实车启动脚本先检查端口与旧服务、锁定启动、启动定位、融合就绪检测、导航 lifecycle active 和 preflight，再按状态启动 GUI。导航/定位尚未就绪时支持只开无运动授权的控制台。[S 启动脚本][sstart] · [RGB launch][astra]

## 3. 底层控制、遥测与气体固件

### 3.1 主运动机与原厂串口

入口是 [wheeltec_robot.cpp][driver] 的 turn_on_robot::Control。Get_Sensor_Data_New 接收帧、验证首尾和 XOR；可用帧解析速度和 IMU，按时间积分轮式里程；Publish_Odom、Publish_ImuSensor、Publish_Voltage 输出 ROS。Cmd_Vel_Callback 把上游 Twist 编码写串口，setPort/baud 来自设备参数。串口库 simpleTimeout 为 2,000 ms；备份内 [厂商 base_serial.launch.py][baselaunch] 明确设 /dev/wheeltec_controller、115200，里程计尺度 x/y/正负 z 均为 1.0。实车启动时还需读安装工作区与运行参数。IMU 变量名 Mpu6050 的注释明确可代表多型号。24 字节与 11 字节按以下实现解析。

~~~text
上位发 11B  B0=0x7B | B1=AutoRecharge | B2=0
             B3..4=vx×1000 | B5..6=vy×1000 | B7..8=wz×1000
             B9=XOR(B0..B8) | B10=0x7D

底盘回 24B B0=0x7B | B1=Flag_Stop
             B2..7=vx,vy,wz | B8..13=ax,ay,az | B14..19=gx,gy,gz
             B20..21=电压mV | B22=XOR(B0..B21) | B23=0x7D
             跨字节数值高字节在前，各物理量由驱动换算为 SI
~~~

融合前的 Z 轴去偏由 [StationaryGyroZ][gyro] 实现。轮速零、加速度模长 9.15–10.45 m/s²、角速模长 ≤0.012 rad/s 时才统计；连续安静 60 s、至少 960 样本且方差 ≤(0.0015 rad/s)² 后更新，间隔 >0.5 s 重置窗口。预置 −0.00303 rad/s 来自该车静止测量。代码保留校准话题供 EKF 取 Z 轴角速度，适合解释如何避免同一 IMU 的航向和角速度重复计权。车端还可用 s100_readonly_base.py 的只读遥测路径做驻车观测。

早期 [速度选择器][legacyselector] 每 50 ms 发布一次，输入有效 0.25 s，Nav2 目标活跃时抑制键盘，键盘仅前进 ≤0.08 m/s、角速限 ±0.35 rad/s。R/S 联合启动使用 map1128 的 launch，默认启用家庭速度链，专用 selector 与独立 Vehicle 进程仲裁家庭、键盘、Nav2 和手机输入；脚本会拒绝与旧速度仲裁单位并行。ROS 层的零速与软件互锁不能代替物理急停验证。[两版共同的导航 launch][navlaunch] · [Vehicle][vehicle]

### 3.2 独立气体 MCU 与两种通信实现

| 源码分支 | 数据流、参数和恢复条件 |
| --- | --- |
| [STM32/f103](STM32/f103/Core/Src/main.c) | CubeMX 基础工程，作历史底座；有 ADC/GPIO/UART 初始化。巡检遥测应用看后两份 |
| [STM32/f103cbt6](STM32/f103cbt6/Core/Src/main.c) | PA0 采样 MQ-2。12 位 ADC、参考 3300 mV，10 ms ADC 超时、20 ms UART 发送超时，主循环约 100 ms 周期。PA0 1700 mV 上报超阈、≤1650 mV 清除。按空气基准和丙烷响应估算参考 ppm。串口字符协议适配历史板 |
| [STM32/f4ceu6](STM32/f4ceu6/Core/Src/main.c) | PA3 MQ-2、PA4 MQ-7，ADC 480 cycles、10 ms 超时、约 1 s 双路快照，1700/1650 mV 迟滞。I²C1 从机 0x42。PublishGasSnapshot 先写临时帧后提交；中断读地址回调复制到 transmission buffer，HAL 错误置恢复标志，主循环重建监听。鲁班猫物理 5/3 接 SCL/SDA，物理 6 共地，接线、上拉和复用详见协议 |
| [S 版 mq2_serial.py][mqserial] 与 [Qt native_console][nativeqt] | 115200、timeout=0，Qt 每 100 ms 调用 poll；1 s 新鲜度与重连间隔，限制半包长度 80 B。支持旧文本与双路定长字段，独立维护 ADC 故障、无帧、超阈和参考读数；S 版通过 gas_status.py 把本地快照供语音查询。R 版脚本清除端口 |
| [I²C 主机实现](deliverables/s100_rknn_20261123/native_console/mq_i2c.py) | 主机线程对 /dev/i2c-5 等设备纯读和校验 CRC/序号；旧说明中的 I²C 与 S 版串口配置分别对应不同源码。工作区 F411 当前源码发 I²C；S 版接受定长 UART 文本，待找回对应的双路 UART 烧录源或固件，不能用当前 F411 源码直接复现该串行链路 |

~~~text
UART 行（字段说明）   MQ2,MONITORING,<PA0 mV>,<进度>,<ppm/NA或低于量程> CRLF
UART 定长分支         MQ2或MQ7,<0/1/2>,<4位mV>,<3位进度>,<5位ppm> CRLF
                      缺失按相应字段全短横，故障 2 按全缺失字段
I²C 21B              'MQ', version=1, seq(u8),
                      [status(u8), progress(u8), mV(u16LE), reference_ppm(u32LE)] × 2,
                      CRC8(poly=0x07, init=0) 对 byte 0..19
~~~

板端气体条显示传感器监测、故障及上次告警保留信息。气体参考 ppm 依赖传感器、标定与分压，显示值不能作为环境浓度验收。板端巡检任务函数没有核实到由该串口读数触发的统一任务硬停链；历史 Gazebo 的环境风险停止详见第 5 节。

## 4. 地图、定位、路径与运动

### 4.1 SLAM 与复用地图

1. Qt 的 SiteMappingPanel 把按钮转为 QProcess 子命令；site_mapping.py 用文件锁与 session.json 协调建图、RViz、键盘和定位切换，阻断巡检页动作。建图 launch 启动底盘、2D 激光、EKF、雷达适配和 slam_toolbox 的 async_slam_toolbox_node。SLAM 使用 map / odom_combined / base_footprint 与重映射的 LaserScan，以 2D 激光和相对位姿构造栅格地图。部分扫描过滤、具体扫描匹配参数和回环参数来自已安装的厂商配置，工作区备份没有覆盖全部运行文件。
2. site_mapping.record_parking 保存实测停止位姿，save_map 检查 YAML/PGM 及 trinary 元数据，archive_and_select 更新 profile，并处理地图相关点位。地图与任务配置的文件操作通过锁和原子写保护。当前档案 map1201 使用 0.05 m/像素、原点 (−1.86, −9.76, 0)、occupied_thresh=0.65、free_thresh=0.19。停车 profile 约 (0.106316, 0.061478, 0.063842)，单位为米与弧度。12-01 任务里的地图哈希与它不同。
3. map_server 给出静态栅格；EKF 发 /odom_combined 并提供 odom 到车体的连续 TF，AMCL 在已有地图上用激光粒子滤波提供 map 到 odom 的定位校正。R/S 实车启动调用 src/map1124_toolbox/s100_parking_localization.launch.py，传入 map_yaml 与 wheel_imu，亦可查到 wheel-only 准备代码。AMCL 的初始位姿由停车配置/读取结果注入。此定位 launch 明设 beams=100、800–3000 粒子、TF tolerance=1.0 s；Nav2 汇总 YAML 的 amcl 段是另一配置（60 束、500–2000 粒子、0.3 s），不能覆盖独立定位节点实值。

[建图 launch][slam] · [建图编排][sitemapping] · [独立停车定位][parking] · [map1201](deliverables/s100_joint_console_board_backup_20261203/board/hec_extension_20261123/output/map1201)

### 4.2 Nav2 配置层级与避障算法

| 层级 | 代码与参数 |
| --- | --- |
| 两版实际 launch 入口 | 两份 start_live_inspection.sh 启动 map1128toolbox/wheeltec_multi_goal_demo.launch.py。它加载已安装 wheeltec_nav2 的 param_brushless_senior_diff.yaml，生成会话版 YAML，并覆盖行为树、速度、重靠点与速度话题。车型叫 S100，生成配置输入的文件名仍是 brushless_senior_diff；完整生效参数建议导回对应会话 |
| 备份 11-30 参数副本与所能证明的算法 | GridBased 配 SmacPlannerHybrid、DUBIN、72 个角度桶、最小转弯半径 0.2 m、禁穿未知；控制器 FollowPath 为 MPPI DiffDrive，30 Hz，56×0.05 s 前瞻，2,000 采样，单轮迭代。扫描用于清除与标记障碍，局部 3×3 m/0.05 m/5 Hz（发布 2 Hz），全局 0.05 m/1 Hz，局部/全局膨胀半径 0.35/0.30 m，标障 2.5 m，清障射线至 10 m。footprint 前 0.12 m、后 0.28 m、左右各 0.16 m。该 YAML 可解释实现演进，实际运行仍以 Nav2 当时读回为准 |
| 共同 launch 明示的覆盖 | 去程 vx_max=0.40、vx_min=−0.10 m/s、wz_max=1.0 rad/s，返程 FollowPathReturn 默认 ±0.30 m/s，常规 yaw 容差 0.20 rad；重靠点 planner tolerance 0.05 m、独立 goal checker 0.08 m，非 stateful。速度页可调值且任务记录读回设置。专用 Spin 上限 0.20 rad/s，旋转清距由点云/地图及车身扫掠校验 |
| 路线与行为树 | 直接单点 NavigateToPose；带航路点或顺序列表时使用 NavigateThroughPoses。应用树可按 0.333 Hz 重规划、移除 0.7 m 内已过目标。恢复支路有重规划、清代价图、等待、转动观察及短退；这属于源码行为条件。返位可直接回停车点，或按途经点逆序且 yaw+π 前向返航，返程树把控制器切到 FollowPathReturn |
| S 版特化分支 | waypoint_guard.py 防重合航点（位置 0.02 m、朝向 5°）；heading_correction.py 从实时扫描和代价栅格检查旋转扫掠；phase2_nav.py 转向差容许 0.25 rad，最多小角校正 25°，允许检查位置偏差 0.15 m。特定近邻距离内可重靠点，MAX_REAPPROACH_DISTANCE=0.50 m，常规 20 s，到点重靠 25 s 并允许最多 5 次重试。departure_retreat.py 参考近 15 s 轨迹与障碍，设 0.05 m/s、最多 0.30 m；专用 DepartureRetreat 的 RPP lookahead 为 0.12 m，开启倒车及碰撞检测。corner_route.py 固定绑定特定地图 ID 和点位对，其他地图不可直接复用 |

[导航 launch][navlaunch] · [11-30 参数副本][navyaml] · [S 版 Action 实现][phase2nav] · [返程][returnroute] · [导航行为树][tree]

### 4.3 停稳、帧时序和故障处理

Navigation 用独立 rclpy Context、SingleThreadedExecutor、ActionClient 与 TF Buffer。任务线程推进状态，while_receiving 用单 worker 执行切档/模型准备或推理，在等待期间仍以约 50 ms 粒度 spin，避免一段阻塞让 TF、轮速和状态同时陈旧。单目标默认 90 s；多目标缺专项超时时按点数扩展。Action 成功、取消、失败和未确认状态分别处理。取消不会继续下发下一航段，终态后再独立确认车辆停稳。

| 守门点 | S 版数值/行为 |
| --- | --- |
| 发车预检 | 导航参数/Action、地图一致性、当前 TF、新鲜 /odom、相机按模式条件检查。发车前检查的 TF 最大年龄采用更严的 0.6 s；普通 pose 默认 1.0 s。点位录入另用 TelemetryReader 的可用快照和停稳标记 |
| Navigation.wait_stopped | /odom 年龄 ≤0.4 s，连续观测间隔 >0.25 s 重置；线速绝对量、角速绝对量均 ≤0.01；至少 5 条且连续 0.6 s，8 s 内等待到合格位姿 |
| Navigation.capture | RGB 时间戳晚于停稳及前一帧采样门限，RGB 年龄 ≤0.75 s；读取曝光时刻 TF，不把最新定位硬套给旧图；默认等帧 4 s，等待期间轮速超龄或不再停稳报错 |
| 阅读遥测与显示 | TelemetryReader 独立线程读 /odom、TF、/plan、地图与 Action 状态。显示口径 ODOM_MAX_AGE=1.0 s、TF_MAX_AGE=1.5 s、PLAN_MAX_AGE=3.0 s。规划线失效时清除，任务连线、实际规划与历史轨迹三类图层分别绘制 |

答辩可用 E04 的四个停稳采图事件和返位终态解释闭环。障碍膨胀、重规划和清距算法以配置与源码作证，现有四任务样本不足以计算动态绕行成功率或最小安全间距。[任务原始摘录](tmp/report_board_baseline/samples) · [观测和状态机][phase2nav] · [遥测][telemetry]

## 5. 巡检任务、主动复核、告警与报告

### 5.1 板端点位和检查

Qt 的 Phase2Panel.start/start_worker 验证运动授权、队列、速度状态、地图和运动互锁，冻结点位与检查项，启动 Python Thread 与取消 Event。PointStore 在 ~/homeguard/inspection_points.json 中按地图键保存点位；读写支持 schema 1/2，更新时加 flock。每点保存 x/y/yaw、id、名称/别名、检查项，S 版可加 pose_safe_zone。多点和命名方案由 patrol_plans.py 管理。通行 waypoint 用于途经，不等于停稳后做检测的 station。任务区分直接返位及途经点返位。

run_mission 生成目录和 mission.json，冻结地图 YAML/PGM 哈希、点位、模型路径/哈希、检查项、相机策略与返位策略。每次停稳后 captured_sample 取同一时刻帧和位姿，capture_check 选择单帧或短窗口，observation 把检测标签与期望比较，原图及叠框用原子替换保存。门窗灯通常只取一张有效推理图；空检或无法稳定判定输出 INDETERMINATE。姿态、烟火、脸用短窗，具体见第 6 节。途中采样属于另一路线程任务。

正常完成、取消和故障都由终态与未检查项共同表达，已有项不会因后续失败而丢失。append_jsonl 逐事件写入，Qt 信号消费进度，报告读取任务及事件文件；write_report 在结束阶段生成 HTML，UI 运行中可看进度。临时写入及 replace 保护读写一致性；任务输入、本地输出落在 ~/homeguard/missions/<id>。这条 HTML 生成路径和原型的“每个事件增量更新”应分开写。

~~~json
{"schema_version":1,"seq":33,"mission_id":"20261201-103906-6694b835","event_id":"20261201-103906-6694b835-033","event":"inspection_recorded","kind":"door","expected":"closed","model":"door","resolution":"640x480","confidence":70,"status":"ABNORMAL","observed":"open","evidence":{"original":"evidence/03_door/original.jpg","marked":"evidence/03_door/marked.jpg"}}
~~~

以上为历史实车字段节选。完整日志还含 time、pose、captured_stamp_ns 和检测信息。本工作区摘录只含 JSON/JSONL；照片和完整原始 HTML 应按事件路径回取。报告 UI 的地图、检查表、时间线和计划/实测标记通过 inspection_report_data、inspection_report_panel、inspection_report_map 汇合。早期独立 replay.py 用仿真/回放场景验证流程；报告的历史结果图浏览与真实连续视频素材是不同证据。[板端任务执行][mission2] · [点位表][points] · [报告视图][reportpanel] · [E04](tmp/report_board_baseline/samples/20261201-103906-6694b835/events.jsonl)

### 5.2 原型与 Gazebo 的主动换位

| 模块 | 数据/控制流 |
| --- | --- |
| [AStarPlanner](navigation/astar.py)、[GridMap](navigation/grid_map.py)、[SimBackend](robotclaw/sim_backend.py) | 配置地图四邻域、曼哈顿启发、堆式开放集。模拟当前通行网格、动态障碍与轨迹，局部移动前遇新阻塞重新找路，并写重规划记录 |
| [RobotBackend](robotclaw/backend.py)、[Ros2Nav2Backend](robotclaw/ros2_nav2_backend.py) | 核心使用导航、图像、位姿及停止契约；ROS 适配器实现 NavigateToPose、TF/Image、取消及速度停止。模型、报告与核心任务状态保持可在 Windows 运行 |
| [PatrolMission.run](mission/patrol.py)、[参考图像检测器](perception/reference.py) | 主观察位采图 → 检测 → 首次 UNCERTAIN 或低置信 ABNORMAL 检查有无备用点 → 导航到备用位 → 再取图及检测 → 日志保留两次观测与原因。无备用点仍可报告需要人工复核。参考图像基线计算相似度和差值门槛 |
| [风险策略](mission/risk_policy.py)、[原型事件与报告](reporting) | 向报告逐项写检查和真实证据源。Gazebo r8 虚拟燃气/烟雾的异常或未知可停止，写 risk_response 和未检查项。该策略在观察点触发，适用虚拟观测 |
| [Gazebo 上位机](operator_ui/service.py)、[Worker](operator_ui/worker.py) | FastAPI Manager 管世界、预设、子进程、SQLite 任务/确认事件；React 查询状态。确认异常保留原观测。与 S100 PyQt/HTTP 任务实现并存 |

10-30 Gazebo 任务 20261030-222833-1a58e5db 取得遮挡下主视角 UNCERTAIN 和换位后 open/ABNORMAL；10-31 r11 8/8 工程案例使用 Gazebo 图像/状态。12-01 实车记录保留窗未确认，但四份实车任务摘录中没有结果触发第二观察位的事件。S 版补采航向修正、临时重靠点用于对准与取帧，和因观测不确定切换另一视角的策略分开验收。[复核记录](docs/active_review_and_lamp.md) · [图像和事件](runs/active_review_v3) · [仿真验收](runs/gazebo-scenario-audit-r11-ros-state/summary.json)

## 6. 相机、加速推理与风险候选

### 6.1 从 USB 相机到 RGB 共享

- [Astra launch][astra] 启动 astra_camera::OBCameraNodeFactory，通过传入参数设彩色模式，关闭 IR 和 depth。独立 Astro RGB、RGB-D 与旧 8082 拍照入口各有代码，联合功能以 RGB 为准。AstraCameraBackend.run 在已有 ROS 帧时可订阅复用，缺流时按配置管理驱动进程与重连。共享 native_console 下该适配器提供深度 1 的图像 QoS，NativePipeline 请求可靠接收；其他拍照适配器有 best effort 路线。
- [RgbStream][rgbstream] 将连续 BGR 数组和单调时钟、递增序列、camera_revision 保存为最近帧；相机线程 astra-rgb 通过 Condition 协作。640×480 对应原生档，高清传感器档请求 1280×1024@30，有效区域为 1280×960；1280×720 由有效画面中心裁切。1280×960 与 1280×720 共用传感器模式。标准档切高清通常需重启相机子进程。等待第一张有效帧设约 15 s，支持回到上个成功档，也有失败退出情形。人体跟随独占请求可暂让相机。
- [NativePipeline][pipeline] 的 vision-model 线程等待新序列，要求本地接收年龄 ≤0.6 s，预览推理约 6 Hz 上限。visible、请求模式与 generation 决定是否工作；老版本帧/模型结果须通过 revision/generation 检查才交 UI。拍照创建独立 save-photo worker。Qt 本地 tick 为 16 ms 只是界面刷新调度。全幅 JPEG/网页采样由独立线程按需求编码。
- [MovingFaces][movingfaces] 兼管途中姿态与人脸，Queue(maxsize=1) 满时用新帧替换，避免积压增加时延。人脸输入间隔下限 250 ms，人脸并姿态/姿态模式按 160 ms 限流；记录节流、替换、处理与候选计数。移动位置关联使用图像时间戳和 TF，帧率上限不代表处理吞吐。

旧 HDMI 全幅运行记录约 6.51 FPS，另一个 11-29 切档实机记录的三档输出条件分别有约 6.77/0.75/6.07 s 取 4 帧，包含切档和首帧等待。另有设置为 30 FPS 的多档短测。答辩报告先确定选中环境、分辨率、图像时间戳统计窗口和同时开启的任务；传感器配置 30、界面 tick、NPU 单图时延和显示实际 FPS 分列。[全幅记录](runs/s100_native_full_frame_acceptance/board_full_frame.json) · [三档短测](runs/s100_native_rgb_profiles_acceptance/board_hdmi_rgb_profiles.json) · [切档](runs/s100_board_camera_switch_20261129/live_verification.json)

### 6.2 整条 NPU 图像路径

~~~text
ROS Image → cv_bridge BGR → 依模型清单 letterbox → RGB/归一化模型张量
 → RKNN Lite 按 manifest 装载 RK3588 图，NHWC 输入 → NPU forward
 → 对检测头做 DFL/stride 解码、映回原始画面 → 阈值过滤和 NMS
 → 名称/置信度/归一化框；姿态附 17 点 → 任务判定或 Qt/网页叠框
~~~

[run_model.Model][runmodel] 读取 models.json/同名 .rknn.json，核对 ONNX 哈希、平台和 RKNN 哈希，再初始化核心 mask；可选 auto 或三核。联合 [console.main][console] 将 run_model.ROOT 指到发行目录的 window_site_v8m_assets，把 NativePipeline 换为 TeachingPipeline，并在未显式传入尺寸时默认 1280×960。S 版在这里注册新增窗模型；人脸仍从 current/rknn 指定 YuNet/SFace。ONNX 对照用 CPUExecutionProvider 与 intra_op_num_threads=2。VisionModes.select 先释放旧 runtime，再按模式载入，generation 隔离旧结果。VisionModes.infer 持模型锁，对框/关键点转原图比例坐标；具体报错可进入无法确认。模型清单指定输出布局。检测三尺度 head 走 [decode_heads][heads]，stride 8/16/32，每边 16 个离散 DFL bin，经 softmax 取期望，分类 logits 做 sigmoid。姿态等单输出走既有 decode。CPU 在可见图像边界裁框后执行 NMS，门开关、窗开关和灯亮灭各组竞争，同组 IoU 阈值 0.45。

| 模式 | 模型与决策 |
| --- | --- |
| 门/窗/灯 | YOLOv8 检测。R/S 联合模型清单的门、窗、灯是 640；门窗联合为 512。窗还可选 v8m、场地 v8m；S 版增加 11-30 n3/s/m2 和 12-03 难负样本 n3。门/窗和灯的类别对为 0 开/亮、1 关/熄（专用权重），合并模型须看清单 |
| 阈值 | R、S 根目录 VisionModes 都将检测默认值设为 70%，合法 1–99%，姿态关键点显示/判定默认 40%/50%。旧独立控制台文档的 35% 检测、90% 人脸属于其发布口径，不能覆盖联合源码。逐检查项和模式在运行时可改，历史 E04 任务为 70% |
| NPU 量化与性能 | 可核实的门窗灯窗发布采用非量化构建，展示“RKNN 端侧推理”和“CPU 后处理”。例如 12-03 窗 n3 难例的 6 张固定样图完整推理 68.681–116.298 ms；11-28 灯前向中位数约 62.9 ms。模型输入/图样/版本不同，分别读表，不能推成整任务端到端 FPS |
| PC/仿真对照 | [YoloProfileEngine](perception/yolov8.py) 提供 edge/增强模型；[PC 视觉服务](pc_vision/service.py) 支持图片/视频输入、ROI 与登记，结合 CLIP/参考状态和姿态候选。仿真窗灯还可用受控材质和虚拟状态。Windows reference_image_baseline 属相似度规则 |

[S 联合模式][vision] · [S 联合权重清单][smodels] · [端侧转换](deliverables/s100_rknn_20261123/README.md) · [数据、独立性与量化成绩](deliverables/HOMEGUARD_结项底稿/02_模型与数据.md)

### 6.3 逐项时序策略

| 功能 | 模块、关键常量和边界 |
| --- | --- |
| 烟火 | 模型清单为 YOLOv8n 两类、320 输入。inspection_vision.decide 默认窗口 1.4 s，取新帧间隔门限 200 ms。同类至少两帧命中给 ABNORMAL 候选；单帧、无检出和有效帧不足均为 INDETERMINATE，某些未检出会带 clear 观察字段。245 张项目验证图 CPU ONNX，0.35/IoU≥0.50，火 17/187、烟 9/79。记录异常与证据、由人员确认，现场声光、停车和通知链路待验证 |
| 登记人脸 | YuNet 人脸框＋五点；SFace 对齐后从本地提取 128 维嵌入，按登记成员多模板最佳分给匹配。face_gallery.py 检查重复/冲突，每人最多 10 个模板，记录知情同意。36 至不足 60 px 的合格小脸可裁剪扩展并放大 3×重定位后比对。短缓存依框 IoU 与时间限制复用，缓冲用不到半秒（0.45 s）。现场模式遇小脸/无脸/多人/无登记均保留低质量或待复核信息 |
| 到点及途中人脸 | 到点名义 2 s 窗口，默认连续三张合格新帧同一成员才认可。途中关联同时考虑位移/框尺度、时间和候选身份。E05b 有真实 3 帧同人匹配，也有人脸太小。模板匹配不包含活体与入侵定性 |
| 人体姿态 | YOLOv8n pose 17 点，在 FallTracker/posture17 用肩髋方向、人体框和历史区分下坠与横卧。ObservationPoseTracker 考虑站立、快速下移、持续横躺、支撑区域和遮挡，至少 4 帧横躺，允许相邻观测间隔 ≤0.8 s；S 版持久化默认 3 s，可配 1–15 s，任务对名义 5 s 窗口按持续参数加余量 |
| 区域与点位姿态安全区 | pose_regions.py 支持保存最多 16 个参考视图，静止时按地图/位姿/比例取视图；移动时用 ORB、匹配及 RANSAC 单应（重投影阈值 3 px）尝试配准并做质量闸门。S 版 PointSafetyZone 另存 3–24 点凸多边形、地图 ID、图像尺寸和标定位姿，匹配容差 0.05 m / 0.06 rad。人体框及关键点须支持在区内，切边、下肢不清或跨界不豁免；失配允许待复核。用于 2D 视角约束，不能理解不存在于输入中的真实三维支撑或医疗状态 |

[判定窗口][inspectionvision] · [点位区域与时序][poseobs] · [区域配准][poseregions] · [人脸比对][faceid] · [登记库][gallery] · [烟火验证](runs/homeguard_fire_smoke_20261201_onnx_val.json)

## 7. Qt 上位机专项

### 7.1 主窗口、子页及信号槽

PyQt5 的 JointConsole(native_console.ConsoleWindow) 回收原视觉中央组件，放入 QTabWidget。只运行基础模式时有前两页，HOMEGUARD_PHASE2=1 时再加载巡检、标定、RViz、现场建图、人脸和报告页；语音是顶层 VoiceToolbar，不占检测模式。导航及报告代码在进程内编排，RViz 与建图有独立子进程。

| 页 / 组件 | 主要绑定与实现 |
| --- | --- |
| 视觉控制台 · ConsoleWindow / VideoView | mode 按钮 clicked → select → pipeline 发模式请求；模型 combo.activated → select(mode, id)；置信度 valueChanged → set_confidence；分辨率 activated → change_resolution；拍照 clicked → pipeline.take_photo；16 ms QTimer.timeout → tick。VisionModes 锁和 generation 管理切换 |
| 地图与回放 · NavigationPanel | telemetry reader.start；200 ms timer.timeout → refresh，采样更新地图、障碍层和路线；回放按钮 clicked → replay。有调试时另用 2 s 统计计时器 |
| 巡检任务 · Phase2Panel | 开始 clicked → start/确认与建 worker，取消 clicked → cancel 置 Event；update_event(pyqtSignal(object)) → show_event，completed(pyqtSignal(object, object, object)) → finish；activity_changed → JointConsole.sync_visual_page；教学预览 check_changed → update_check。500 ms 点位刷新，保存与队列控件用 QSignalBlocker 避免回填触发变更 |
| 姿态区域标定 · PoseRegionPanel / PointSafetyDialog | RegionCanvas 按显示矩形映射点击点到归一化图像坐标，设置时有拍摄冻结帧和位姿；场景床区/地面配置与巡检项私有安全区有各自入口。更新参数使时序重新起算 |
| 原生 RViz · NativeRvizPanel | native_rviz、x11_host、rviz_controls 打开/嵌入 RViz，可显示激光、TF、地图和规划。窗口捕获由 X11 组件及桥接处理，相关功能受 Wayland/XCB 路径及窗口识别影响 |
| 现场建图 · SiteMappingPanel | clicked → start(step) → QProcess；finished/errorOccurred → 完成/故障，blocking_motion(bool) → 主窗口禁用巡检/RViz/姿态页。Qt 退出与子进程清理有独立路径 |
| 人脸管理 · FaceGalleryPanel | 复用相机，可请求高清、登记/追加/删除，管理与巡检互斥；任务执行时禁用 Tab。管理页读取特征模板，画面与公开资料须按授权处理 |
| 巡检报告 · InspectionReportPanel | 巡检 open_button 在联合窗口改绑为切报告 Tab；点地图 selected → select_station，过滤器 currentIndexChanged → fill_checks，列表 currentRowChanged → show_check，时间线 itemClicked → select_event，放大证据和浏览 HTML |

主窗口 tabs.currentChanged / tabBarClicked 会启用巡检教学，切页同时控制可见页计时器和 pipeline 需求。QObject 的 Qt 信号用于跨线程交接，算法与 I/O 避免在 paintEvent 内做 NPU/ROS 操作。速度组件通过 ROS SetParameters/GetParameters 设置并读回 MPPI 去程前进/倒车和返程限速，控件边界为 0.05–0.50 m/s，与默认值区分。退出用 aboutToQuit 触发任务、地图读取、网页、登记和 RViz 清理。[主窗口][console] · [Qt 视觉][nativeqt] · [任务 UI][panel] · [报告 UI][reportpanel] · [建图 UI][mappingpanel] · [限速 UI][speedpanel]

### 7.2 图像呈现和内存

VideoView.display 仅在 frame/result 对象变化时更新；paintEvent 取 numpy 连续 BGR 的 data 指针、尺寸和行 stride 构造 QImage.Format_BGR888，以 QPainter 绘到等比区域并叠框、骨架和多边形，源 Frame 保持引用。这避开每帧先转换成 RGB 及无条件克隆。按画面引用与 generation 匹配结果，新画面超过 1 s 属不新鲜，提示状态。需要注意 QImage 构造时对运行时 Qt 格式和数组生命周期的依赖。一个 1280×960 三通道 uint8 裸帧约 3.52 MiB，保留最新图/少量快照与有界单帧队列控制延迟；网页 overlay 仍要复制和 JPEG 编码。FFmpeg 在部分剪辑/打包工具中出现，Qt 的实车入口使用 ROS、cv_bridge、OpenCV 和 QImage。

### 7.3 四类对外通信

| 接口 | 编码与代码 |
| --- | --- |
| Qt ↔ ROS 2 ↔ 底盘 | Qt 通过 rclpy Action、参数服务、TF 和 ROS Image / Odometry / Twist；真正 UART 帧在 C++ 原厂底盘 ROS 驱动处组装。Qt 在 S 版还直接轮询独立气体 USB-UART |
| 相机档位 IPC | 共享 native_console/rgb_control.py 的 AF_UNIX 流协议用于旧独立网页与 Qt。每行 JSON，null 查状态，字符串如 1280x960 选档，返回 state 或 error。服务端限制 256 B 和 1 s socket timeout，客户端约 0.8 s。联合页优先复用同进程管道 |
| 联合网页 8086 | joint_web.WebConsole 包含 ThreadingHTTPServer。/api/state 和 /api/frame 提供镜像状态/帧；/api/action 提交指针、tab、文本或按键，4 KiB 请求体限制，合格命令经 action 信号以 Qt.QueuedConnection 调 perform。/api/dashboard/action 是结构化任务命令，经 dashboard_action 进入 GUI 线程并有约 1.5 s 完成窗口。/api/camera 按 after 与 view 拉 JPEG，无新帧返回 204；最多约 15 FPS 编码，驾驶视图 320×240；有新鲜度与按需超时。/api/missions/<id>/detail 或 photos、/reports/... 供报告资产。基础可 loopback，较新分支可按授权的接口部署并使用同源/令牌及网关校验 |
| 家庭入口和移动扩展 | B/.local/share/homeguard-family/vehicle.py 在 loopback 8766 运行 Vehicle HTTP，连接 Qt FamilyLink 8767 的 /state、/start、/cancel。旧桥 /start 用 point 字段映射当前地图点；队列由 GUI QTimer 每 100 ms 调度。S 版 mobile_operations、mobile_navigation_ros 提供计划预览、确认及取消接口，含 request_id 幂等、地图/起点检查及运动锁。手动由 WebManual 和 MobileDrive 的 claim/hold/release 租约驱动；运动最终以 ROS Twist 进入仲裁。这里未见联合控制台采用 MQTT |

~~~json
{"kind":"tab","index":2,"frame":41}
~~~

上述节选对应 /api/action 的镜像操作。结构化 Dashboard 请求使用 action=start、confirmed=true、point_ids 与 return_profile；服务端验点位去重、同一地图和当前状态。源码验证每次选择最多 32 点。独立移动操作接口另要求 request_id、ops_instance、map_id，按动作附加字段；提交移动任务还受车辆端锁与状态限制。以下 JSON 用于协议说明，点位 ID 是示例。

~~~json
{"action":"start","confirmed":true,"point_ids":["point_demo"],"return_profile":"direct"}
~~~

家庭桥还有独立 JPEG 二进制流。common.py 用 struct.Struct('!IHH') 打包网络字节序的 uint32 负载长度、uint16 宽、uint16 高，紧跟 JPEG 数据；空闲写三个 0 的 8 字节心跳。配置档 low/hd 的目标宽 320/960，JPEG 质量 55/68，可选 3/5/8/10/12/15 FPS。它和 8086 的浏览器按序列取单帧属于两种传输。[家庭桥协议][vehiclecommon]

[档位 IPC][rgbcontrol] · [联合网页][jointweb] · [Dashboard][dashboard] · [家庭入口][vehicle] · [S 版移动任务][mobileops] · [车端旧/新显示沿革](deliverables/s100_joint_web_20261201/README.md)

## 8. 语音、远程驾驶与系统健康

### 8.1 语音是外部过程，通过 Qt 和少量本地接口集成

VoiceToolbar 每 650 ms 用 QProcess 跑 tmux capture-pane，抓 s100_voice 末约 80 行，read_voice_status 把“待唤醒、录音、识别、动作执行、障碍提示”解析为 UI 状态。启动时查 ~/s100_llm_ws/bin/voice-control，由 systemd 用户 scope 启动分离的 tmux 会话；停止以 Ctrl-C 交给外部程序处理，后续在等待唤醒状态发送退出命令。凭这段源码可以说明 UI 如何托管现有语音控制，但实际麦阵驱动与唤醒模型、语音识别、语义解析和 TTS 不在本次板端备份，需要补工作区及服务日志才能确定算法、模型、提供方和延迟。

两个可追溯连接点是 record_voice_point 和 gas_status。前者要求已完成建图、定位服务 active，等待最多 4 s 得到合格停稳位姿，调用 PointStore.record 写入 navigation_only 点和语音别名。后者将区域传感器当前参考读数写入用户运行时目录，原子替换，读端接受 1.5 s 内的单调时钟快照，文本查询匹配不到或无有效读数时报告不可用。VoiceVelocityGate 通过专用速度入口和其他动作是否占用做选择；人体跟随若持相机租约，常规预览让出相机。

[语音工具栏][voice] · [语音点位记录][voicepoint] · [气体查询][gasstatus] · [速度仲裁][selector]

### 8.2 远程控制流与看门逻辑

1. 操作者预览、按住/持续更新或发起已确认任务。网页先做 Host/同源与令牌等检查。S 版还有路由/网关模式，车辆桥独立查看系统与预览状态，具体可达域从启动时绑定确认。
2. 手动驾驶先经过 MobileDrive 租约。claim 绑定 owner、按压 id、方向/速度及已呈现预览。hold 带 lease 和严格递增 seq，release/超时撤销。续期提示 100 ms，租约 0.32 s，预览新鲜度 0.65 s。高速直行集合 0.10/0.20/0.30 m/s，转向档 0.16/0.24/0.32 rad/s；传统键盘路径用自身更低的限幅。发送失效或失去授权后由软件清零，真实惯性停车距离需测试。
3. 车辆侧独立 ROS 节点和 HTTP 线程检查相机新鲜度、场地及控制占用，速度选择器默认以 20 Hz 周期仲裁。手机专用前进话题 QoS depth=1、VOLATILE、lifespan 250 ms；只接符合规定的发布端和速度组合。Nav2 状态包含 accepted/executing/canceling，存在导航或键盘命令时撤销手机直行授权。零速度仍受串口健康、控制器下位逻辑及机械惯性约束。
4. S 版移动导航先 ComputePathToPose 给预览，再核对 map_id、目标点、plan_id、起始位置变化及锁。预览生命期 45 s，起点位置/朝向允许变化 0.15 m/10°，车端桥状态有效期 2 s。随后才走 ROS Action，取消或返回异常时验证终态和停稳，未确认时保留运动占用。跨进程 flock 在 /run/user/<uid>/homeguard-motion.lock，约束配合该约定的本机进程。
5. 状态采集分 ROS 时钟与 monotonic。轨迹速度可从 /odom 与实际桥接指令峰值归档，网页/Qt 轮询提供状态与故障文本。驱动发布 PowerVoltage(Float32)、robot_charging_flag(Bool)、robot_charging_current(Float32) 及遥测，UI 当时是否显示相应项需具体取证。UI stop、底盘硬件急停、网络失联、ROS 或 UART 断开分别独立验收。

[移动租约][mobilelease] · [移动预览/执行][mobilemotion] · [运动互锁][motionlock] · [Qt 家庭链路][family]

## 9. 资源盘点与复现入口

| 资源 | 路径与用途 |
| --- | --- |
| 项目文档 | [AGENTS.md](AGENTS.md)、[README.md](README.md)、[docs](docs)、[需求追踪](docs/requirements_traceability.md)、[板端命令与入口](docs/hardware/s100_project_commands.md)。前期状态说明按日期引用 |
| 板端档案 | [备份与哈希](deliverables/s100_joint_console_board_backup_20261203/board_manifest.json)，已存 673 项文件、66 条符号链接映射；[硬件配置和地图](deliverables/s100_joint_console_board_backup_20261203/board/hec_extension_20261123)，与 Linux 工作区依赖合用。另有 [12-01 联合源码与板端测试](deliverables/s100_joint_inspection_20261201)、[RGB/TF 发行包](deliverables/s100_joint_console_20261201_rgb_tf) |
| 架构、状态机与流程图 | [图源目录](deliverables/report_review/diagram_sources) 的 04_architecture.mmd、05_state.mmd、16_evidence.svg 与 [完整图单](deliverables/report_review/figure_manifest.json)；改作答辩图时补实际的板端独立执行器、串口和证据层级 |
| UI 与结果图 | [报告预览](tmp/report_board_baseline/report.png)，[结果图目录](结果图/结果图) 含门窗与人脸演示截图。用户/模型与任务 ID 需核对方可当现场定量证据。原图和报告优先从同一条实车任务回取 |
| 真实移动日志 | [12-01 四任务](tmp/report_board_baseline/samples) 的 mission.json、events.jsonl、summary.json；[实车准备就绪](deliverables/s100_joint_console_board_backup_20261203/board/hec_extension_20261123/Intermediate_file/homeguard_live_inspection_20261130/startup_status.txt)；[12-03 窗部署](deliverables/s100_window_n3_hard_negatives_20261203/board_deployment.log) 区别服务启动和任务运行 |
| 仿真图、日志和视频 | [Gazebo 窗口录屏](deliverables/patrol_vision_demo.mp4)，[换位复核的图/日志/报告](runs/active_review_v3/mission)，[Gazebo r11 汇总](runs/gazebo-scenario-audit-r11-ros-state/summary.json)，[Windows 重规划](runs/windows-obstacle-recovery) |
| 相机与端侧测量 | [11-26 端侧运行清单](runs/s100_board_deployment_20261126/summary.json)、[人脸和姿态样图](runs/s100_face_pose_npu_acceptance/board_validation.json)、[灯实照样图](runs/s100_light_roboflow_20261128/board_stage_comparison.json)、[窗 RKNN 样图](deliverables/s100_window_n3_hard_negatives_20261203/board_sample_result.log)，可分别读取时间分位、图数和模型 |
| 权重、脚本与训练 | [通用 ONNX 清单](models/yolov8/onnx_manifest.json)、[部署模型清单][smodels]、[门训练](docs/door_model_optimization.md)、[窗部署与清单](deliverables/s100_window_n3_hard_negatives_20261203/models.json)、[灯补强](runs/light_strengthened_20261203/README.md)、[烟火验证](runs/homeguard_fire_smoke_20261201_onnx_val.json)。训练、转换、模型哈希与实车启用单列 |
| 回归与前期参考 | [12-01 Windows 测试汇总](runs/s100_joint_inspection_acceptance_20261201/summary.json) 和 [108 项日志](runs/s100_joint_inspection_acceptance_20261201/unit_tests.log)，[前期项目与版本](<已有实物硬件参考项目/output/项目资料与代码版本梳理.md>)，K230 的 [程序例程](K230视觉模块/程序源码) 与 [CanMV](canmv-canmv_k230)。前期 ROS1 move_base/TEB 与本项目 S100 ROS2/Nav2 独立 |

## 10. 源码与文档差异、薄弱点及答辩自查

| 提问 | 当前事实与应展示的证据 |
| --- | --- |
| “哪一套已在车上跑？” | 当前备份证明 R 最后启动、S 当天短时启动。四条完整主任务来自早版，地图和模型路径有独立哈希。答辩用其中一条真实任务时间线，旁边列 R/S 可重现范围 |
| “Git 或源码目录就能直接部署吗？” | 备份缺完整已安装厂商配置和语音树。S 版 rknn_face_identity.py 导入 homeguard_phase1.face_gallery_reload，当前 Windows 搜索未找到该模块或对应 manifest 项。厂商 n10p_fixed_scan.py、map1124_s100_model.launch.py 也由板端外路径提供。用版本化依赖包/导入检查、实际 package share 配置与权重清单补齐；说明缺件是离线备份观察 |
| “规划器和地图是固定的吗？” | 旧启动说明常用 map1124_toolbox；R/S 备份 profile 是 map1201。现行联合 launch 从厂商 brushless_senior_diff 配置生成参数，部分值可调。corner_route.py 还对特定地图和点位写死了导航引导。用 yaml/pgm 哈希与当时 ROS 参数导出，单独验证新场地图与点位 |
| “能保证避障安全吗？” | 规划、安全区、轮速停稳、互锁和 lease 均提供软件证据。驱动接收串口的超时长于 ROS 应用的命令时效，且原厂 MCU 的物理安全策略没有完整证据。确认实体急停、持续速度输入中断、雷达失联、不可达与全堵各条件，留车辆停稳和因果日志 |
| “主动复核、告警和报告都在板端跑了吗？” | Gazebo 已验证判断不清换位。实车已有开门异常与窗待确认；板端 S 版多个新帧和重靠点是各自策略。源码可呈现异常条目、气体条和报告。应逐一验实车换位、声光、用户确认、联动终止和消息送达。Windows 原型逐事件刷新 HTML，板端整报告在任务结束阶段写入 |
| “文档写 35%/90%，为什么截图不同？” | R/S vision_modes 的默认是 70%，逐点冻结最终阈值。旧独立版、离线评估常用 35% 等门限。说明 NMS 和命中条件，然后显示任务清单、板端模型 ID 和正式独立测试集 |
| “硬件加速效果和真实识别多准？” | 有固定图 RKNN 基准、实车局部事件和离线模型比较。窗同源拆分暴露、住宅仅 9 图且难负样本 n3 开窗 0/4；灯网测熄灯弱，烟火命中低。保留失败样例。要报部署推理，分摄取/预处理/NPU/解码/UI，写模型哈希及并发；要报准确率则补独立场地 |
| “有人横卧时会不会误报？” | S 版有合格视角门控和持续帧、区域失配拒判。相机视角轻微变化就可能超过点位区 0.05 m/0.06 rad，2D 框和关键点易受遮挡。录同一个人直立、弯腰、床区休息、地面姿态及跨边界的成对失败/通过证据；优先解释安全区啥时不生效 |
| “燃气值能当浓度吗？语音能否调车？” | 当前参考 ppm 缺标准气体标定，各固件总线和烧录待对应。语音 Qt 只解析 tmux 状态及本地查询/点位桥，可取外部服务、识别和授权实测证明其能力 |
| “网页能公开部署吗？” | 8086 有本地/可绑定接口分支，配对、网关验证和 UI 镜像命令各有路径。公网传输、身份权限、日志与敏感图需按实际部署审计。局域网演示用受控网络与授权设备，展示断网释放租约。Mirror 的控件坐标依窗口布局/X11 状态，用结构化 API 演示关键任务更易复现 |
| “长时间运行后会怎样？” | 帧队列和模型切换有界，照片与事件写持久磁盘。大量任务或证据拉取的容量、NPU 温度降频、模型切换失败恢复、相机永久断流后恢复、任务掉电恢复及原厂层 watchdog 无统一长稳验收。整理磁盘占用、服务重启、丢帧/降频日志，并明确压测条件 |

现有证据优先用于回答“哪一趟真实跑过、使用哪套软件、发生了什么”。需要现场核实的项目按 [结项证据索引](deliverables/HOMEGUARD_结项底稿/01_证据与素材.md) 回填版本、地图、模型与同任务录像，后续才能收敛到单一发布版的答辩口径。

[parking]: deliverables/s100_joint_console_board_backup_20261203/board/hec_extension_20261123/src/map1124_toolbox/s100_parking_localization.launch.py
[sstart]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/start_live_inspection.sh
[astra]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/native_console_20261126/astra_rgb_only.launch.py
[driver]: deliverables/s100_joint_console_board_backup_20261203/board/hec_extension_20261123/Intermediate_file/homeguard_live_inspection_20261130/wheeltec_robot.cpp
[gyro]: deliverables/s100_joint_console_board_backup_20261203/board/hec_extension_20261123/Intermediate_file/homeguard_live_inspection_20261130/stationary_gyro_z.hpp
[legacyselector]: deliverables/s100_joint_console_board_backup_20261203/board/hec_extension_20261123/Intermediate_file/homeguard_live_inspection_20261130/velocity_selector.py
[navlaunch]: deliverables/s100_joint_console_board_backup_20261203/board/hec_extension_20261123/src/map1128toolbox/wheeltec_multi_goal_demo.launch.py
[vehicle]: deliverables/s100_joint_console_board_backup_20261203/board/.local/share/homeguard-family/vehicle.py
[mqserial]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/mq2_serial.py
[nativeqt]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/native_console.py
[slam]: deliverables/s100_joint_console_board_backup_20261203/board/hec_extension_20261123/src/map1128toolbox/map1128toolbox.launch.py
[sitemapping]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/site_mapping.py
[navyaml]: deliverables/s100_joint_console_board_backup_20261203/board/hec_extension_20261123/Intermediate_file/homeguard_live_inspection_20261130/navigation_parameters.yaml
[phase2nav]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/phase2_nav.py
[returnroute]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/return_route.py
[tree]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/navigate_through_poses.xml
[telemetry]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/telemetry.py
[mission2]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/phase2_mission.py
[points]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/inspection_points.py
[reportpanel]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/inspection_report_panel.py
[rgbstream]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/native_console_20261126/rgb_stream.py
[pipeline]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/native_console_20261126/native_pipeline.py
[movingfaces]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/moving_faces.py
[runmodel]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/native_console_20261126/run_model.py
[heads]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/current/rknn/rknn_heads.py
[vision]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/vision_modes.py
[smodels]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/window_site_v8m_assets/models.json
[inspectionvision]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/inspection_vision.py
[poseobs]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/pose_observation.py
[poseregions]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/pose_regions.py
[faceid]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/rknn_face_identity.py
[gallery]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/face_gallery.py
[console]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/console.py
[panel]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/phase2_panel.py
[mappingpanel]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/site_mapping_panel.py
[rgbcontrol]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/native_console_20261126/rgb_control.py
[jointweb]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/joint_web.py
[dashboard]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/web_dashboard.py
[mobileops]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/mobile_operations.py
[mobilemotion]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/mobile_navigation.py
[selector]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/velocity_selector.py
[motionlock]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/motion_interlock.py
[voice]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/voice_toolbar.py
[voicepoint]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/record_voice_point.py
[gasstatus]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/gas_status.py
[mobilelease]: deliverables/s100_joint_console_board_backup_20261203/board/.local/share/homeguard-family/mobile_drive.py
[family]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/family_link.py
[baselaunch]: deliverables/s100_joint_console_board_backup_20261203/board/hec_extension_20261123/Intermediate_file/homeguard_live_inspection_20261130/driver_src/turn_on_wheeltec_robot/launch/base_serial.launch.py
[vehiclecommon]: deliverables/s100_joint_console_board_backup_20261203/board/.local/share/homeguard-family/common.py
[speedpanel]: deliverables/s100_joint_console_board_backup_20261203/board/homeguard/joint_console_phase2_20261202_point_safe_zone/homeguard_phase1/speed_panel.py
