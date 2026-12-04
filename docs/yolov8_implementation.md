# YOLOv8 两档实施与验证

本轮将此前三档设计收敛为两套可执行基线：`edge` 与 `enhanced`。旧 `configs/vision_profiles.design.json` 保留为历史设计；实际配置为 `configs/vision_profiles.json`。两档不是按某个未经确认的 TOPS 数字硬划分，最终选择依据板端整机时延、漏检、内存、温度和功耗测试。

## 两套方案

|环节|轻量 edge|增强 enhanced|
|---|---|---|
|通用目标检测（已实现）|YOLOv8n Detect，640 FP32 ONNX|YOLOv8s Detect，640 FP32 ONNX|
|人体与关键点（已实现）|YOLOv8n Pose，17 点|YOLOv8s Pose，17 点|
|视频调度初值（已实现时间戳重放）|物体最长每秒一次、姿态每秒五次|物体每秒五次、姿态每秒十次|
|家庭状态（待数据训练）|优先常见对象状态类；疑难对象按需裁剪分类|对象检测＋局部状态分类；有证据再加入分割／深度几何|
|人脸与授权（待实现）|有人且人脸质量足够时调用人脸检测／对齐／嵌入比对|同样独立流程，可提高处理频率与分辨率；多帧质量融合|
|动作风险（待真实序列验证）|跟踪＋关键点时序规则＋地面／休息区标定|同一基线，后续对照轻量时序模型与深度信息|
|板端候选部署（待硬件）|支持的 NPU INT8，必须校准及回归；或 GPU FP16|GPU FP16／TensorRT 或支持的 NPU；按并发资源控制调度|

Pose 已输出人体框，不增加独立 person 常驻模型。Detect 与 Pose 保持两份权重，并非已经训练好一个共享骨干的多任务网络。人脸嵌入也不属于 YOLO 身份识别；未知人物在多帧高质量匹配前不直接认定为陌生人。当前不依赖大模型逐帧识别；未来可按需辅助解释与复核，不能作为燃气等安全信号的唯一来源。

上表频率为调度配置，不是已测得的板端 FPS。单帧巡检适配器强制两通道取得新观测；尚未把持续视频队列接入 ROS。姿态推理频率不足时，应记录观察盲区，不能靠缓存补足真实动作证据。

## 各场景真实实现路线

- 门窗：标注门窗实例及开闭／遮挡／未知；先检测再进行局部状态分类，多视角与深度几何复核。窗帘遮挡时允许未知。当前 Gazebo 颜色几何规则保留为仿真基线。
- 灯／电器：可见指示灯、屏幕、发光状态可以训练；外观相同的通断状态需插座功率／设备接口反馈。仅检测到电器不等于电器未关。
- 烟雾／火焰：独立训练样本，必须含蒸汽、逆光、雾等负样本并进行时序确认。燃气不可由普通 RGB 图像测量，优先气体传感器；目前仍为虚拟通道。
- 地面障碍：视觉类别为语义补充，雷达／深度承担占用与避障信息；反光、低矮和透明物需专项测试。
- 人员进入：人体检测→跟踪→人脸检测及关键点对齐→嵌入比对→家庭授权规则；保留 unknown，不凭服装或仿真颜色作身份判断。录入需要本人授权的多角度清晰图像和删除机制。
- 老人／儿童：身份或配置决定照护对象，不由单帧身体尺寸判断年龄。跌倒需要动态变化、低位持续、地面／床／沙发关系，必要时主动靠近复核；17 点模型输出不是跌倒结论。

## 本轮可执行部分与边界

新增纯图像 `perception/yolov8.py`，验证模型 SHA256，运行静态 640 ONNX，解码／逐类 NMS／坐标还原，返回类别、框、17 点、通道时间戳、新旧状态及耗时。默认 ONNX Runtime CPU 双线程；不自动选择不存在的 GPU／NPU。

`YoloProfileDetector` 复用原 Detector 接口，人员结论保守为 UNCERTAIN。`human_pose_external` 支持两个 profile；ROS worker 仍只通过原 RobotBackend 导航和拍照。外部适配器每个观察点重新启动进程、加载模型，端到端耗时含冷启动，不能引用常驻引擎热耗时代替它。

控制台新增“YOLOv8 两档对照”实验和两个人员观测来源。只替换 visitor／elder／child 三个人员点；其余家庭状态继续明确使用原仿真通道，不冒充通用视觉识别。缺模型／依赖时返回 model_unavailable，不读取虚拟答案兜底。

## 复现

训练／导出端使用独立环境（Windows `.venv-yolo/Scripts/python`，Ubuntu `.venv-yolo/bin/python`）：

```text
python -m venv .venv-yolo
# 在环境中安装适合本机的 PyTorch，再安装：
python -m pip install -r requirements-yolo-export.txt -r requirements-yolo-runtime.txt
python scripts/fetch_yolov8_assets.py
python scripts/export_yolov8.py
python scripts/benchmark_yolov8.py --output runs/yolov8-comparison
python scripts/verify_yolo_decode.py
```

以上 `python` 应替换为该独立环境解释器。仅部署时复制四个 ONNX、清单和代码，安装 `requirements-yolo-runtime.txt`，不需要 PyTorch／Ultralytics。导出固定 Ultralytics 8.3.228、opset17、640、FP32、无内置 NMS，四份官方 PT 与导出 ONNX 均有来源与哈希清单。

公开测试：同 3 张图片×原图／暗光／过曝／模糊／遮挡 5 种版本×每种 3 次，两档各 45 次。每帧强制调用两模型，预热排除、加载单列；P50/P95 包含预处理、前向、解码及 NMS，不含磁盘读取、网络与页面渲染。另用同一静态图和人为递增时间戳验证降频次数、缓存来源；它不是实际视频或跌倒测试。不得据此计算真实家庭准确率。

下一阶段依序完成：整理家庭状态／烟雾负样本与标注规范→按家庭／拍摄批次隔离训练测试集→训练状态模型→身份模块及授权录入→真实动作序列、深度与标定→实际板端精度／性能／温升回归。未取得这些证据前，两档只能称为已运行的通用检测与姿态基线。

官方依据：[YOLOv8 任务与预训练权重](https://docs.ultralytics.com/models/yolov8/)、[导出说明](https://docs.ultralytics.com/modes/export/)。当前实现以固定版本 API 为准，不直接套用网站后来新增的模型和参数。
