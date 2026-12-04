# 窗户打开与异常反馈：Gazebo V2

2026-10-30 已在 Ubuntu / ROS 2 Humble / Gazebo 中运行关闭、打开两个受控案例，均复用 `PatrolMission`：导航至观察位、读取机器人相机、执行检测器、保存事件和更新 HTML 报告。受控测试结果为关闭 → NORMAL、打开 → ABNORMAL。这两次运行不是真实家庭识别准确率评估。

## 几何模型

客厅西墙包含实际窗洞、窗框和窗扇；关闭时窗扇覆盖开口，打开时绕左侧竖直铰链位置旋转约 80°。这是静态刚体姿态切换，尚未模拟铰链动力学、风力或电动开窗执行器。窗外深色表面用于模拟夜间开口。观察对象为低窗台窗，适配当前 TurtleBot3 低位相机；其他高度的窗户需要调整安装高度和观察位。

## 检测边界

`perception/gazebo_window.py` 只读取当前相机图像，不读取仿真模型位姿、开关变量或案例标签。规则先用已知木色窗框定位区域，再计算可见蓝色玻璃比例：覆盖充分视为关闭、明显开口视为打开、边界或缺少窗框时输出 UNCERTAIN。该规则只针对本项目 Gazebo 材质，不能直接迁移为真实家庭窗户检测器。输出 confidence 为规则置信指标，不是经过校准的正确率。

## 复现

先停止已有任务与 Gazebo 服务，再从新世界开始：

```bash
cd ~/hw_soft_robot
HEADLESS=False bash scripts/launch_home_sim.sh
```

另一个终端运行：

```bash
source /opt/ros/humble/setup.bash
cd ~/hw_soft_robot
python3 scripts/run_window_inspection.py
```

脚本仅用于本项目刚启动的世界，会设置已知 AMCL 初始位姿，然后依次关闭和打开窗扇。每个案例均先移至待命位，再导航观察。案例标签仅用于实验布置和结果对照，不传给检测器。判断完成后窗扇保持打开，便于在 Gazebo 中检查。

单独生成打开窗户的世界可使用 `WINDOW_STATE=open bash scripts/launch_home_sim.sh`。普通三点采集入口仍为 `scripts/run_home_sim.py`，该入口不执行检测。

## 运行证据

Ubuntu 原始输出：`runs/window_suite_20261030_155937/`。Windows 副本：`runs/ubuntu_gazebo_verified/window_inspection_v2/`。其中 `dashboard.html` 并排展示两次相机图像与判断，`closed/report.html` 和 `open/report.html` 为各次巡检报告，`validation.json` 保存像素比例、判定及导航 TF 样本。

本次玻璃可见比例分别约 0.776（关闭）、0.121（打开）。两个观测均得到确定判断，未触发主动复核；打开状态触发事件日志、HTML 异常反馈和控制台告警。语音通知、第三方消息推送、半开状态分级与主动复核场景仍待实现或验证。
