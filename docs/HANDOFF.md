# hw_soft_robot 跨设备/跨GPT交接文档

> 本文件是恢复项目工作上下文的交接摘要，不是逐字聊天记录。新设备上的GPT应先阅读本文件、`AGENTS.md`和`README.md`，再继续开发。

## 2026-11-21 资料与目录速查

工程位于 `E:\hw\soft\robot`，厂家原件位于 `F:\WHEELTEC`。当前按赛事 **S100 差速 Plus** 整理部署资料，**RK3588 是赛事方转述的芯片信息**，主控板完整型号、芯片后缀、系统及 ROS 版本待实机确认。Atlas／R680 记录供查阅此前的方案。

| 要找的内容 | 入口 |
|---|---|
| 厂家资料总目录、原件清单、手册阅读状态 | [WHEELTEC 资料入口](hardware/wheeltec_materials.md)、[原件清单](hardware/wheeltec_files.csv)、[阅读索引](hardware/wheeltec_reading_index.md) |
| S100 接线、车型、URDF、导航参数、回充 | [S100 查阅索引](hardware/s100_materials.md)、[源码包盘点](hardware/s100_source_inventory.json) |
| 底盘、雷达、相机到导航采图的部署步骤 | [采集部署说明](hardware/collection_quickstart.md)、[原 Atlas 复现指南](hardware/atlas_reproduction_guide.md)。后者的板卡专用步骤需按实机重核 |
| 项目采集入口与配置 | [采集入口](../scripts/run_collection.py)、[实机盘点工具](../scripts/inspect_robot_environment.py)、[S100 配置模板](../configs/s100_collection.template.json)、[原 Atlas 配置模板](../configs/atlas_collection.template.json) |
| 原始及筛选版训练数据 | [数据集目录状态](dataset_directory_status.md)，原始及初筛数据位于 `data/public/` |
| 门、窗、室内火烟训练副本 | `data/curated/training_v1_20261117/`，各子目录有 `data.yaml`。见[规范化记录](training_data_normalization.md)和[框标注预览](../runs/dataset_annotation_review/training_v1.html) |
| 门开关状态模型优化 | 低学习率对照于 2026-12-02 完成。81 张网图 A 组的场地复测 mAP@50–95 为 81.09%。训练过程、固定阈值表现、最佳权重路径和板端进度见[门模型优化记录](door_model_optimization.md)。 |
| S100 板端门检测 | 2026-11-28 已部署 300 张网图混训版。网页和触屏在「门检测」中可切换场地版 `yolov8n3`、99 张网图版和 300 张网图版。见[启动命令](hardware/s100_project_commands.md)和[最新部署记录](../deliverables/s100_door_mixed_web300_20261128/README.md)。 |

后续部署先核对赛事板卡、镜像及厂商工作空间，再对照 S100 实际传感器和车型参数配置。首轮验收顺序是原厂底盘与传感器 → 建图定位 → 单点和多点采图 → 取消、失败处理及报告。视觉迁移在采集链路之后开展，若确认 RK3588，沿用 PC 训练和 ONNX 基准，板端加速按 RKNN 适配。当前尚无赛事硬件实跑记录。

S100资料更新（2026-11-18）：用户提供赛事S100差速Plus产品图，转述主控RK3588，具体板卡未确认。已新增`docs/hardware/s100_materials.md`及`s100_source_inventory.json`。F盘有S300/S100共用接线图，但图示Orin Nano 4G/Gemini pro，不证明赛事配置；多主控Humble源码包含S100_diff模型/导航参数，Atlas/Orin/X5的S100导航参数内容一致。当前默认mini_mec、相机astra_pro，不能照搬；示例footprint0.40×0.32m与宣传尺寸0.437×0.347m有差异，需现场核对。旧Atlas/R680计划保留为历史假设，未确认RK3588镜像、下位机和精确传感器。仅查资料，不改厂商配置、不安装或验收实机。

训练数据规范化（2026-11-18，原目录未改）：`data/curated/training_v1_20261117`已生成门/窗/火烟三副本及各自data.yaml。窗1200/257/257、门2497/535/535、火烟1143/245/245另隔离4张。32张EXIF像素与标签同步转正为PNG、窗385/门256行多边形转Detect框。按来源前缀+dHash≤6+pHash≤8并组，火烟再加CLIP≥.92及代表图人工场景合并；整组划分，输出重算阈值内跨集合候选为0。保守过度合并存在，不能声称已证明全部视频/住宅无泄漏；全量状态语义复标未完成，逐图semantic_review_queue明确待审。未训练，旧权重不能用于新测试集独立成绩。工具`scripts/prepare_training_datasets.py`、新增6项测试，详细验证和用法见`docs/training_data_normalization.md`。新预览`runs/dataset_annotation_review/training_v1.html`。

