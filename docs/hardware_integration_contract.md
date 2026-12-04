# Hardware integration contract

Official platform details remain unavailable. This file is a handoff checklist, not evidence of hardware integration.

| Component | Existing boundary | Required vendor facts | Acceptance evidence |
|---|---|---|---|
| Chassis / motor controller | RobotBackend navigation, stop, pose | Velocity command, units, watchdog, odometry, braking, physical e-stop | Bounded motion, cancel, zero command and independent wheel/pose measurement |
| LiDAR | ROS/Nav2 adapter | Driver, topic, rate, frames, range, blind zones | Localization and moving/full blockage tests |
| RGB/depth camera | ImageFrame + detector interface | Intrinsics, depth units, timestamps, TF, synchronization | Real camera frames, calibration and depth validity |
| Gas / smoke | Recorded observation contract | Sensor type, units, calibration, threshold authority, health signal | Calibrated readings, offline handling, safe test procedure |
| 14-inch screen | HTTP operator UI | Browser/runtime, resolution, touch input | Start/cancel/report interaction on actual screen |
| Mic / speaker | Future audio adapter | Driver, channels, audio format, echo cancellation | Audible alert and command confirmation in noisy room |
| Compute board | CPU vision runner | Architecture, OS, RAM, acceleration runtime, thermal/power constraints | Measured P50/P95 latency and sustained load on board |

Startup gate: official manual + confirmed API/topics + physical stop mechanism + independent safety verification. Ubuntu VM behavior does not satisfy this gate. Keep mission/perception/report core unchanged and implement vendor calls only inside RobotBackend or dedicated observation adapters.
