# Gazebo 场景流程统一验收

本轮依据用户提供的题目背景检查六类场景，不评价简化资产上的真实视觉效果。真实模型在电脑用真实图片／摄像头独立验证；完整顺序见 `preliminary_validation_plan.md`。

## 范围

|背景需求|仿真已有内容|统一验收检查|
|---|---|---|
|门窗未关|窗扇、门扇、开闭状态、窗前遮挡|开闭对照，主视角遮挡后移动复核，允许开启的策略对照|
|电器未关|灯具和厨房电器工作状态代理|关闭正常、开启异常、允许开灯正常|
|燃气／烟雾风险|虚拟正常／报警／失联、烟雾／蒸汽资产|有效正常，报警／失联／蒸汽的不同结果，风险停止及未检查清单|
|地面障碍|碰撞几何、临时障碍、Nav2|无障碍／有障碍巡检；另列历史移动障碍与全堵证据|
|陌生人员进入|无人员／模拟授权／身份未知的人偶状态|无人与授权正常，未知授权告警；不声称完成真实人脸识别或连续进门跟踪|
|老人儿童异常|老人站立／床上休息／地面躺卧，儿童安全／危险区|休息不误报，地面持续状态告警，区域风险告警；不声称动力学跌倒识别|

这些是资产、虚拟观测及处置闭环。燃气不是 ppm 测量／扩散仿真，烟雾不是流体仿真，简化人偶不是视觉训练数据；每项边界在原始报告保留。

## 本轮验收方式

`simulation/acceptance_cases.py` 定义四组完整巡检与四组风险停止。`scripts/audit_gazebo_scenarios.py` 通过实际 HTTP 控制 Gazebo 服务，保存每次独立任务 ID、冻结设置、实际模型反馈、相机图与每点结果。报告不能从预设标签直接推算成功。

每点核对结果与来源，人员状态核对实际模型姿态回读；老人还核对三次独立观察与持续时间。组合异常要求窗户确实完成首次 UNCERTAIN→备用观察位复核。停止测试核对 stop_confirmed 与完整未检查集合。

完整状态覆盖要求：门 2、电器 2、燃气 3、烟雾 4、障碍 2、人员 3、老人 3、儿童 2，共 21 个离散状态，另含窗户／灯具／遮挡与策略变化。这里只是现有仿真预设的穷举，不是家庭所有实际情况。

## 首次失败及修复

首次任务 `20261031-161208-6db6dd7d` 在卧室观察期间 Gazebo server 触发 `gazebo::transport::Connection` shared_ptr 断言并退出，相机不再更新，任务 FAILED。该次不是视觉漏检，也不计为通过。原始失败索引在 `runs/gazebo-scenario-audit/transport_failure.json`，Ubuntu 原任务目录保留。

修复包括：界面就绪缓存遇到 gzserver 死亡日志立即失效；增加 Gazebo `libgazebo_ros_state.so`；场景设置／虚拟观察改用 ROS GetEntityState／SetEntityState，代替反复启动 `gz model` CLI。Gazebo 调用均留在 `robotclaw` 适配边界；核心任务和报告未重写。该变更避免旧客户端依赖，具体断言的上游根因尚未证明，不保证消除所有 Gazebo 崩溃。

修复后独立复跑目录：`runs/gazebo-scenario-audit-r11-ros-state/`，最终通过与否以其中 `summary.json` 为准。离线复核：

```text
python scripts/audit_gazebo_scenarios.py --output runs/gazebo-scenario-audit-r11-ros-state --verify-saved
```

只有 8 例完整通过、21 个状态覆盖、原始证据及图片 SHA256 复核通过，才进入真实图片效果验证。任一失败都先修复再复跑，不因旧版软件 6/6 验收通过就跳过本阶段。

## 修复后实测结果

8/8 案例通过，21 个扩展离散状态覆盖，原始图片 SHA256 与逐点证据复核通过；原预设已恢复。

|案例|实际任务|结果|
|---|---|---|
|normal|`20261031-161848-abf6cf0e`|{'NORMAL': 10}|
|combined_anomalies_review|`20261031-162024-7344693a`|{'ABNORMAL': 10}|
|offline_steam_no_visitor|`20261031-162242-080fdc44`|{'NORMAL': 8, 'UNCERTAIN': 2}|
|allowed_on_smoke_offline|`20261031-162440-259ee7ae`|{'NORMAL': 9, 'UNCERTAIN': 1}|
|stop_gas_alarm|`20261031-162642-e6ef6ea4`|{'ABNORMAL': 1}|
|stop_gas_offline|`20261031-162650-805749da`|{'UNCERTAIN': 1}|
|stop_smoke_alarm|`20261031-162656-0c627666`|{'NORMAL': 1, 'ABNORMAL': 1}|
|stop_steam_unknown|`20261031-162706-1714a671`|{'NORMAL': 1, 'UNCERTAIN': 1}|

共 46 条事件与 47 张观察图（含窗户复核），不等同于 46 次真实视觉识别。另保留两次历史受控导航探针：移动障碍到达与全堵不可达，未在本轮重复执行。Windows／Ubuntu 各 68 项单元测试和完整验收 6/6 通过，前端 8 项及构建通过。

第二阶段现已开始电脑端公开真实图片基线，输出 `runs/pc-vision-public-baseline/`；其范围是通用目标和人体关键点，不是全部家庭状态模型。摄像头尚未打开，待用户接入后验证。
