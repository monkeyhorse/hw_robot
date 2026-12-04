# Ubuntu与ROS 2交接清单

Windows核心代码保留不变，Ubuntu只增加适配层和启动配置。

## 第一步：环境验收

- Ubuntu 22.04、ROS 2 Humble、colcon、Gazebo、Nav2、RViz可用；
- Python依赖通过`requirements.txt`安装；
- 先运行`python3 -m unittest discover -s tests -v`，确认跨平台核心一致；
- 不在任务代码中直接导入`rclpy`或ROS消息类型。

## 第二步：实现Ros2Nav2Backend

- `navigate_to()`：`nav2_msgs/action/NavigateToPose`；
- `navigate_to_review()`：第二观察位目标；
- `get_pose()`：TF或里程计转换为内部`Pose2D`；
- `capture_image()`：`sensor_msgs/Image` + `cv_bridge`，保存真实图像；
- `stop()`：取消Action并发送安全停止；
- 话题、坐标系、QoS和超时全部配置化。

当前仓库已新增 `robotclaw/ros2_nav2_backend.py` 和 `scripts/run_ros2_patrol.py`，单点 Gazebo 采集验证见第三步。运行自定义场景时，先启动有 Nav2、TF 和相机话题的仿真，确认场景中的目标位姿是 `map` 坐标系下的米和弧度，然后执行：

```bash
source /opt/ros/humble/setup.bash
python3 scripts/run_ros2_patrol.py --scene configs/gazebo_scene.json --point living_window --ros-config configs/ros2_nav2.example.json
```

`configs/gazebo_scene.json` 是需要根据实际 Gazebo 地图和相机视角创建的场景文件，不随仓库提供。现有示例场景的网格坐标只用于 Windows 原型；Gazebo 运行前必须校准巡检位姿和真实图像参考。ROS 适配器通过 `NavigateToPose`、`map → base_link` TF 和相机话题获取数据；图像写入运行目录，报告继续由 `PatrolMission` 生成。`rclpy`、Nav2 消息、`tf2_ros` 和 `cv_bridge` 需由 Ubuntu ROS 环境提供。

## 第三步：仿真验收

2026-10-30 已在 VMware Ubuntu 22.04.5 / Python 3.10 / ROS 2 Humble 完成单点采集验证。使用 Nav2 默认 TurtleBot3 世界，初始化位置约 `(-2, -0.5)`，目标 `(-1.5, -0.5)`；Nav2 返回状态 4（成功），最终 TF 位置约 `(-1.742, -0.499)`，符合当前 Nav2 默认目标容差，实际移动约 0.26 米。图像来自 `/intel_realsense_r200_depth/image_raw`，由原有 `PatrolMission` 生成采集报告。未在此次运行中评估检测准确率或障碍恢复。

本机证据：`runs/ubuntu_gazebo_verified/report.html`、`gazebo_validation.json` 和 `evidence/`。Ubuntu 原始输出：`~/hw_soft_robot/runs/20261030-142607-f483ebae/`。

复现时先在 Ubuntu 图形会话终端启动仿真：

```bash
source /opt/ros/humble/setup.bash
export GAZEBO_MODEL_PATH=/opt/ros/humble/share/turtlebot3_gazebo/models:/usr/share/gazebo-11/models
export GAZEBO_MODEL_DATABASE_URI=
ros2 launch nav2_bringup tb3_simulation_launch.py headless:=True use_rviz:=False
```

另开终端，机器人保持默认初始位置且未移动时运行：

```bash
source /opt/ros/humble/setup.bash
cd ~/hw_soft_robot
python3 scripts/run_gazebo_smoke.py
```

该脚本为默认世界专用验收入口，会设置 AMCL 初始位姿，不能用于已经移动的机器人或其他地图。SSH 启动相机仿真时需要有效的图形会话；此次使用 `DISPLAY=:0`、`XAUTHORITY=/run/user/1000/gdm/Xauthority`、`LIBGL_ALWAYS_SOFTWARE=1`。不要并行启动多个 Gazebo 服务；重启前确认旧的 `gzserver` 已退出。ROS 运行使用系统 Python（含 apt 安装的 OpenCV 和 cv_bridge），离线验收可使用 `.venv`。

- 在Gazebo中完成一次真实点到点导航；
- 图像必须来自Gazebo相机，不再读取合成文件；
- 注入障碍后验证Nav2恢复，而不是调用Windows A*冒充；
- 使用同一`PatrolMission`生成HTML报告；
- 对比Windows与ROS运行日志，确认状态机行为一致。

## 第四步：官方硬件适配

获得开发手册后确认CPU架构、OS、ROS版本、SDK、传感器话题、坐标系和部署方式。
官方环境不同时，只替换适配层与配置，不重写感知、任务和报告模块。
