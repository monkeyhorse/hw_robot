# 专用视觉模型训练：从窗户状态开始

2026-11-01。当前门窗 CLIP 参考和 20 张灯态照片的小分类头没有达到可靠巡检水平。正式路线改为采集／整理任务数据，迁移学习专用模型，再用未见过的对象测试。已有 YOLOv8 通用预训练权重不等于已经训练过门窗状态。核心任务、RobotBackend 和报告架构保持不变。

## 先完成一个任务

第一轮只训练 YOLOv8n 检测窗户并输出三种状态，完成自动定位与状态判断：

|类别 ID|类别|标注约定|
|---|---|---|
|0|window_open|存在可见开口；微开、半开均属于未关闭|
|1|window_closed|能观察到窗扇闭合；不从一张照片声称锁扣已锁好|
|2|window_unobservable|能辨识为窗户，但遮挡、模糊或角度导致无法判断开闭|

整张画面没有窗户时，标签文件为空；不能把它当 window_closed。玻璃反光本身不等于无法确认，仍要看开闭依据。对目标窗框及相关窗扇采用一致的外接框，打开的窗扇超出原窗框时应包含窗扇；一张图中的可见目标均应标注，不只标最明显的一扇。

先统一目标单位：一个可独立开合的窗单元标一个目标；固定玻璃不混标成可开合窗。标注前先用 20 张图校对规则，避免不同人有时框整面窗墙、有时只框把手。

这些类别是第一版项目定义，不是官方比赛强制类别。实用部署仍须在验证集上校准阈值，漏检、低置信度和不清晰情况保留未知，不自动转成正常。

## 你先准备的素材

先以约 500 张不重复的真实图片为采集目标：打开约 200、关闭约 200、不可观察约 100，另外加入一些无窗户背景图。这个数量只是启动目标，不能保证效果；重点是独立对象与变化覆盖。

尽量覆盖 8–10 扇不同窗户，不同房间、材质、窗帘、反光、距离、侧视角、白天／夜间。每扇都拍开和关，避免所有开窗图都是白天、关窗图都是夜间。条件有限时可以先少量跑通，但只能描述为指定窗户实验。

手机照片可以用，之后必须加入实际电脑摄像头拍摄数据。视频按约 0.5–1 秒抽帧后仍要去掉近重复图，不能把连续 100 帧算成 100 个独立场景。保留原视频、窗户编号、房间和拍摄批次信息。

当前 `test_images/` 只有少量相关照片，且两张已用于参考校准，不能同时用它们证明训练后的独立准确率。

## 标注与划分

使用支持 YOLO 导出的标注工具，例如本地 Label Studio／CVAT，画框并选择上述三类。需要人工核对工具输出；不要未经复核就把旧模型预测当真值。

按窗户／房间／拍摄批次分组划分，例如 10 扇窗户可先用 6 扇训练、2 扇验证、2 扇测试。比例可以调整，但测试中的对象及其相邻视频帧不能回到训练。在线素材也要按原始来源分组，去重后再划分。最终摄像头测试另留。

目录对应 `configs/window_state_train.yaml`：

```text
data/window_state/
  images/train/       images/val/       images/test/
  labels/train/       labels/val/       labels/test/
```

图片 `roomA_window01_001.jpg` 对应同名 `roomA_window01_001.txt`。每行：

```text
类别ID 中心x 中心y 宽 高
```

坐标均按图片宽高归一化到 0–1。标注工具导出后，我会检查空标签、漏标、类别、坐标、重复图和跨组泄漏。不要提前创建虚假的标签来让训练命令跑起来。

## 独立 GPU 训练环境

本机实测：RTX 3050 Laptop 4096 MiB、驱动 546.33；现有 `.venv-yolo` 是 PyTorch 2.8.0+cpu，torch.cuda.is_available() 为 false。保留它运行现有控制台，另建 `.venv-train`。

> **换机更正（2026-11-01，当前设备）**：这台机器 `nvidia-smi` 实测为 **RTX 3070 8192 MiB、驱动 560.94**，不是上文的 3050 Laptop。另外 `.venv-yolo`／`.venv-tools` 都是在原机器（`D:\Users\11932\miniconda3`）建的，本机调用直接报 `No Python at ...`——**两个旧环境都不可用，不用保留**，`.venv-train` 是这台设备第一个能用的 Python 环境。cu118 的 PyTorch 在 560.94 驱动上可正常使用。下文"batch=2、显存不足改 1"是按 4 GB 写的，8 GB 上起步可用 `batch=8`（n 模型、imgsz=640），仍以实测显存占用为准。

