# 家庭巡检上位机 V1

React/TypeScript 前端 + FastAPI/REST/WebSocket 服务 + SQLite 事件与任务历史。核心任务继续使用 PatrolMission；ROS 调用位于 Ros2Nav2Backend。服务与 ROS 工作进程分开：服务使用 `.venv`，工作进程使用 `/usr/bin/python3` 与 apt ROS 环境，避免 cv_bridge 与不同 NumPy 环境混用。

## Ubuntu 启动

需要在 Ubuntu 查看三维场景时，推荐在另一个终端执行 `cd ~/hw_soft_robot && bash scripts/open_sim_view.sh`。脚本会通过控制服务启动/检查家庭世界，补齐图形环境并打开 Gazebo；已有窗口时提示切换查看，不重复创建窗口。控制服务须先运行。单独运行 `gzclient` 只打开查看器，并不负责启动家庭仿真世界。

世界重启后旧查看窗口可能冻结。可执行 `bash scripts/open_sim_view.sh --reconnect`，只重连当前用户的 Gazebo 查看窗口，不取消任务。脚本会自动检查查看器是否早于当前服务启动，并使用 `GAZEBO_IP=127.0.0.1` 和本机 master 地址，避免 VMware 双网卡中不可达地址导致画面不同步。此配置用于同一 Ubuntu 内的服务与查看器。

先停止此前单独启动的任务和 Gazebo 实例。上位机只管理它自己启动的进程组，不会接管、强行终止其他 Gazebo 会话。

```bash
cd ~/hw_soft_robot
.venv/bin/python -m pip install -r requirements-ui.txt
bash scripts/run_operator.sh
```

Windows 浏览器打开 `http://192.168.75.128:8000`（当前 VM NAT 地址），Ubuntu 本机打开 `http://127.0.0.1:8000`。地址变化时使用 VM 当前 IP。

Windows 也可在资源管理器双击项目根目录的 `打开巡检控制台.url`。不要双击 `operator_ui/web/index.html` 或使用 `file:///...` 地址：前者是需要 Vite 构建/服务的源码入口，后者绕过了 Ubuntu 控制服务，不能作为控制台使用。

界面操作：启动仿真 → 等待已就绪 → 选择场景 → 开始巡检。当前可运行三房间采集、窗户关闭、窗户打开。其余场景在“场景与进度”中明确标记待实现，不提供虚假运行结果。

重复执行 `bash scripts/run_operator.sh` 时，脚本先检查 8000 端口。如果确认已有本控制台，提示“控制台已在运行”并正常退出，不导入第二个服务、不重置任务记录；若是其他服务或无响应，则提示检查，不自动杀进程。原有控制台正常运行时直接使用浏览器即可。

任务结束后，可再次启动其他任务而不重置定位。需要全新环境时，先取消并等待任务结束，再停止仿真、重新启动；只有新世界的首个任务设置已知出生位姿。启动前必须确保不存在其他不受控的同名 Gazebo 服务。

## 可见功能

若浏览器仍显示旧版白屏，请强制刷新（Ctrl+F5）。2026-10-30 已修复启动期间 `image_age_seconds=null` 被直接调用 `toFixed` 的渲染错误，加入未知/非有限测量值防护和渲染错误兜底。即使界面显示异常，也保留重新加载与提交取消请求的入口；不要以页面空白推断任务已经停止。

操作顺序：先“启动仿真”，等待“已就绪”，选择“三房间巡检采集”或窗户正常/异常场景，再点“开始巡检”。等待定位/相机期间显示等待信息。运行中使用“取消并停止”，需要重建世界时先等待任务结束，再停止和启动仿真。

- 地图、目标和实际 map→base_link TF 轨迹。
- 工作进程提供的实时机器人相机预览；结束后明确标为快照。
- 任务状态、阶段时间、观察与风险事件。
- 告警确认时间保存在 SQLite，原始 ABNORMAL/UNCERTAIN 事件不会被清除或改为正常。
- 完成任务的 HTML 报告与历史任务日志。
- 任务取消通过工作进程内 RobotBackend.stop 取消导航并发送零速度。服务先显示 CANCELLING，工作进程完成后才显示 CANCELLED；停止或清理错误标记为 FAILED。
- WebSocket 每约 0.5 秒推送状态。该频率是界面更新频率，不是模型推理帧率或硬件急停响应承诺。

这是开发局域网控制服务，尚未实现多用户身份和权限系统；正式硬件部署需要补齐访问权限。服务不是对外发布的网站。

## 前端修改与构建

```powershell
cd E:\hw\soft\robot\operator_ui\web
npm ci
npm run build
```

将 `operator_ui/web/dist` 同步到 Ubuntu 对应目录，浏览器刷新即可。Ubuntu 无需运行 npm 开发服务器。包版本由 package-lock.json 记录。

## 运行数据与恢复

`runs/operator/history.sqlite` 保存任务和事件；`runs/operator/<任务ID>/` 保存进度、预览、工作日志和 `mission/` 巡检证据。服务重启时，不会将失去控制的工作进程标为仍在运行；未结束任务标记失败并要求检查机器人状态。仿真启动日志为 `runs/operator/world.log`。

## 本次实际验证

- `20261030-163240-7cc857ec`：通过控制 API 启动窗户打开巡检，完成并产生 ABNORMAL；浏览器操作确认事件，原始异常仍保留。
- `20261030-163722-28edd93f`：导航期间取消；Nav2 结果状态 5、任务 CANCELLED、stop_confirmed=true。该次请求到任务结束约 0.84 秒（单次墙钟测量，非时延保证）。独立 TF 检查显示取消后 3 秒位置变化约 0.0017 m（定位测量，非物理真值速度）。
- 停止并重新启动世界后，`20261030-163917-c83b59db` 重新初始化定位、完成关闭窗户巡检并返回 NORMAL。
- HTTP 与 WebSocket 实测正常；不相关 Origin 的控制请求被拒绝。

早期联调中的整数字段初始化错误已修正，失败任务保留在历史中。前端与机器人模型均仍有阶段性限制；六类场景的剩余工作见 `requirements_traceability.md`。

最终实现对取消同时等待取消响应和导航 Action 终态；无法确认时保留目标句柄以便重试并报告失败，不将取消响应本身视为已停止。最终实现复测任务 `20261030-164708-0d651df2` 返回 CANCELLED、Nav2 状态 5、stop_confirmed=true。随后 `20261030-164742-7d891c2d` 完成窗户打开检测并返回 ABNORMAL。本轮 Windows/Ubuntu 各 25 项单元测试及完整 6/6 验收通过。
