# S100资料与源码查阅索引

核对日期：2026-11-18。原件保留F盘，未安装、编译、烧录、修改厂商配置或连接实机。

## 结论与适用范围

当前F盘有S100相关资料，不是只有R680。S100内容分散在通用接线图、多主控ROS源码和车型参数中；顶层仍只有“ROS通用资料”和“R680资料”，未见独立S100 Plus整套目录。不能把R680专用固件当作S100固件。

用户新提供的赛事产品图写明白色S100差速服务机器人Plus版（深度相机、M10P、M260C、触屏），未标注主控。用户转述RK3588需进一步核对具体板卡、芯片后缀、内存与原厂系统。此前Atlas/R680属于历史工作假设，不能当作当前已确认实机配置。

## 主要入口

| 内容 | 原件/源码 | 阅读结论 |
|---|---|---|
| S300/S100共用接线图 | [打开](<F:/WHEELTEC/1.WHEELTEC ROS机器人通用资料/1.ROS机器人整体介绍/2.ROS机器人电气连接介绍/S300-S100 ROS机器人电气连接图.jpg>) | 已目视阅读；图中示例为Orin Nano 4G，不是RK3588配置证明 |
| 车型与传感器入口 | [打开](<F:/WHEELTEC/1.WHEELTEC ROS机器人通用资料/7.ROS源码/ROS2源码/Humble源码/Atlas_wheeltec_ros2_src_20260901/src/turn_on_wheeltec_robot/config/wheeltec_param.yaml>) | 支持S100_diff；当前默认仍为mini_mec，相机默认astra_pro，不能原样当赛事配置 |
| 车型TF参数 | [打开](<F:/WHEELTEC/1.WHEELTEC ROS机器人通用资料/7.ROS源码/ROS2源码/Humble源码/Atlas_wheeltec_ros2_src_20260901/src/turn_on_wheeltec_robot/config/robot_model.yaml>) | S100_diff段保存底座/IMU/雷达/相机变换，需按实物核对 |
| S100 URDF | [打开](<F:/WHEELTEC/1.WHEELTEC ROS机器人通用资料/7.ROS源码/ROS2源码/Humble源码/Atlas_wheeltec_ros2_src_20260901/src/wheeltec_robot_urdf/urdf/S100_diff_robot.urdf>) | camera、laser、左右驱动轮、recharge关节及模型引用 |
| S100网格模型 | [打开](<F:/WHEELTEC/1.WHEELTEC ROS机器人通用资料/7.ROS源码/ROS2源码/Humble源码/Atlas_wheeltec_ros2_src_20260901/src/wheeltec_robot_urdf/meshes/S100_diff_robot_meshes>) | 底座、左右轮、雷达、相机、回充部件STL |
| S100导航参数 | [打开](<F:/WHEELTEC/1.WHEELTEC ROS机器人通用资料/7.ROS源码/ROS2源码/Humble源码/Atlas_wheeltec_ros2_src_20260901/src/wheeltec_robot_nav2/param/wheeltec_params/param_S100_diff.yaml>) | 差速定位与MPPI DiffDrive导航参数；已核对主要项 |
| 模型加载入口 | [打开](<F:/WHEELTEC/1.WHEELTEC ROS机器人通用资料/7.ROS源码/ROS2源码/Humble源码/Atlas_wheeltec_ros2_src_20260901/src/turn_on_wheeltec_robot/launch/robot_mode_description.launch.py>) | 按car_mode加载对应URDF及车型配置 |
| 底盘串口启动 | [打开](<F:/WHEELTEC/1.WHEELTEC ROS机器人通用资料/7.ROS源码/ROS2源码/Humble源码/Atlas_wheeltec_ros2_src_20260901/src/turn_on_wheeltec_robot/launch/base_serial.launch.py>) | 通用底盘启动，串口波特率示例115200 |
| 回充车型配置 | [打开](<F:/WHEELTEC/1.WHEELTEC ROS机器人通用资料/7.ROS源码/ROS2源码/Humble源码/Atlas_wheeltec_ros2_src_20260901/src/auto_recharge_ros2/robot_info.yaml>) | 当前car_mode为S100_diff；存在例程不代表赛事实机已配回充装置 |
| 鲁班猫4资料 | [打开](<F:/WHEELTEC/1.WHEELTEC ROS机器人通用资料/9.ROS主控软硬件与镜像资料/鲁班猫4>) | 含在线开发文档入口、烧录备份PDF、RKDevTool/驱动、屏幕相关替换文件；不是S100专用系统包 |

