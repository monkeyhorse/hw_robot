# AGENTS.md — hw_soft_robot 项目交接指南

本文件供后续维护者和编码代理阅读。完整项目背景见 `docs/HANDOFF.md`。

## 外部硬件资料入口

工程位于 `E:\hw\soft\robot`；因存储空间原因，WHEELTEC/R680 原始硬件资料单独保存在 **`F:\WHEELTEC`**，不在工程内。硬件适配、Atlas 部署、驱动或厂商例程相关任务先阅读 `docs/hardware/wheeltec_materials.md`；完整文件清单为 `docs/hardware/wheeltec_files.csv`，重点手册状态见 `docs/hardware/wheeltec_reading_index.md`。按需去 F 盘读取原件，无需复制整个资料库到工程。若 F 盘不可访问，先核对资料盘位置；资料存在不代表实机已接入。

赛事当前按 S100 差速 Plus 整理资料，主控据赛事方转述为 RK3588，具体板卡、镜像和 ROS 版本待确认。优先查 `docs/hardware/s100_materials.md` 和 `docs/HANDOFF.md` 顶部速查。此前 Atlas／R680 复现指南保留为流程参考。首轮实物范围为导航、真实采图和报告，风险识别与 NPU 后置。

2026-11-12后续授权已进入无实机源码准备阶段，新增独立采集入口、模板和工具，见 `docs/hardware/collection_quickstart.md`。此前“仅资料”描述为历史阶段；尚未进行现场安装/ROS实跑/硬件验收。硬件配置模板默认拒绝执行，离线校验与实机验证分开记录。

## 项目目标

完成华为嵌入式软件大赛实物组赛题一：家庭自主安全巡检机器人。核心闭环为：移动导航 → 图像检测 → 不确定结果主动复核 → 异常告警 → 实时报告。

## 当前状态

Windows软件原型已完成：A*与动态重规划、JSON场景、参考图像检测器、主动复核、事件日志、增量HTML报告、评估与数据划分工具、自动化验收。不是官方硬件成品。

## 强制工程边界

- 核心任务、感知和报告保持ROS/硬件无关；ROS或厂商调用只能放在`RobotBackend`适配器。
- 当前`reference_image_baseline`不是深度学习模型，合成数据结果不得写成真实家庭准确率。
- 不得声称已接入官方底盘、Nav2、雷达、深度相机或语音硬件，除非已有真实运行证据。
- Ubuntu 22.04 + ROS 2 Humble只是保守开发基线，不是赛事方确认环境。
- 保持Python 3.10+兼容；当前依赖见`requirements.txt`。
- 修改功能后运行`python -m unittest discover -s tests -v`，完整变更运行`python scripts/run_all_checks.py`。

## 下一阶段

在Ubuntu实现`Ros2Nav2Backend`，先完成一个Gazebo巡检点的真实导航和相机图像采集，复用现有`PatrolMission`。随后接入真实家庭数据模型，再进行官方硬件适配。

## 阅读顺序

1. `docs/HANDOFF.md`
2. `README.md`
3. `docs/development_baseline.md`
4. `docs/ubuntu_handoff.md`
5. `docs/real_data_guide.md`