火烟室内初筛（2026-11-17）：从原始6500对独立复制为`data/public/home_fire_indoor/`，1637对（832/274/531），图片及标签哈希与原件一致、配对通过，原件不改。全库CLIP候选排序＋1797张室内候选缩略图人工复核，保留1626张，抽查其他候选补入11张；其余4863张仍在原目录待复核，可能漏选室内，不应称为全是室外。室内范围含住宅及商铺，非纯家庭；原划分/标签/EXIF保留，未消除同场景泄漏。副本README、逐文件溯源及全量筛选记录齐全，预览`runs/dataset_annotation_review/home_fire_indoor.html`，未训练。

火烟预览修复（2026-11-17）：`runs/dataset_annotation_review/home_fire.html`及合并入口已支持6500张火烟叠加、类别/划分/空标签筛选。用户报告三张框偏移，定位为EXIF8自动旋转图片而旧预览未旋转框；已修复八种方向的坐标转换，四例复核及针对性交互检查通过，原图/标签未改。Home-fire有33张非默认EXIF图片；`val_403`与`train_859/train_1620/train_2347`同场景跨划分，应记录为场景级泄漏案例，尚未全库近重复审计。重建预览使用`.venv-yolo\Scripts\python.exe work/build_annotation_review.py`。

Home-fire下载（2026-11-17）：作者GitHub Release v1.0.0原包已保存至`data/public/home_fire/archives/`，解压到`dataset/train|val|test/images|labels`，分别3900/1300/1300对，共6500对。原包约1.82 GB，解压约1.83 GB；全部ZIP CRC、图片完整解码、配对与标签结构检查通过，本地原包和逐文件SHA256留存在`provenance/`。135份空标签、2组精确重复保留，无跨划分精确重复组；近重复及视频泄漏、语义标注未审计。三个原包未附类别配置，ID语义训练前确认。作者声明CC BY-NC 4.0，许可与来源表已保存。未修改已有门窗数据、未训练或接入硬件。详见`data/public/home_fire/README.md`及`docs/dataset_directory_status.md`。

门数据标签同步（2026-11-17，最新）：用户手动删图后，仅移出351份孤立标签（train 341、test 10），未再删图。门数据当前2976/368/223，共3567对；图/标配对、保留文件和备份SHA256已验证，当前manifest/README及目录状态文档已同步。恢复清单位于`data/quarantine/door_label_cleanup_20261117/`。本轮未修改窗数据及原始四类数据，未训练；下文门3918张是历史快照。

数据目录快照（2026-11-17，圆窗清理后）：见 [数据集目录与整理状态](dataset_directory_status.md)。原始四类7601张、门二类3918张未修改；窗数据在外立面清理基础上，再移出71张圆形/椭圆形窗户图及配对标签，当前train/valid/test为1552/124/38张，共1714对。拱顶矩形窗保留。备份、SHA256及恢复清单位于`data/quarantine/window_round_cleanup_20261117/`；当前manifest/README已同步，保留文件和备份哈希及图/标配对验证通过。未训练模型，下文1785张为历史数量。

窗户数据清理（2026-11-16）：用户手动删图后，`data/public/window_status_2class`原剩2770张图、3683份标签；已移出913份孤立标签，并按人工视觉检查移出985张明确外立面图及配对标签。现train/valid/test为1618/127/40张，共1785张，配对验证通过。移出文件及恢复操作清单保存在`data/quarantine/window_cleanup_20261116/`，原拆分manifest/README也备份在那里；当前manifest/README已同步。按870个来源文件名组预览、逐图复核993个候选版本，保留室内向外视角及不明确样本；并非完整室内纯净度、状态标签或数据泄漏审计。门数据与原始四类数据未改动。

门窗数据拆分（2026-11-16）：原件`data/public/window_door_candidates/Window Door Status Detection.v2i.yolov8`不改，按标签复制为`data/public/door_status_2class`（3918张）和`data/public/window_status_2class`（3683张），均含train/valid/test、独立data.yaml和溯源哈希清单。类别分别重编号0=closed、1=open；原多边形格式、原划分及潜在泄漏保留，未做清洗或训练。明细见`docs/window_door_training.md`顶部及各数据集README。

