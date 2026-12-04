# S100 联合控制台板端源码备份

2026-12-03 通过 SSH 从 `192.168.0.5` 只读复制到 Windows。核对时 `homeguard-joint-console-phase2.service` 处于 inactive，MainPID 为 0。当天最后一条启动记录指向 `/home/wheeltec/homeguard/joint_console_phase2_20261201_pose_route_rgbfix/run_phase2.sh`。

| 备份位置 | 含义 |
| --- | --- |
| `board/homeguard/joint_console_phase2_20261201_pose_route_rgbfix/` | 根据服务日志确认的最后一次启动版本。入口为 `run_phase2.sh`，Qt 主程序为 `homeguard_phase1/console.py`。 |
| `board/homeguard/joint_console_phase2_20261202_point_safe_zone/` | 同时保留的较新的板端版本。日志显示它曾启动，最后启动记录随后回到 rgbfix。 |
| `board/homeguard/native_console_20261126/`、`board/homeguard/current/` | 相机、视觉处理、共用 RKNN 解码和模型清单等依赖。 |
| `board/.local/`、`board/.config/`、`board/hec_extension_20261123/` | 应用启动入口、车辆桥接代码、定位导航配置和当前地图等项目依赖。 |

共复制 673 个文件，逐一校验板端与 Windows 的 SHA-256。`board_manifest.json` 保存文件哈希、模式、66 条板端符号链接的目标及源目录映射。备份范围为源码和项目配置，包含地图文件，模型权重、回放素材和系统运行环境需从板端另行获取。本次操作保持板端服务状态。