下面采用官方提供的 PyTorch 2.7.1／torchvision 0.22.1 CUDA 11.8 组合，避免直接套用需要较新驱动的 CUDA 构建。安装后必须实际检查 CUDA，不能根据安装成功就宣布 GPU 可用。

在 Windows PowerShell 中逐行运行：

```powershell
cd E:\hw\soft\robot
python -m venv .venv-train
.venv-train\Scripts\python -m pip install --upgrade pip
.venv-train\Scripts\python -m pip install torch==2.7.1 torchvision==0.22.1 --index-url https://download.pytorch.org/whl/cu118
.venv-train\Scripts\python -m pip install ultralytics==8.3.228
.venv-train\Scripts\python -c "import torch; print(torch.__version__); print(torch.cuda.is_available()); print(torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'CUDA unavailable')"
```

预期 CUDA 为 True，设备名为 RTX 3050。若不是，先解决环境，不开始长训练。该新环境尚未在本轮安装或执行训练，不影响已有网页。

## 数据检查后训练

从项目已有官方预训练权重迁移学习，第一轮从 n 模型、batch=2 开始：

```powershell
.venv-train\Scripts\yolo detect train model=models/yolov8/yolov8n.pt data=configs/window_state_train.yaml epochs=100 imgsz=640 batch=2 device=0 workers=0 patience=20 seed=42 project=runs/window_training name=yolov8n_v1
```

4GB 显存能否容纳仍取决于实际显存占用。若显存不足，先改 batch=1；仍不足再将 imgsz 改为 512，并单独记录这个实验设置。数据和训练参数通过检查后再跑；当前没有满足要求的标注集，因此没有开始正式窗户训练。

验证与最终测试分开：

```powershell
.venv-train\Scripts\yolo detect val model=runs/window_training/yolov8n_v1/weights/best.pt data=configs/window_state_train.yaml split=val device=0
.venv-train\Scripts\yolo detect val model=runs/window_training/yolov8n_v1/weights/best.pt data=configs/window_state_train.yaml split=test device=0
```

用验证集选模型、阈值和数据改进方向；测试集用于冻结后的评估，不反复拿测试集调到好看。检查每类漏检、误报、混淆、未知覆盖和实际截图，不只看总 mAP。软件单元测试通过不是模型准确率。

合格后导出并接回现有电脑端 Detector 插件，替换窗户 CLIP 实验分支：

```powershell
.venv-train\Scripts\yolo export model=runs/window_training/yolov8n_v1/weights/best.pt format=onnx imgsz=640 opset=17 simplify=False
```

随后验证 PT／ONNX 输出一致性、摄像头输入、推理时延与报告。达到 n 版基线后，再以相同数据训练 s 版做对照，不能更换数据后仅凭结果比较模型大小。

## 后续各任务

- 门：增加自己的开／关／不可观察标签与数据；验证门窗共同训练是否互相影响。
- 灯／可见电器指示：优先 YOLOv8n-cls，对目标或指示灯裁剪分类 on／off／unobservable。保持同一灯具开关配对、按灯具分组；避免用整间房亮暗作标签或用强烈增亮增强破坏亮灭含义。不可见的内部通断不能由该模型解决。
- 人脸：先保留成熟 YuNet＋SFace，录入获授权的多角度照片并校准已登记／未登记匹配；不以少量家庭照片从零训练人脸特征网络。照护角色由人配置。
- 动作：保留 YOLOv8 Pose，使用有时序标签的真实动作视频训练／验证后续时序模块，含站立、坐下、弯腰、床上休息、地面躺卧与跌倒负正例。不能用几张静态图完成“确认跌倒”。
- 通行区域：需地面／障碍标注及几何验证；物体框不自动等于通行安全。其他传感器按当前优先级后置。

官方依据：[YOLO 检测训练／验证／导出](https://docs.ultralytics.com/tasks/detect/)、[分类训练](https://docs.ultralytics.com/tasks/classify/)、[PyTorch 历史版本安装命令](https://pytorch.org/get-started/previous-versions/)。官网默认示例已转向其他 YOLO 版本，本项目继续明确指定 YOLOv8 与固定软件版本。
