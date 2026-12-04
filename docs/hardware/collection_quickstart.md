# 实机采集部署准备包

2026-11-12。已实现与离线验证；未连接Atlas，未新增ROS/Gazebo实跑证据。现有VM地址192.168.75.128的SSH端口当前不可达。此包不包含厂家源码、系统镜像、模型权重或私人图像。

## S100 差速 Plus 首轮部署

采用 [S100 采集模板](../../configs/s100_collection.template.json)，并以 [厂家资料索引](s100_materials.md) 核对现场版本。下文 Atlas 路径和 OM 步骤供历史方案复查。赛事方转述主控为 RK3588，板卡、镜像、ROS 版本和传感器型号仍待核对。Ubuntu 22.04 / ROS 2 Humble 用于开发准备。

| 顺序 | 到货后操作 | 留存证据 |
|---|---|---|
| 1. 原厂底盘与传感器 | 记录板卡、镜像、ROS 发行版、下位机固件、雷达和相机型号。加载原厂工作空间后运行下方盘点命令。按随车说明验证物理停止、差速前进和转向、里程计方向、激光扫描和实时彩色图像。核对实际启用的车型、设备别名和驱动。 | 设备与版本记录、环境盘点 JSON、原厂动作和停止实测记录 |
| 2. 建图与定位 | 保存地图 YAML 与其图像文件。重新启动定位后确认 Nav2 加载同一地图，核对地图至里程计至车体的 TF、初始位姿和定位稳定性。在车体坐标系测量实际碰撞轮廓，纳入防撞条及外伸部件，再核对两张 costmap。厂商示例约 0.40 × 0.32 m，赛事产品图约 0.437 × 0.347 m。 | 地图及图像、实际加载参数、TF 和定位记录、车身实测尺寸 |
| 3. 单点采图与报告 | 原厂 Nav2 单点成功后，从同一地图选取一个实际可达位姿。填写现场配置并先做离线校验，再逐项完成五项确认后执行一次采集。 | 配置快照、原图与图像时间戳、事件、HTML 和 summary；图像状态为 COLLECTED，风险状态为 NOT_EVALUATED |
| 4. 多点与失败处理 | 单点通过后增设巡检点。分别检查取消和不可达情况，记录实车是否停下，并对照报告已完成和未完成点。 | 各次运行目录与现场停止记录 |

厂家源码中车型候选为 `S100_diff`，导航示例使用差速 AMCL 和 MPPI DiffDrive。现场确认实际加载的是对应车型和参数，检查源码默认的 `mini_mec` / `astra_pro` 是否残留。按 ROS 图填写 Nav2 Action 名、原始彩色图话题及 QoS、地图和车体帧、适配器发布零速度的 Twist 话题。若现场速度接口类型不同，或零速度经过命令仲裁后无法到达底盘，先在适配器层验证兼容性与停止行为。模板的图像最大年龄沿用 3 秒，现场核对消息时间戳和系统时钟。巡检位姿使用地图坐标，单位为米和弧度。

复制模板为 `configs/s100_collection.local.json`。初轮默认只采主位。五项 `confirmed` 分别对应物理停止、原厂导航、定位、传感器、地图及巡检位姿，逐项用上表证据确认。

```bash
python3 scripts/inspect_robot_environment.py --output runs/s100-inventory.json
# 加载实际 ROS 与厂商工作空间后
python3 scripts/inspect_robot_environment.py --ros --output runs/s100-ros-inventory.json
python3 scripts/run_collection.py --config configs/s100_collection.local.json
# 现场确认完成后，在已运行的厂商导航栈上执行
python3 scripts/run_collection.py --config configs/s100_collection.local.json --execute
```

到货前可准备源码包并验证配置解析、执行门槛和报告逻辑。RKNN 放在首轮实机采集验收之后，届时按确认的板卡和运行时做固定 ONNX 输入的逐样本对照。

## 1. 准备与盘点

在Atlas已有Ubuntu22.04/Humble环境解压工程，保留厂商驱动、系统Python和OpenCV。先按《Atlas实物复现资料指南》核对实机、备份、车型、停止方式及Nav2。不要直接把全部requirements安装进系统Python；该文件是原项目依赖，不是安装向导。

系统Python需能导入`rclpy`、`nav2_msgs`、`tf2_ros`、`cv_bridge`、NumPy和OpenCV。若使用venv，基于兼容的系统Python并评估`--system-site-packages`；先验证cv_bridge ABI，不全局升级依赖。

只读检查（不会启动驱动、发速度或修改系统；只会在指定位置写检查结果）：

```bash
python3 scripts/inspect_robot_environment.py --output runs/atlas-inventory.json
# 已加载实际ROS和厂商工作空间后再查询ROS发现结果
python3 scripts/inspect_robot_environment.py --ros --output runs/atlas-ros-inventory.json
```

缺少命令、超时和空节点列表均如实记录，不会自动安装或标记硬件READY。检查结果可能包含网络地址与硬件标识，按项目内部资料保存。

## 2. 配置和默认离线校验

