# 家庭 Gazebo 仿真 V1

本阶段建立可重复生成的简化家庭环境，验证 ROS 2 / Nav2 跨房间导航、相机采集和报告。它是合成仿真，不代表真实家庭检测能力，也未接入官方机器人。

## 模型与地图

- 10 m × 8 m 室内环境，包含客厅、卧室、厨房和连接通道。
- 碰撞模型包含墙、门口、沙发、床、厨柜和餐桌；门窗、灶台具有可见模型。
- 沿用 TurtleBot3 Waffle 机器人和 Gazebo 相机、激光雷达插件。
- `tools/build_home_sim.py` 从同一布局生成 SDF 世界、0.05 m 分辨率 PGM 导航地图、地图 YAML 与三个巡检点。地图为模型生成的已知地图，不是 SLAM 实测地图。
- 固定俯视相机输出 `/home_overview/overview/image_raw`，机器人相机输出 `/intel_realsense_r200_depth/image_raw`。

## Ubuntu 运行

要求已安装 ROS 2 Humble、Nav2、Gazebo Classic、TurtleBot3 Gazebo 和 cv_bridge。使用 apt 环境的系统 Python。先关闭已有 Gazebo 服务，确保机器人从新世界的默认位置开始。

```bash
cd ~/hw_soft_robot
bash scripts/launch_home_sim.sh
```

该脚本自动生成 `simulation/home/`，默认无 Gazebo 客户端界面；需要 3D 窗口时使用 `HEADLESS=False bash scripts/launch_home_sim.sh`。从 SSH 启动时需匹配当前图形会话的 DISPLAY 和 XAUTHORITY。本次虚拟机使用：

```bash
DISPLAY=:0 XAUTHORITY=/run/user/1000/gdm/Xauthority LIBGL_ALWAYS_SOFTWARE=1 bash scripts/launch_home_sim.sh
```

另一个终端启动任务：

```bash
source /opt/ros/humble/setup.bash
cd ~/hw_soft_robot
python3 scripts/run_home_sim.py
```

该入口仅用于刚启动、机器人未移动的本项目世界；它会设置 AMCL 初始位姿 `(-3, -2, 0)`，然后复用 `PatrolMission` 运行三个点。重复实验应重启世界。

## 证据

每次任务在 `runs/<任务ID>/` 输出 `dashboard.html`、Gazebo 俯视图、实测 TF 轨迹图、三处图像、导航 JSON、事件日志和原有巡检报告。

轨迹是每 0.25 秒采样的 `map→base_link` TF 位置，包含定位估计误差，不是 Gazebo 物理真值。Nav2 成功表示在当前目标容差内到达，不表示精确到达设定坐标。

2026-10-30 已完成三点连续巡检验证，运行 ID `20261030-152123-b63c70d7`。Windows 证据位于 `runs/ubuntu_gazebo_verified/home_simulation_v1/`，打开 `dashboard.html` 可查看全部图像与实测轨迹。俯视图由 18 m 高的 Gazebo 相机直接渲染。

启动脚本和任务入口使用 `simulation/fastdds_udp.xml` 配置本机 UDP 通信，规避反复终止 ROS 进程后的共享内存通信问题。自定义 ROS 辅助命令需要相同配置时，可执行 `export FASTRTPS_DEFAULT_PROFILES_FILE="$PWD/simulation/fastdds_udp.xml"`。

仿真服务已启动时，只打开 3D 画面可在 Ubuntu 终端执行 `source /opt/ros/humble/setup.bash` 后运行 `LIBGL_ALWAYS_SOFTWARE=1 gzclient`，不要再次启动世界。`gzclient` 退出只关闭视图；任务和服务是否运行应单独检查。

## 当前限制与后续

V1 只验证静态场景下三点导航和采图；不启用异常检测。TurtleBot3 原相机高度较低，部分门窗、灶台视角不足，下一阶段需要匹配相机模型和 TF 的安装高度，再标定主/复核观察位。后续已增加客厅窗洞与可旋转窗扇，并完成开关判断和异常反馈，见 [窗户场景 V2](window_simulation.md)。动态障碍注入、主动复核及失败场景组仍未完成验证。

## 离线检查

```bash
python -m unittest discover -s tests -v
python scripts/run_all_checks.py
```

`test_home_sim.py` 检查 SDF 碰撞模型、地图占据单元一致性，以及扩张 0.20 m 后从出生点到三个观察位的连通性。这些离线测试不能替代 Gazebo 运行记录。
