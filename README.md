# hw_soft_robot — 家庭安全巡检机器人

当前仓库包含一套可在Windows独立运行的家庭巡检软件原型，以及后续Ubuntu/ROS 2和官方硬件适配所需的稳定接口。

真实视觉 V2：电脑网页新增框选对象、已知状态参考、人脸登记／匹配、姿态和区域候选。用户 8 张素材、灯态真实小样本训练及动作开发视频均保留成功／失败证据；它们尚未达到全部场景可靠识别。使用与边界见 [视觉 V2 实测](docs/visual_detection_v2.md)。燃气／烟雾按最新要求后置。

电脑真实视觉验证工具已可独立运行：执行 `scripts\run_pc_vision_console.bat`，打开 `http://127.0.0.1:8001/`，导入图片／视频，查看原图、标注录像与报告。当前为通用目标与姿态基线，各家庭风险保持未知；使用与实测边界见 [电脑端说明](docs/pc_vision_validation.md)。摄像头尚待接入实测。

最新路线（r11）：Gazebo 只验收六类场景与巡检闭环，真实视觉在电脑端单独用真实图片／摄像头验证。仿真服务已停用真实视觉模型入口；执行顺序见 [初赛验证路线](docs/preliminary_validation_plan.md)。仿真验收命令：`python scripts/audit_gazebo_scenarios.py`，本轮 8/8 实测结果保存在 `runs/gazebo-scenario-audit-r11-ros-state/`。

2026-10-31：已增加两套 YOLOv8 ONNX 检测／姿态基线（n 轻量、s 增强），接入现有巡检和控制台。方案、复现与边界见 [实施说明](docs/yolov8_implementation.md)，实测证据见 [测试结果](docs/yolov8_test_results.md)。通用预训练权重不具备家庭状态、身份或确诊跌倒能力。

## 已实现

- **真实A*导航**：网格路径规划、动态障碍、重新规划与轨迹证据；
- **配置化场景**：巡检点、主/备用观察位、检测器和参考图像均由JSON配置；
- **检测器插件**：当前为参考图像规则基线，真实读取图像并输出结果和指标；
- **主动复核**：不确定或低置信度异常触发第二观察位；
- **事件驱动报告**：JSONL即时落盘、HTML增量更新、实测报告延迟；
- **证据链**：保存每次观察的图像、位姿、检测方法、相似度与导航恢复过程；
- **数据工具**：合成资产生成、独立评估集、按拍摄批次划分真实数据；
- **自动验收**：单元测试、场景校验、感知评估及三种演示一键运行。

## 快速开始

### 环境

- Python 3.10+
- NumPy
- OpenCV

```powershell
python -m pip install -r requirements.txt
```

### 一键演示

双击 `run_demo.bat`，或执行：

```powershell
python scripts/run_demo.py --scenario anomaly_review --open
```

### 一键完整验收

双击 `run_checks.bat`，或执行：

```powershell
python scripts/run_all_checks.py
```

验收汇总：`runs/windows_acceptance/summary.json`。

## 三种演示场景

| 场景 | 命令 | 验证内容 |
|---|---|---|
| 正常巡检 | `python scripts/run_demo.py --scenario default` | 三个巡检点、A*导航、正常结果与报告 |
| 异常与主动复核 | `python scripts/run_demo.py --scenario anomaly_review` | 首次不确定后移动复核、异常证据和实时报告 |
| 动态障碍恢复 | `python scripts/run_demo.py --scenario obstacle_recovery` | 路径阻塞后真实A*重规划 |

其他常用命令：

```powershell
# 场景、图像与路径校验
python scripts/validate_scene.py

# 在独立合成测试集上计算真实指标
python scripts/evaluate_perception.py

# 全部单元测试
python -m unittest discover -s tests -v

# 只运行一个巡检点
python scripts/run_demo.py --point living_window
```

## 输出文件

每次任务在 `runs/<任务ID>/` 下生成：

```text
events.jsonl           巡检事件与多次观察记录
report_metrics.jsonl   每次报告更新的实测延迟
report.html            自动刷新的综合巡检报告
map.svg                实际A*路径图
evidence/              主观察位与复核图像证据
```

## 项目结构

```text
robotclaw/        RobotBackend、数据模型、场景加载、仿真后端
navigation/       GridMap与A*路径规划
perception/       检测器接口、参考图像基线、评估指标
mission/          巡检、检测、复核与恢复状态机
reporting/        JSONL事件日志、HTML报告与地图
configs/          可扩展家庭场景
scripts/          演示、评估、数据划分与验收入口
tools/            可复现合成资产生成
tests/            自动化测试
docs/             数据规范、展示口径与Ubuntu交接文档
```