复制`configs/atlas_collection.template.json`为现场配置。必须填写map_file、相机话题、base_frame和真实地图位姿；map_file相对配置文件目录解析。模板中null是刻意保留的未知值，不能直接运行。

`ros_config`沿用Ros2Nav2Config；硬件模式必须`use_sim_time=false`，图像时间戳必须有效且在max_image_age_seconds范围内。硬件模式仅校验配置不能证明当前地图服务器加载的就是该地图；现场需核对。

点只允许point_id、room、target_type、pose、review_pose。位姿使用map米/弧度，不能填Windows网格坐标。禁止检测器、示例图片和虚拟传感器字段；首轮全部标为COLLECTED、未评估。`collect_review=true`时按计划访问已填写的备用位，不代表视觉复核触发。

```bash
python3 scripts/run_collection.py --config configs/atlas_collection.local.json
```

不传`--execute`只做离线校验，不导入rclpy、不创建节点、不发目标。有效配置输出CONFIG_VALID，不等于实机READY。hardware模式执行前须现场核对confirmed的五项；它们是人工确认记录，不是软件测量的安全证明。

## 3. 实际执行和取消

另行启动一套正确的厂商驱动、相机、定位/Nav2，不启动厂家循环目标或大模型控制器。此入口不会加载Gazebo场景、初始化AMCL位姿、修改地图或启动底盘服务。

```bash
python3 scripts/run_collection.py --config configs/atlas_collection.local.json --execute
```

默认输出`runs/collection/<任务ID>/`，含配置快照、地图SHA256、camera原图与时间戳JSON、mission事件/HTML和summary.json。先检查Action可用、TF和新相机消息，再发第一个目标。成功与失败都保留summary；发生在mission创建前的错误可能没有HTML。

取消用前台Ctrl+C/SIGTERM，或另一个终端执行：

```bash
touch runs/collection/实际任务ID/cancel.request
```

任务线程取消Action并发布零速度；已完成事件保留，summary列出未完成点，主位采图后备用位失败时原图仍留在camera目录，该点仍为未完成。软件stop返回不证明物理停车；物理停止验证按厂家现场验收执行。停止异常为FAILED，不宣称已安全停下。退出码0完成、2取消、1失败；配置错误由argparse返回2，以输出类型区分。

## 4. Gazebo回归与离线测试

新入口不依赖simulation模块，但可通过mode=gazebo连接已经运行的仿真Nav2。示例`configs/collection_gazebo.example.json`需对照实际地图路径、位姿、相机及TF后使用；不是硬件配置，不自动初始化定位。已有仿真不受此入口影响。

Gazebo示例需要完整工程中的`simulation/home/home.yaml`及其地图文件；精简部署包不含仿真地图，不能把此示例直接当作包内可用场景。

```bash
python -m unittest discover -s tests -v
python scripts/run_all_checks.py --output runs/collection_acceptance
```

FakeBackend测试覆盖主备用位、无检测COLLECTED、备用位不可达、取消前不发目标及stop失败。它不替代ROS Action、QoS、真机停车或图像时间戳的实际测试。

## 5. 视觉迁移基准与官方例程

在现有电脑视觉环境执行，不访问摄像头、不下载权重、不训练：

```powershell
.\.venv-yolo\Scripts\python.exe scripts/prepare_vision_baseline.py --images test_images/020954dc8b078385544066be9455725f.jpg test_images/118cb7eebb6f4db02b5aa2ee8b56b2fb.jpg --output runs/atlas-vision-baseline-v2
```

保存YOLOv8n检测/姿态原始输出、输入张量、解码结果、预处理几何、输入/模型/产物哈希，用于后续OM逐样本对照；仅两个样本不是精度测试集，输出目录已存在时拒绝覆盖。

官方资料使用顺序已审阅：华为AscendCL YOLOv5静态图验证NPU环境→固定现有YOLOv8n ONNX→匹配ATC/SoC生成OM→检查前后处理/输出→相机和导航并发。Ultralytics Ascend封装作为兼容性验证后的复用候选；MindX文档曾返回403，非必需依赖。不下载运行未经版本匹配的样例，不升级ROS系统环境来追随新接口。详情及原始链接见《Atlas实物复现资料指南》第5节。

## 6. 打包与当前验证状态

```bash
python scripts/package_collection_bundle.py --output deliverables/atlas-collection-source.zip
```

包内只含采集所需源码、模板、相关测试和说明；哈希见bundle_manifest.json。视觉基准保留在本机runs，默认不打包私人图像或模型。源代码可在ARM部署，不代表x86二进制可直接使用；需板端兼容依赖。

新ROS入口尚待Ubuntu/Gazebo和Atlas实际执行；不因Windows测试通过更新硬件readiness。完整资料入口仍在工程docs/hardware，原件保留F:\WHEELTEC。

本轮本机验证记录：91项单元测试通过，`runs/collection_acceptance/summary.json`完整验收6/6通过。`runs/atlas-vision-baseline-v2/manifest.json`包含2张本地图像×2个CPU模型输出及产物哈希；不是家庭准确率。Windows盘点输出为`runs/collection-inventory-windows.json`，不冒充Atlas盘点。打包后校验逐文件哈希并在独立临时目录执行包内测试。
