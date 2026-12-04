# S100 鲁班猫 4 视觉模型本地部署准备

## 视觉控制台的人脸与姿态 NPU 模式

控制台的人脸模式使用 `models/yunet.rknn` 检测人脸及五点。登记库有有效模板时，使用 `models/sface.rknn` 提取特征，并沿用板端 `~/face-test-gallery.json`。板端对照验证了已有模板的匹配。人体姿态模式使用 `models/person_pose.rknn`，由 CPU 跟踪同一人体并判断快速下坠和持续横躺。两项都在 `8085`。板端运行 [跌倒与日常动作对照回放](../../runs/s100_vision_alerts_final_acceptance/board_actions_validation.json)，快速跌倒示例在视频时间 3.67 秒提示疑似跌倒，日常动作示例未告警。

切换模式释放上一个模式的模型。所有模式共用同一个 Astra RGB 订阅和 JPEG 编码线程。没有画面客户端时暂停 JPEG 编码，没有检测结果请求时暂停推理。无图像和推理需求时跳过 OpenCV 图像转换。

重新转换 YuNet 时，在 x86_64 Linux 的 Toolkit2 2.3.2 环境中，从工程根目录运行以下命令。运行前准备源文件 `models/face/yunet.onnx`。脚本拒绝覆盖已有的 RKNN 和清单。

```bash
python deliverables/s100_rknn_20261123/compile_yunet.py models/face/yunet.onnx
python deliverables/s100_rknn_20261123/compile_sface.py models/face/sface.onnx
```

板端运行时从 `~/homeguard/current/rknn/` 读取模型、清单与后处理模块。控制台在 `8085` 提供实时图像和检测结果。两张公开人脸样例的框与同输入 OpenCV 版本的最小 IoU 为 0.9988，姿态样例中检出的人体均返回 17 个关键点。[板端对照记录](../../runs/s100_face_pose_npu_acceptance/board_validation.json)

## 模型选型

| 用途 | 模型 | 依据 |
| --- | --- | --- |
| 明确的门巡检点 | door | 项目训练的 YOLOv8n 门专用权重。历史 clean_test 233 张的 mAP50 / mAP50–95 为 0.994 / 0.917。 |
| 窗户或门窗混合视野 | window_door | 项目训练的四类权重。同一批 53 张清理过的窗图以 conf 0.25 对照，四类模型有窗检出的图为 50 张，窗专用模型为 46 张。四类在同一 clean_valid 的开窗 AP50 也略高（0.675 对 0.659），开窗召回略低（0.577 对 0.596）。 |
| 人体姿态基线 | person_pose | 公开预训练 YOLOv8n-pose，输出 17 个关键点，供后续时序复核。 |

历史结果见项目 docs/window_door_training.md。上述成绩来自既有数据与拆分。旧权重可能见过后来重新划分的数据，现有规范化测试集不能直接作为这些权重的独立精度证明。面向家庭现场还需单独测误报及漏报。

火烟只有一轮训练或吞吐冒烟记录，灯态只做过小样本线性头，公开跌倒权重没有足够验证。它们未纳入本轮板端主模型。

## 转换和板端运行

models.json 固定权重来源、类标、输入大小和 ONNX 哈希。门和四类模型使用训练大小 512，姿态基线使用 640。三份 ONNX 已随目录保存。优先由 x86_64 Linux 上的 RKNN Toolkit2 生成 RK3588 非量化模型。

```bash
python compile_rknn.py --verify-simulator door window_door person_pose
```

已用 Toolkit2 2.3.2 转出三份非量化 RK3588 模型，安装环境使用 setuptools 80.9.0。门和门窗模型保留 512 输入，NPU 输出三尺度检测头，rknn_heads.py 在 CPU 上解码，以避开整图输出版本的 NPU 寄存器位宽告警。人体姿态使用原始单输出图。每个 RKNN 文件需配套同名 .rknn.json。部署时把目录与生成的文件一起交给鲁班猫 4。按原厂驱动版本选兼容的 RKNN Lite2 和 librknnrt，再用同一组样例分别测自动选核和三核。

```bash
python3 run_model.py door example.jpg --repeat 30
python3 run_model.py door example.jpg --core all --repeat 30
python3 run_model.py window_door example.jpg --repeat 30
```

运行时按巡检点选择一个模型，仅在需要人体关键点时运行姿态。核心推理不依赖 ROS，Astra 图像可继续由已有 RobotBackend 采集，再提交给 Model.infer。当前入口接受图像文件。复用现有预处理与解码，RKNN 初始化失败直接报错，避免 CPU 回退掩盖加速测试结果。

INT8 用训练侧代表样本做校准，需要与 ONNX 基线比较类别、框、关键点和各类漏检后再替换。三核可能加速部分模型，选择时以板上 P95 延迟和导航并发负载为准。RGA 预处理和 MPP 视频编码属于后续可独立计时的优化。

## 验证记录

onnx_smoke.jsonl 保存 Windows ONNX Runtime 的三组静态图冒烟输出。三份模型均成功解码。该文件用于输入和输出对照。项目完整检查结果位于 runs/s100_rknn_local_acceptance/summary.json。

三份 RKNN 文件已通过文件头和 SHA-256 检查。WSL 模拟器用固定合成输入对照 ONNX，验证输出形状和数值均为有限值。误差统计见各模型的 .rknn.json，完整转换日志见 compile_rknn.log。板端尚未写入，实际 NPU 延迟、精度、持续运行和相机链路待验证。

- RKNN 工具 https://github.com/airockchip/rknn-toolkit2
- Rockchip 模型示例 https://github.com/airockchip/rknn_model_zoo