## 接线图实际提供的信息

已查看完整S300/S100共用接线图。图中包括24V电池、充电口与备用供电口、硬件/软件急停、电源开关、控制器与电机/驱动、A–F超声波、RGB灯带、遥控接收机、车载回充设备、24V转12V稳压、USB HUB、M10P雷达、14寸触屏及Gemini pro相机。还包含机械臂内容，不能把整张图全部视为S100 Plus标配。

图上主控标注是**Orin nano 4g**，相机为**Gemini pro**，未见本图标注RK3588或M260C。它证明的是某一共用接线示例，赛事实际RK3588/相机/语音/超声波/回充配置仍待确认，供电与接线不能直接照搬。

## 当前源码的S100参数与差异

- 车型字符串：`S100_diff`。当前`wheeltec_param.yaml`支持它，但实际默认值仍为`mini_mec`；默认雷达`ls_M10P_uart`、IMU`stm32`、相机`astra_pro`均需实物核对。
- 模型按`{car_mode}_robot.urdf`加载；导航配置为`param_S100_diff.yaml`，不要混用S300、S200或R680参数。
- AMCL：`nav2_amcl::DifferentialMotionModel`；`map`、`odom_combined`、`base_footprint`为该配置中的关键帧；`use_sim_time: False`。
- 导航：RotationShim控制器及MPPI的`DiffDrive`运动模型，配置`vx_max=0.5 m/s`、`wz_max=0.5 rad/s`。这些是源码示例值，不是实机已验证上限；`vy_max`字段存在也不代表差速车能横移。
- local/global costmap的footprint均为`[[-0.28,-0.16],[-0.28,0.16],[0.12,0.16],[0.12,-0.16]]`，对应0.40×0.32 m矩形。用户宣传图为长437 mm、宽347 mm，两者有差异；需核对参考坐标原点、车身/防撞条及外伸部件后确定实际碰撞轮廓。
- 默认AMCL开启`set_initial_pose`且位置为原点，真实场地不能直接沿用。地图、初始位姿和巡检位姿需现场建立。
- `robot_model.yaml`中S100雷达/相机外参和URDF固定关节分别存在，需核对实际启动后的TF树与安装位置，不能仅凭文件中存在值就认为标定完成。
- 回充包当前选择S100车型，只证明例程配置存在，不代表回充硬件、站点和对接流程已经确认。

## 多主控源码包核对

只读取ZIP成员清单，不整体解压。下表数量是路径含S100的成员数，包含目录和备份，不是功能包数量。

| Humble源码包 | S100成员数 |
|---|---:|
| `Atlas_wheeltec_ros2_src_20260901.zip` | 11 |
| `Orin_wheeltec_ros2_src_20260903.zip` | 11 |
| `x3_src_250401.zip` | 8 |
| `X5_wheeltec_ros2_src_20260903.zip` | 11 |
| `X5_wheeltec_tros_src_20260612.zip` | 4 |
| `树5_wheeltec_ros2_src_20260903.zip` | 11 |

Atlas、Orin、X5主ROS2源码包中的`param_S100_diff.yaml`已按文件内容比较，三者完全一致。说明这份车型导航配置跨主控共用；**不说明系统镜像、驱动、二进制或模型加速工具能互换**。RDK X5及Atlas源码可作接口/车型阅读依据，RK3588最终应取得厂家对应工作空间与镜像。

## 后续查阅顺序

1. 接线图与赛事实物配置表对照：主控、相机、雷达、语音、供电、急停及可选设备。
2. 在厂家对应工作空间核对`wheeltec_param.yaml`、S100模型与导航参数；保留原厂配置副本。
3. 通用ROS2上手、底盘数据、雷达、相机教程；随后SLAM Toolbox、2D导航、多点导航。
4. RK3588仅在确认完整板卡后，查鲁班猫4等对应板卡文档；不要刷Atlas或X5镜像。

缺口：未确认赛事S100 Plus专用用户手册/精确BOM、RK3588对应厂商镜像与源码、M260C接入方式、实际相机型号和S100下位机固件版本。本轮没有把R680固件、S300接线或通用默认配置认定为赛事实机适配完成。
