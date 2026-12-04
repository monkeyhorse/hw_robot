# HOMEGUARD 项目启动命令

核对日期为 2026-11-27。板端为 S100 差速 Plus、鲁班猫 4、ROS 2 Humble 和 Astra S。Windows 工程位于 `E:\hw\soft\robot`。

## 常用入口

| 要做什么 | 在哪里运行 | 入口 |
| --- | --- | --- |
| 实物演示、检测和拍照 | 板端 HDMI 桌面 | [本地视觉控制台](#本地视觉控制台) |
| 在电脑浏览器使用巡检、地图、视觉和人脸管理 | Windows SSH 转发，PC 浏览器操作 | [网页联合控制台](#网页联合控制台) |
| 在电脑浏览器看独立视觉预览 | 板端 SSH 启动，PC 浏览器查看 | [网页视觉控制台](#网页视觉控制台) |
| 只采集原图或单测门模型 | 板端 SSH 启动，PC 浏览器查看 | [独立拍照和门检测](#独立拍照和门检测) |
| 测门、门窗、姿态模型的 NPU 耗时 | 板端 SSH | [RKNN 单图测试](#rknn-单图测试) |
| 驻车定位、单点导航、多点巡检 | 板端 SSH 或本机终端 | [实车定位与导航](#实车定位与导航) |
| 导航到点、采图、生成报告 | 板端 SSH | [导航采图与报告](#导航采图与报告) |
| 导照片、扩增样本、运行巡检演示 | Windows PowerShell | [Windows 工程](#windows-工程) |

在 PC 上连接板端。当前板端 5 GHz Wi-Fi 地址为 `192.168.0.8`，换网后使用现场查到的地址。

~~~powershell
ssh wheeltec@192.168.0.8
~~~

## 板端视觉

### 本地视觉控制台

机器人接 HDMI 后，在鲁班猫 4 的 Ubuntu 桌面双击「HOMEGUARD 本地视觉控制台」，或在板端终端运行。通过 SSH 启动时，画面仍输出到已登录的 `wheeltec` 板端桌面。

~~~bash
bash ~/homeguard/native_console_20261126/run_native_console.sh
~~~

可按需直接进入窗户或灯具检测。

~~~bash
bash ~/homeguard/native_console_20261126/run_native_console.sh --mode window
bash ~/homeguard/native_console_20261126/run_native_console.sh --mode light
~~~

默认全屏预览 `640×480`。采集门窗原图时，可直接选高清全幅并显示帧率日志。

~~~bash
bash ~/homeguard/native_console_20261126/run_native_console.sh --resolution 1280x960 --mode photo --stats
~~~

三个分辨率档位为 `640x480`、`1280x720` 和 `1280x960`。`640×480` 纯预览实测约 29.6 FPS，适合实时检测。`1280×960` 保留 Astra S 高清输出的完整有效画面，实测约 6–7 FPS。`1280×720` 从高清有效画面中取中间区域。[本地控制台与板端记录](../../deliverables/s100_rknn_20261123/native_console/README.md)

### 网页联合控制台

2026-12-01 版已接入板端联合控制台。电脑连接 SSH 后，打开 [网页联合控制台](http://127.0.0.1:8086/)，可操作视觉、地图与回放、巡检任务、原生 RViz、现场建图和人脸管理。网页与触屏共用同一个操作会话。

```powershell
ssh -N -L 127.0.0.1:8086:127.0.0.1:8086 wheeltec@192.168.0.9
```

保持 SSH 转发窗口打开。中文输入先在画面里选中目标输入框，再用网页下方的输入框发送。部署和回退见 [网页联合控制台说明](../../deliverables/s100_joint_web_20261201/README.md)；旧 8085 视觉预览页也包含新版入口。

### 网页视觉控制台

使用本地控制台时，点击分辨率下方的「网页控制台」开关。网页与本地共用一台 Astra。两个界面的「相机分辨率」均可选择 640×480、1280×720 裁切、1280×960 全幅，选择后两端同步。关掉开关或退出本地控制台时，它启动的网页服务随之关闭。

单独使用网页端时，先退出本地控制台或独立拍照服务，再任选一条在板端运行。网页端负责启动 Astra RGB 驱动并可切换分辨率。它释放相机后，本地控制台会自动接管并解锁分辨率菜单。

~~~bash
bash ~/homeguard/vision_console_20261126_actions/run_vision_console.sh
# 直接进入门检测
bash ~/homeguard/vision_console_20261126_actions/run_vision_console.sh --mode door
~~~

电脑端打开 [网页视觉控制台](http://192.168.0.8:8085/)。网页按所选档位的尺寸推送最新画面。标准档与高清档之间切换需要重启相机，网页会显示等待状态。需要限制网页帧率时，可在启动命令末尾加 `--video-fps 20`。这套控制台和本地控制台使用相同的模式名。

| `--mode` 值 | 功能 |
| --- | --- |
| `preview` | 实时 RGB 预览 |
| `face` | 人脸框，以及与板端 `~/face-test-gallery.json` 比对后的登记匹配结果 |
| `pose` | 人体骨架，以及连续画面中的疑似跌倒判断 |
| `door` | 门专用检测。进入后用「门检测模型」切换场地版 `yolov8n3`、混训版 · 99 张网图、混训版 · 300 张网图。三版的类别 ID 0 为开门 `door_open`，ID 1 为关门 `door_closed` |
| `window` | 窗户专用检测。「窗户检测模型」可选场地版 YOLOv8n（默认）和 26 张精选原图混训 YOLOv8m。两版均使用类别 ID 0 开窗 `window_open`、ID 1 关窗 `window_closed`。启动时可加 `--window-model window_v8m`。 |
| `window_door` | 门和窗的开关状态检测 |
| `light` | 灯具检测。类别 ID 0 为亮灯 `light_on`，ID 1 为熄灯 `light_off`。[训练权重与板端实测](../../deliverables/s100_light_roboflow_20261128/README.md) |
| `photo` | 保存无检测框的原图，在界面设置目录和前缀，文件编号自动递增 |

两个控制台每次启用一个模式，切换时释放上一模式的模型。拍照根目录默认是 `/home/wheeltec/captures`。本地控制台用「退出」关闭，前台网页服务用 `Ctrl+C` 停止。

从其他模式进入门检测时默认加载场地版。两个控制台均可加 `--mode door --door-model door_mixed` 直接打开 99 张网图版，或加 `--mode door --door-model door_mixed_web300` 直接打开 300 张网图版。[99 张版部署记录](../../deliverables/s100_door_mixed_20261127/README.md) · [300 张版部署记录](../../deliverables/s100_door_mixed_web300_20261128/README.md)

### 检测置信度

进入检测模式后，可在侧栏直接输入 1%–99% 的整数，或点击数值左侧的「−」和右侧的「+」。每次点击调整 1 个百分点，修改用于后续推理帧。每个控制台进程分别保留各模式的设定，三个门模型分别记值。重新启动控制台会使用默认值。

| 模式 | 控件及默认值 |
| --- | --- |
| 人脸识别 | 人脸检测 90% |
| 人体姿态／跌倒 | 人体检测 35%、骨架显示 40%、姿态判定 50% |
| 门检测、窗户检测、门窗检测 | 检测 35% |
| 灯具检测 | 检测 35% |

YOLO 使用画面内的可见框计算 NMS。门开与门关、窗开与窗关、亮灯与熄灯各自共用一个分组，同组 IoU 超过 0.45 时保留置信度较高的框。门和窗各自去重。人体姿态使用 0.45，保留中选人体框对应的关键点。YuNet 人脸框使用 0.30，SFace 从已对齐的人脸提取特征向量。[板端模型回放记录](../../runs/s100_console_nms_20261128/model_audit.json)

### 独立拍照和门检测

**独立拍照**在板端运行下方命令，自带 RGB 预览和启动相机。电脑打开 [拍照页](http://192.168.0.8:8082/)，在页面设置保存目录及命名前缀。

~~~bash
bash ~/wheeltec_ros2/src/face/run_camera_capture.sh
~~~

**独立门检测**用于单独排查门模型。已有相机在 ROS 域 42 发布 `/camera/color/image_raw` 时，直接运行第二个代码块。需要补起相机时，先在第一个板端终端运行以下命令。

~~~bash
source /opt/ros/humble/setup.bash
source ~/wheeltec_ros2/install/setup.bash
export ROS_DOMAIN_ID=42 ROS_LOCALHOST_ONLY=1
ros2 launch ~/homeguard/current/camera/astra_rgb_only.launch.py
~~~

在第二个板端终端启动门检测，电脑打开 [独立门检测页](http://192.168.0.8:8084/)。

~~~bash
bash ~/homeguard/door_live_20261126/run_door_preview.sh
~~~

独立拍照、独立门检测和控制台按用途选用。测性能时只保留当前所需的界面和推理进程。独立启动的相机在它自己的终端按 `Ctrl+C` 停止。

### RKNN 单图测试

在板端执行。每条命令分别加载对应的 RKNN 模型，对部署包自带的一张样图重复推理 20 次。

~~~bash
cd ~/homeguard/current
bash run_rknn.sh door rknn/samples/door.jpg --repeat 20
bash run_rknn.sh door_mixed rknn/samples/door.jpg --repeat 20
bash run_rknn.sh door_mixed_web300 rknn/samples/door.jpg --repeat 20
bash run_rknn.sh window_door rknn/samples/window_door.jpg --repeat 20
bash run_rknn.sh person_pose rknn/samples/person_pose.jpg --repeat 20
~~~

需要对比 NPU 三核配置时可加 `--core all`。人脸登记匹配和疑似跌倒使用控制台对应模式验证，分别依赖登记库及连续帧。[模型与转换说明](../../deliverables/s100_rknn_20261123/README.md)

## 实车定位与导航

以下使用板端已保存的 `map1124_toolbox` 地图。运行前核对场地、停车位和初始朝向。定位 launch 会启动底盘和雷达，运行时保留现场人员与物理急停。单点目标和多点任务可使车辆移动。

**终端 1，启动停车位定位。** `show_rviz:=false` 适用于 SSH。需要在板端桌面查看定位时可设为 `true`。默认初始位姿对应当前地图的停车位，如果停车点或朝向变了，按实测调整 `initial_x`、`initial_y`、`initial_yaw`。单位为米和弧度。

~~~bash
source /opt/ros/humble/setup.bash
source ~/wheeltec_ros2/install/setup.bash
ros2 launch ~/hec_extension_20261123/src/map1124_toolbox/s100_parking_localization.launch.py show_rviz:=false
~~~

**终端 2，定位稳定后启动单点 Nav2。** 保持终端 1 运行。板端桌面可以将 `show_rviz` 设为 `true`，在 RViz 发送现场确认的单点目标。

~~~bash
bash ~/hec_extension_20261123/Intermediate_file/s100_nav2_single_goal_20261125/start_navigation.sh show_rviz:=false
~~~

**终端 3，需要多点时启动 Waypoint Follower。** 先确认单点导航正常，再启用 `FollowWaypoints`。当前版本的返位参数对应这张地图的默认停车位。

~~~bash
source /opt/ros/humble/setup.bash
source ~/wheeltec_ros2/install/setup.bash
export ROS_DOMAIN_ID=42 ROS_LOCALHOST_ONLY=1
ros2 launch ~/hec_extension_20261123/Intermediate_file/s100_nav2_single_goal_20261125/waypoints.launch.py
~~~

定位、单点导航和 Waypoint Follower 分别启动。按现场任务下发实际位姿，当前启动命令本身没有预设的巡检目标序列。运动中先取消目标并确认停车，再关闭启动终端。

**启动建图。** 在底盘、里程计和雷达采集链已运行的同一 ROS 域内启动。项目建图入口使用 `/map1124_toolbox/scan`、`odom_combined` 和 `base_footprint`。切换到建图时关闭同域 AMCL 定位和导航堆栈，保留建图所需的传感器和里程计。

~~~bash
source /opt/ros/humble/setup.bash
source ~/wheeltec_ros2/install/setup.bash
export ROS_DOMAIN_ID=42 ROS_LOCALHOST_ONLY=1
ros2 launch ~/hec_extension_20261123/Intermediate_file/map1124_toolbox/map1124_toolbox.launch.py
~~~

**另存地图。** 在正在建图的会话中，等底盘停稳且 SLAM Toolbox 仍在发布 `/map` 时执行。下面示例用一个新名称保存栅格图和位姿图，现用地图保留在 `output/map1124_toolbox/`。

~~~bash
bash ~/hec_extension_20261123/Intermediate_file/map1124_toolbox/save_map1124_toolbox.sh "$HOME/hec_extension_20261123" map1124_new
~~~

## 导航采图与报告

板端现有 `s100_collection.template.json`。首次配置时复制模板，按现场填入地图、目标位姿、ROS 话题、Action、TF 和人工确认项。先核对实际底盘速度话题，任务取消时适配器会通过该接口请求停车。[S100 采集配置说明](collection_quickstart.md)

~~~bash
cd ~/homeguard/current/patrol
cp -n configs/s100_collection.template.json configs/s100_collection.local.json
~~~

补齐现场配置后，在与导航及相机相同的 ROS 环境中盘点和校验。若使用本文的板端启动入口，对应 ROS 域为 42。

~~~bash
cd ~/homeguard/current/patrol
source /opt/ros/humble/setup.bash
source ~/wheeltec_ros2/install/setup.bash
export ROS_DOMAIN_ID=42 ROS_LOCALHOST_ONLY=1
python3 scripts/inspect_robot_environment.py --ros --output runs/s100-ros-inventory.json
python3 scripts/run_collection.py --config configs/s100_collection.local.json
~~~

定位、单点导航和 RGB 话题通过现场检查，且配置通过校验后，在同一终端启动任务。这条命令会向实车发送导航目标。

~~~bash
python3 scripts/run_collection.py --config configs/s100_collection.local.json --execute
~~~

采集结果在 `~/homeguard/current/patrol/runs/collection/<任务ID>/`，包括原图、事件、HTML 报告和 `summary.json`。报告标记 `COLLECTED / NOT_EVALUATED`。需要取消时在任务终端按 `Ctrl+C`，或在对应任务目录创建 `cancel.request`，并确认实车已停车。Windows 仿真可单独演示视觉触发主动复核。

## Windows 工程

先在 PowerShell 进入工程目录。

~~~powershell
Set-Location -LiteralPath 'E:\hw\soft\robot'
~~~

### 从板端取照片及扩增门样本

下载到一个尚未使用的目录。下方下载命令从 `/home/wheeltec/captures` 取回照片，已有分类照片继续保留在 `data/captures/`。

~~~powershell
Push-Location -LiteralPath '.\data'
scp -r 'wheeltec@192.168.0.8:/home/wheeltec/captures' '.\captures_import_20261126'
Pop-Location
~~~

使用已归类的 `data/captures/door` 生成一批门图像，覆盖亮度、反光、遮挡等变化。批次输出路径须使用新目录。`--merge-into` 会把新结果同时归入门图合并目录。生成图像仍需标注后才能作为检测训练样本。

~~~powershell
python scripts/augment_door_captures.py data/captures/door data/augmented/door_20261126_v2 --merge-into data/augmented/captures_20261126_update/door
~~~

已生成的增强批次可单独归入 `data/augmented/captures_20261126_update` 下的对应类别。下方以门图为例，窗和灯批次使用同一入口，目标目录换成 `window` 或 `light`。合并时校验图像、保留每条来源记录，重复运行会跳过相同结果。

~~~powershell
python scripts/merge_capture_augmentations.py data/augmented/captures_20261126_update/door data/augmented/door_20261126_v2
~~~

集中使用合并目录里的增强图。历史批次单独留档，同一张增强图以合并目录中的记录为准。

### 电脑视觉验证

~~~powershell
.\scripts\run_pc_vision_console.bat
~~~

打开 [Windows 视觉验证页](http://127.0.0.1:8001/)，可导入图像或视频查看标注和报告。批处理使用工程内的 `.venv-yolo`。[电脑视觉验证说明](../pc_vision_validation.md)

### 巡检演示和检查

~~~powershell
# Windows 仿真，展示不确定结果触发主动复核和报告
python scripts/run_demo.py --scenario anomaly_review --open

# 单元测试及 Windows 端完整验收
python -m unittest discover -s tests -v
python scripts/run_all_checks.py --output runs/startup_smoke
~~~

其他演示场景可用 `python scripts/run_demo.py --list-scenarios` 查看。Ubuntu/Gazebo 上位机的独立入口是 `bash scripts/run_operator.sh`，在已配置的 Ubuntu 工程目录运行。[Ubuntu/Gazebo 上位机](../operator_console.md)