采集部署准备实现（2026-11-12，后续授权优先于旧“仅文档”记录）：用户要求逐项开展无实机准备。已新增独立采集入口`run_collection.py`、Atlas待填模板、只读环境盘点、显式主备用位采集、取消终态/未完成点与摘要、图像时间戳元数据、YOLOv8n检测/姿态CPU迁移基准及源码打包工具。使用见 [采集快速说明](hardware/collection_quickstart.md)。现有VM地址SSH不可达，尚未新增ROS/Gazebo或Atlas运行证据，不能标记硬件READY。此前资料计划中的“本轮不改代码”是历史阶段边界，现已按新授权实施源码准备；不包含现场安装或运动。

本轮验证：91项单元测试、完整验收6/6通过，日志见`runs/collection-unit-tests.log`和`runs/collection_acceptance/summary.json`；CPU迁移基准为`runs/atlas-vision-baseline-v2/`，2张图×检测/姿态2模型，原始张量与解码/哈希齐全。部署源码包由`package_collection_bundle.py`生成，未包含模型权重、私人图像、厂家原件或现场运行证据。

视觉与编译路线整合（2026-11-12）：已更新 [复现指南第5节](hardware/atlas_reproduction_guide.md#5-第二阶段资料路线不列入首轮验收)：本地Atlas包未找到YOLO；Orin/X5另有平台相关示例；华为官方提供Atlas YOLOv5入门例程，当前Ultralytics另有Ascend集成参考。路线为首轮导航采图→官方例程验证NPU→现有YOLOv8n/姿态迁移→输出对照及导航并发→真实风险闭环。C++首选板端本机编译，交叉编译后置；ONNX→OM另行验证。本轮仅文档更新，未安装、编译、转换模型或下载运行网络样例；MindX PDF本次重开403，保留为待核验备选。

Atlas复现资料指南（2026-11-12）：用户确定先按Atlas／Ubuntu 22.04／ROS2 Humble规划；实机暂不可连接，首轮目标为原厂功能、真实建图定位、单点/多点采图、取消/失败处理与报告。已固化 [逐环节资料指南](hardware/atlas_reproduction_guide.md)，包含20份原件入口、阅读状态、源码、版本差异、现场信息及A–G验收步骤。本轮仅文档整理，未安装、编译、烧录或修改运行代码；NPU/风险模型/语音与触屏后置，实机字段仍待确认，不标记硬件READY。

外部资料存放约定（2026-11-12）：工程根目录为 `E:\hw\soft\robot`。因存储空间原因，实际硬件平台原始资料单独存放于 `F:\WHEELTEC`；这是外部参考库，不是另一个工程目录。后续硬件相关任务从 [WHEELTEC 资料入口](hardware/wheeltec_materials.md) 查分类和原件路径，按需读取，无需整体复制进工程。文件清单和阅读状态为盘点快照，查阅以 F 盘实际文件为准。

## 最新进展（2026-10-31）

硬件资料补充（2026-11-11）：用户提供 `F:\WHEELTEC`，明确为本项目实际硬件平台资料。已完成全目录盘点及重点资料初读，含 WHEELTEC ROS 通用资料、R680 底盘、Humble 多主控源码、串口/CAN、相机/Nav2、语音和 OpenClaw。详细记录见 `docs/hardware/wheeltec_materials.md`，完整 1496 项清单见 `docs/hardware/wheeltec_files.csv`，重点手册阅读状态见 `docs/hardware/wheeltec_reading_index.md`。实机子型号、主控、传感器、系统和板卡版本仍需核对；未连接、烧录或控制硬件。下文“官方硬件资料未知”等旧背景应结合此补充理解，但不能据资料存在宣称硬件适配已完成。

真实视觉 V2（最新）：用户要求优先视觉，燃气／烟雾／其余传感器后置；提供 `E:\hw\soft\robot\test_images` 共 8 张。新增 YuNet＋SFace 本地登记／匹配、手动配置照护角色；CLIP ROI 零样本及本地参考候选；YOLO17 区域／时序与快速人体框下移候选。网页可画 ROI、保存／清除已确认参考、预览并选择脸录入。窗口两参考回放 open／closed 不计独立准确率，正式家庭库未自动登记。真正训练了 CLIP 灯态岭回归头：20 张原始训练，验证／测试各 5，分别正确 3、拒识 1、错 1，另有公开未亮灯泡误判 on，不能宣称灯态已可靠解决。URFD 两段最初均未报警，漏报保留；加入快速下移候选后跌倒开发片段约 3.87s 触发、ADL 未触发，但不是独立准确率。代码和模型只在电脑，未访问摄像头，不回灌 Gazebo。详情 `docs/visual_detection_v2.md`；网页仍 `http://127.0.0.1:8001/`。当前未达到全部视觉可靠识别。

电脑真实视觉 V1：Gazebo r11 的 8/8 通过记录复核后，新增 `pc_vision/`，在 Windows `http://127.0.0.1:8001/` 独立运行。网页导入真实图片／视频，n／s 两档推理，保留 PNG、叠加图、逐帧 JSON／SHA256、H264 录像、报告，支持取消／失败。公开行人视频两档各 40 帧，原图／叠加图哈希和 MP4 解码通过；实际 HTTP 上传／处理、损坏输入、取消、Range206 已验证。摄像头仅有显式 CLI 入口，未打开或实测。模型仍只是 COCO Detect＋17 点 Pose，所有家庭风险 UNKNOWN；门窗、烟雾、身份、跌倒权重及数据待补齐。电脑端不控制 Gazebo。使用与证据见 `docs/pc_vision_validation.md`；启动 `scripts/run_pc_vision_console.bat`。现有 PPT／提交包暂未更新。

用户最新路线调整（r11，优先于下文旧记录）：先验收 Gazebo 六类场景流程；通过后在 Windows 电脑用真实图片、再接电脑摄像头验证模型、录像和生成报告。Gazebo 不运行真实视觉模型。控制台仅保留虚拟人员观测，API／worker 拒绝 MediaPipe／YOLO 巡检模式，两个实验 POST 入口停用；原模型代码及历史报告保留供电脑独立测试。验收脚本 `scripts/audit_gazebo_scenarios.py` 实际执行 4 组全局巡检＋4 组风险停止，逐点检查冻结预设、模型反馈、图片、结果与停止清单，最终结果见 `runs/gazebo-scenario-audit-r11-ros-state/summary.json`，不可仅凭用例或代码存在宣称通过。最新实施顺序和提交证明边界见 `docs/preliminary_validation_plan.md`。

YOLOv8 实施更新（r10）：按用户要求收敛为 `edge`（n）与 `enhanced`（s）两套可执行 ONNX 检测＋17点姿态基线，配置为 `configs/vision_profiles.json`。两端公开样例对照、12 组官方解码一致性校验和一轮轻量版真实 Nav2／相机巡检已执行；详情见 `docs/yolov8_implementation.md` 与 `docs/yolov8_test_results.md`。人员点使用真实图像推理，不能确认身份／跌倒，未检出也保持 UNCERTAIN；门窗电器烟雾等定制权重仍待数据。此前三档文件为历史设计，MediaPipe 数据不是 YOLO 数据。Windows 专用导出环境 `.venv-yolo` 含 PyTorch，Ubuntu 同名环境仅装 ONNX Runtime，不改变 ROS Python。控制台新增两档人员来源及对照实验；不是已完成真实家庭全场景模型。

视觉选型设计更新：用户指定后续以 YOLOv8 系列为共同基准，先设计轻量／均衡／增强三档，再按实际 GPU／NPU 选择。设计见 `docs/yolov8_visual_architecture.md` 和 `configs/vision_profiles.design.json`；后者仅为设计数据，不是运行配置。当前 r9 人体仍为 MediaPipe，尚未将这些方案全部训练或部署；不要把旧实验指标表述为 YOLOv8 效果。

控制台 r9：已接入 OpenCV Zoo MediaPipe ONNX 人体检测与 33 点姿态模型，新增公开样例“视觉实验”和人员真实相机模式。3 张公开原图×5 个干扰版本，两端各 45 次调用；保留足球与篮球漏检，不报告家庭准确率。真实图像巡检任务 `20261031-115505-aede85b5` 完成，三个简化人偶均无法确认，无虚拟标签回退。短时跟踪与地面／休息区规则模块已做逻辑测试，真实跌倒视频效果待数据；通用门窗电器模型尚未完成。全堵探针已验证 Nav2 不可达反馈并清除测试障碍；详见 `docs/human_pose_experiments.md`。已生成 `deliverables/submission/` 初赛材料、实际 ROS 录像和硬件适配清单，官方硬件仍 NOT_READY。新增一次移动障碍穿越验证，Nav2 28.8 秒到达并清除测试物。最终 Windows/Ubuntu 各 59 项单元测试、6/6 完整验收通过，前端 8 项测试与构建通过。

控制台 r8：全局巡检默认启用环境风险停止策略，优先检查燃气／烟雾，ABNORMAL 或 UNCERTAIN 时停止后续巡检，以 HALTED 结束并列出未检查点；可手动切换继续巡检演示模式。报警、失联、蒸汽三组 Gazebo 实跑已停止并保存证据；修正启动初始化后冷启动正常任务 10 项完成。新增 `mission/risk_policy.py` 与风险响应 JSON，核心仍仅调用 RobotBackend。修复世界过早 READY（必须等待 Nav2 生命周期管理器激活）。Windows/Ubuntu 50 项单元测试、6/6 完整验收通过，前端 7 项测试及构建通过。不是连续环境监测、自主撤离或硬件急停验证。详见 `docs/risk_stop.md`。

控制台 r7：新增门、厨房电器、燃气／烟雾、地面障碍、人偶授权、老人姿态和儿童区域的可切换 Gazebo 资产与虚拟观测通道。扩展全局巡检 10 项，新增虚拟通道保存原始模型姿态／时间戳／来源，失联和蒸汽为 UNCERTAIN。普通相机规则仍只覆盖窗户／灯具；新增场景不是视觉识别或真实传感器。正常对照与组合异常各完成 10 项；Windows/Ubuntu 完整验收与 43 项单元测试通过，前端 6 项测试和构建通过。详情见 `docs/all_risk_simulation.md`。

2026-10-31：控制台 r6 新增命名场景方案库，保存实际状态与巡检策略，支持加载、覆盖和删除，SQLite 持久化。加载不修改 Gazebo；仍需明确应用。Windows/Ubuntu 完整验收 6/6、38 项单元测试通过，前端 5 项测试与构建通过；Ubuntu API 保存/删除及不改变世界状态已验证。未增加风险检测类别。使用见 `docs/preset_global_patrol.md`。

新增场景预设与全局巡检：控制台先应用窗户、灯具和遮挡状态，再按独立判定标准巡检四个观察点。已在 Ubuntu Gazebo 完成组合异常（开窗、开灯、遮挡后换位复核）与正常对照（关窗、关灯）两次全局任务。两个目标执行规则检测，卧室、厨房仅采集，不能计为正常。任务冻结设置和策略，运行时禁止改动，世界重启后必须重新应用。当前 Windows/Ubuntu 各 35 项单元测试、6/6 完整验收通过，前端 5 项测试和构建通过。操作与证据见 `docs/preset_global_patrol.md`。后续仍需补齐其余风险资产、检测和独立数据模型验证。

新增 P2 阶段：Gazebo 固定遮挡下首次 UNCERTAIN、移动到备用观察位后 ABNORMAL 的主动复核已实测；指定灯具 off/NORMAL、on/ABNORMAL 两个案例已实测。控制台新增三项可执行场景和首次/复核图像对比。规则仍限定于仿真材质，未部署通用视觉模型。当前 Windows/Ubuntu 各 27 项测试、6/6 验收通过，前端 4 项回归测试通过。详见 `docs/active_review_and_lamp.md`。

已新增实时 Web 上位机：`operator_ui/`（FastAPI、React/TypeScript、WebSocket、SQLite），Ubuntu 运行 `bash scripts/run_operator.sh` 后从当前 VM 地址 `http://192.168.75.128:8000` 使用。支持托管世界启动/停止、三种已有任务、实时相机/TF、取消、告警确认和历史报告。已实测取消返回 Nav2 状态 5，取消后位置稳定、世界重启后任务正常。Windows 与 Ubuntu 均通过 25 项测试及 6/6 完整验收。详细说明：`docs/operator_console.md`；六类需求状态：`docs/requirements_traceability.md`。其余风险场景与视觉模型尚未完成，不能将上位机首版视为全赛题完成。

下文早期 Windows 状态保留作背景。当前已在 VMware Ubuntu 22.04.5 / ROS 2 Humble 中实现 `Ros2Nav2Backend`，完成默认世界单点、自建家庭世界三点导航与采图，以及窗户关闭/打开两次图像判断和异常报告。核心 `PatrolMission` 保持复用。详见 `docs/home_simulation.md`、`docs/window_simulation.md` 和 `runs/ubuntu_gazebo_verified/`。仿真规则检测仅针对指定材质和窗体，不代表真实家庭准确率；尚未接入官方硬件。

## 1. 用户目标与赛事方向

用户参加2026华为嵌入式软件大赛实物组，已确定赛题一“家庭巡检机器人”。希望先在没有官方实物的条件下完成高完成度初赛作品，再迁移到官方机器人。

赛事方补充信息：

- RobotClaw不限定技术架构、开发框架和实现方式，可使用开源项目、大模型和Agent框架；
- 重点是家庭真实需求、移动感知、智能决策、任务执行、创新性、功能实现和展示效果；
- 官方硬件包括轮驱小车底盘、带驱底层主控、深度相机、激光雷达、14寸触摸屏、阵列麦克风和扬声器；
- 晋级后提供详细资料和开发手册；
- 准确性、报告实时性、场景扩展能力都是可创新方向；
- 初赛提交文档，可包含PPT、视频、源代码和Demo。

## 2. 已确定的技术路线

- 作品主线：家庭安全巡检，主动复核，实时报告，场景插件化；
- 当前采用保守开发基线Ubuntu 22.04 + ROS 2 Humble，但官方OS/ROS/计算平台尚未确认；
- 核心代码必须与ROS和硬件解耦；
- 当前Windows原型使用Python、NumPy、OpenCV；
- 当前检测为参考图像规则基线，不是训练后的神经网络；
- 合成数据只验证软件链路，不代表真实家庭准确率；
- 后续真实模型需要独立采集家庭图像，按拍摄批次划分数据，防止相邻帧泄漏。

## 3. 当前已实现

1. `RobotBackend`硬件抽象及`SimBackend`；
2. 四邻域A*网格导航、动态障碍和真实重规划；
3. JSON场景：三个巡检点、主/备用观察位、检测器和参考图像；
4. `ReferenceStateDetector`：真实读取图像，输出状态、置信度、相似度和推理耗时；
5. 不确定或低置信度异常触发第二观察位主动复核；
6. `IDLE/NAVIGATING/OBSERVING/REVIEWING/RECORDING/REPORTING/COMPLETED/FAILED`状态机；
7. JSONL事件日志、增量HTML报告、图像证据、A*轨迹图和报告延迟实测；
8. 正常、异常复核、障碍恢复三种演示；
9. 合成数据生成、独立评估集、按采集批次的数据划分工具；
10. 一键演示、完整验收、真实数据与Ubuntu交接文档。

## 4. 验证状态

最近一次完整验收时间：2026-10-30 01:13:11（项目本机时间）。

- 14项单元测试通过；
- 场景与36个图像文件校验通过；
- 6/6验收步骤通过；
- 正常、主动复核、障碍恢复三个Demo全部完成。

验收汇总：`runs/windows_acceptance/summary.json`。
主动复核报告：`runs/accept-20261030-011311-anomaly/report.html`。
障碍恢复报告：`runs/accept-20261030-011311-obstacle/report.html`。

上述输出可由脚本重新生成，路径中的时间戳会变化。

## 5. 常用命令

```bash
python -m pip install -r requirements.txt
python scripts/validate_scene.py
python -m unittest discover -s tests -v
python scripts/evaluate_perception.py
python scripts/run_demo.py --scenario default
python scripts/run_demo.py --scenario anomaly_review --open
python scripts/run_demo.py --scenario obstacle_recovery
python scripts/run_all_checks.py
```

Windows也可双击`run_demo.bat`和`run_checks.bat`。

## 6. 下一步

1. 在新设备先运行完整验收，确认迁移无文件缺失；
2. 准备Ubuntu 22.04虚拟机与ROS 2 Humble；
3. 实现`Ros2Nav2Backend`：`NavigateToPose`、TF/里程计、相机、取消导航和安全停止；
4. 在Gazebo完成一个真实巡检点的导航与图像采集，保持`PatrolMission`不变；
5. 采集真实家庭数据，替换/增加真实视觉模型；
6. 获官方手册后确认CPU架构、OS、ROS版本、SDK、传感器接口与部署限制，再实现厂商适配。

## 7. 新设备GPT的建议首条指令

```text
请先阅读项目根目录AGENTS.md、docs/HANDOFF.md和README.md，再检查当前代码与测试。
不要重写已有核心架构，不要将合成数据指标表述为真实场景准确率。
先运行完整验收并报告结果，然后从docs/ubuntu_handoff.md中的Ros2Nav2Backend开始继续。
```