## 重要边界

- 参考图像基线不是训练后的神经网络；
- 合成测试集结果只验证软件链路，不能代表真实家庭准确率；
- Windows A*仿真不能替代Ubuntu Nav2、Gazebo和官方硬件验证；
- 当前尚未接入官方底盘、雷达、深度相机、麦克风或扬声器。

## 文档

- [数据集目录与整理状态](docs/dataset_directory_status.md)：原始门窗、门/窗拆分、窗户剔除后数据、可恢复备份和其他候选资料的路径、数量及使用边界（2026-11-17核对）。
- [实机采集部署准备包](docs/hardware/collection_quickstart.md)：独立单点/多点与计划备用位采集、只读盘点、配置模板、取消与报告、视觉迁移基准；默认只校验，未新增实机运行证据。
- [Atlas 实物复现资料指南](docs/hardware/atlas_reproduction_guide.md)：Ubuntu 22.04／ROS2 Humble 路线，逐环节对应厂家文档、源码、现场步骤和验收依据；首轮导航采图与报告，当前未执行实物部署。
- [外部硬件资料索引](docs/hardware/wheeltec_materials.md)：WHEELTEC/R680 原始资料因空间原因存放在 `F:\WHEELTEC`，含分类、Atlas 源码与例程入口、完整清单和阅读状态；工程根目录仍为 `E:\hw\soft\robot`。
- `docs/fall_camera_usage.md`：跌倒候选验证台（摄像头/视频回放）的使用说明与实测结论；
- `docs/face_camera_usage.md`：USB 摄像头人脸登记与实时识别（对应 K230 例程）的使用说明与实测边界；
- `docs/training_env_usage.md`：`.venv-train` 训练环境的实测清单、四类任务命令与本机踩坑记录；
- `docs/public_datasets.md`：视觉训练可用公开数据集清单、许可与下载可达性实测；
- `docs/windows_prototype.md`：原型能力与初赛展示口径；
- `docs/real_data_guide.md`：真实数据采集、划分与评估规范；
- `docs/ubuntu_handoff.md`：Ubuntu/ROS 2适配步骤；
- `docs/development_baseline.md`：环境基线与功能边界；
- `docs/presentation_outline.md`：初赛PPT和Demo组织建议。

## 下一步

控制台 r9 增加真实图像人体／姿态模型与公开样例实验；使用、漏检结果及性能边界见 [human_pose_experiments.md](docs/human_pose_experiments.md)。初赛演示包见 `deliverables/submission/README.md`。官方硬件接入清单见 [hardware_integration_contract.md](docs/hardware_integration_contract.md)。

控制台 r8 增加默认环境风险停止模式，说明与实跑证据见 [risk_stop.md](docs/risk_stop.md)。

六类场景的预设、10 项全局巡检与证据来源见 [all_risk_simulation.md](docs/all_risk_simulation.md)。新增对象使用 Gazebo 模型反馈的虚拟观测，不代表视觉模型或真实传感器能力。

控制台新增“场景预设”：先设置窗户、灯具及遮挡并应用到 Gazebo，再启动四观察点全局巡检。使用方法与两组实测报告见 [preset_global_patrol.md](docs/preset_global_patrol.md)。当前两个目标执行规则检测，其他点仅采集。

实时上位机首版见 [operator_console.md](docs/operator_console.md)：在 Ubuntu 执行 `bash scripts/run_operator.sh` 后，通过浏览器启动/取消巡检、查看地图与相机、确认告警和查询报告。六类需求实际覆盖状态见 [requirements_traceability.md](docs/requirements_traceability.md)。

已实测的遮挡换位复核、灯具关闭/开启案例和图像证据见 [active_review_and_lamp.md](docs/active_review_and_lamp.md)。当前方法仍为指定 Gazebo 材质的规则基线，不代表真实家庭识别能力。

已实现 `Ros2Nav2Backend`，完成默认世界单点导航与采图。家庭 Gazebo V1 增加三房间世界、配套导航地图、三个观察点、俯视相机和 TF 轨迹证据；运行说明见 [家庭仿真](docs/home_simulation.md)。当前家庭仿真仅验证导航与采集，后续需调整相机视角、接入真实视觉模型并验证主动复核和动态障碍恢复。

