# YOLOv8 训练环境使用说明（本机实测）

2026-11-01 在 `E:\hw\soft\robot` 建立并实测。本文件只写**已经跑通过的**命令与数字；没有实测的能力不写成可用。

## 0. 环境清单

| 项 | 实测值 |
|---|---|
| 位置 | `E:\hw\soft\robot\.venv-train`（5.9 GB，独占目录，删掉即卸载） |
| Python | 3.12.12（本机 Miniconda 的 base 解释器，环境本身 `include-system-site-packages=false`） |
| torch | `2.7.1+cu118` |
| torchvision | `0.22.1+cu118` |
| ultralytics | `8.3.228` |
| opencv-python | `4.14.0.94`（**必须 <5**，见第 5 节坑 4） |
| numpy | `2.5.4` |
| onnx / onnxruntime / onnxslim | `1.19.1` / `1.31.1` / `0.1.98` |
| GPU | NVIDIA GeForce RTX 3070，8191 MiB，驱动 560.94，算力 (8,6) |
| CUDA / cuDNN | torch 自带 CUDA 11.8，cuDNN 9.1.0 |
| CPU / RAM | i5-11400H 12 线程 / 15.9 GB |

已实测通过：`torch.cuda.is_available()=True`、4096×4096 矩阵乘、`yolo checks`、GPU 推理、2 epoch 训练、ONNX 导出 + onnxruntime 载入。

**注意**：`.venv-yolo` 和 `.venv-tools` 是在另一台机器（`D:\Users\11932`）建的，本机调用直接报 `No Python at ...`，**都已不可用**。本机只用 `.venv-train`。

## 1. 进入环境

每次新开 PowerShell，先跑这三行（**建议直接复制**）：

```powershell
cd E:\hw\soft\robot
$env:YOLO_CONFIG_DIR = "E:\hw\soft\robot\runs\yolo-settings"   # 别往 %APPDATA% 写配置
$env:PYTHONIOENCODING = "utf-8"                                 # 中文日志不乱码
```

然后二选一：

```powershell
# A. 直接全路径调用（最稳，不依赖激活状态）
.\.venv-train\Scripts\yolo.exe checks
.\.venv-train\Scripts\python.exe -c "import torch;print(torch.cuda.is_available())"

# B. 激活后当普通命令用
.\.venv-train\Scripts\Activate.ps1
yolo checks
deactivate
```

激活若被策略拦，先执行 `Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned`（只影响当前窗口）。

## 2. 四个任务怎么训

统一约定：**权重用本地路径**（不要让它自动下载，见坑 1），`project=runs/...` 放在仓库内，`workers=0`（Windows 下多 worker 容易卡）。

### 2.1 检测 Detect（窗户／门三态，第一优先）

数据布局与 `configs/window_state_train.yaml` 已对齐：

```text
data/window_state/
  images/train/  train/val/test 三套
  labels/train/  同名 .txt，每行：类别ID 中心x 中心y 宽 高（0–1）
```

```powershell
.\.venv-train\Scripts\yolo.exe detect train `
  model=models/yolov8/yolov8n.pt `
  data=configs/window_state_train.yaml `
  epochs=100 imgsz=640 batch=16 device=0 workers=0 `
  patience=20 seed=42 project=runs/window_training name=yolov8n_v1
```

- 首批数据没到时**不要**拿 `test_images/` 充当训练集，也不要造标签让命令跑起来。
- 先 20 张图校对标注口径，再跑 1 epoch 冒烟，确认 `labels` 被读到（日志里 `train: ... images, ... instances` 不为 0）。

### 2.2 分类 Classify（灯／电视／指示状态）

分类任务**不用** yaml，用文件夹当标签：

```text
data/lamp_state/train/lamp_lit/*.jpg
data/lamp_state/train/lamp_unlit/*.jpg
data/lamp_state/train/unobservable/*.jpg
data/lamp_state/val/...   （同样的三个子文件夹）
```

```powershell
.\.venv-train\Scripts\yolo.exe classify train `
  model=work/pretrained/yolov8n-cls.pt `
  data=data/lamp_state imgsz=224 epochs=100 batch=32 device=0 workers=0
```

注意 `model=` 要给**本地文件**。`yolov8n-cls.pt` 已下到 `work/pretrained/yolov8n-cls.pt`（5.3 MB，ImageNet-1000 预训练，实测可加载、可训练）；如果没有它，ultralytics 会去 GitHub 拉，而这台机器拉 GitHub 很慢（见坑 1）。

### 2.3 姿态 Pose

本地已有 `models/yolov8/yolov8n-pose.pt`、`yolov8s-pose.pt`，可直接推理：

```powershell
.\.venv-train\Scripts\python.exe -c "from ultralytics import YOLO; m=YOLO('models/yolov8/yolov8n-pose.pt'); r=m.predict('data/public_samples/opencv_messi5.jpg',device=0,imgsz=640)[0]; print(len(r.boxes), r.keypoints.data.shape)"
```

实测输出 `5` 个框、`(5, 17, 3)` 关键点。要微调关键点，需要**关键点标注集**（YOLO 格式：类别 + 框 + `x y v` 重复 17 次），当前仓库没有。

### 2.4 分割 Segment（障碍轮廓，需要时才做）

权重 `yolov8n-seg.pt` **本地还没有**：下载时 GitHub 连接直接建立不起来，未重试成功。需要时按坑 1 的方式手动下，或从联网好的机器拷过来。数据是 YOLO 多边形格式，命令与 detect 同构，只把 `detect` 换成 `segment`、`model` 换成 `-seg.pt`。

## 3. 显存与批量（实测，不是估计）

`yolov8n` + `imgsz=640` + AMP，训练时 ultralytics 自己报告的 `GPU_mem`：

| batch | 显存占用 | 吞吐（合成小数据，仅供量级参考） |
|---|---|---|
| 8 | 1.03 GB | — |
| 16 | 1.99 GB | 51 img/s |
| 32 | 3.98 GB | 234 img/s |

结论：8 GB 上 `yolov8n@640` 用 **batch 32** 很安全；`s` 建议 16；`m` 从 8 起；`l`/`x` 从 4 起且要实测。显存不够时先降 `batch`，再降 `imgsz`，并把改动用一条命令单独记录。

单帧推理（`yolov8n.pt`，640，含前后处理，Python `predict` 循环）实测 **33.8 ms/帧**；训练日志里的纯推理是 2.8 ms/图。两者别混着报。

## 4. 训练完导出与接回

```powershell
.\.venv-train\Scripts\yolo.exe export `
  model=runs/window_training/yolov8n_v1/weights/best.pt `
  format=onnx imgsz=640 opset=17 simplify=False
```

与仓库既有约定保持一致（见 `scripts/export_yolov8.py`：FP32、opset 17、`simplify=False`、`dynamic=False`）。导出的 ONNX 可用 `scripts/verify_yolo_decode.py` 校验与 PT 的解码一致性，再接到 `pc_vision` 的 Detector。

- **不要提前烤 TensorRT engine**：engine 绑定 GPU 架构，官方计算板还没公布。
- RKNN／其它 NPU 不在这套环境里，要 Linux + 厂商工具链。

## 5. 这台机器上的坑（都踩过）

1. **GitHub 权重下载极慢且会断**：`github.com/ultralytics/assets/...` 实测约 25 KB/s，`urllib`/`curl` 多次连接重置，ultralytics 自动下载基本必失败。对策：用 `curl -L --retry 5 --max-time 900` 手动下到本地，再把 `model=` 指向本地文件；**或在联网好的机器上下好再拷过来**。
2. **pip 全局源被设成了清华源**，但它对 `ultralytics` 的 whl 返回 403。对策：`-i https://mirrors.aliyun.com/pypi/simple`。
3. **`download.pytorch.org` 只有 0.59 MB/s**，2.7 GB 的 torch 会拖到 1 小时以上。对策：从上海交大镜像下（实测 30 MB/s）：
   `https://mirror.sjtu.edu.cn/pytorch-wheels/cu118/torch-2.7.1%2Bcu118-cp312-cp312-win_amd64.whl`（torchvision 同理，文件名替换）。
   **注意**：下完别重命名成 `torch.whl`，pip 会报 `Invalid wheel filename`，必须保留原始文件名。
4. **装 ultralytics 会把 opencv 升到 5.x**，而项目 `requirements*.txt` 要求 `<5`。装完必须回退：
   `.\.venv-train\Scripts\python.exe -m pip install "opencv-python>=4.10,<5"`。
5. **ultralytics 的自动装依赖会失败**（走默认 pip 源）：导出 ONNX 时会提示 `No module named 'onnx'` 并尝试自装失败。对策：预先装好 `onnx<=1.19.1 onnxruntime onnxslim`。
6. **别用 `| Select-Object -First N` 接训练输出**：管道提前关闭会把训练进程一起杀掉，看起来像“训练卡住”。要看日志就重定向到文件：`... *> work\log.txt`。

## 6. 训练前检查清单

- [ ] 图像与标签**同名同目录层级**，标签不是空的、坐标都在 0–1；
- [ ] 训练／验证／测试**按窗户或拍摄批次分组**，同一扇窗的不同帧不跨集合；
- [ ] 每类都有覆盖（开／关／不可观察各自够数），并检查单类漏检而不是只看总 mAP；
- [ ] 先跑 1 epoch 冒烟，确认 `instances` 数和类别数对得上；
- [ ] 命令里显式写 `seed`、`imgsz`、`batch`、`device`，并记录 ultralytics/torch 版本；
- [ ] 测试集只在最后用一次，不拿它调参。

## 7. 结果口径（不能违反的部分）

- 合成数据、冒烟训练、公开集上的指标**都不是家庭场景准确率**，不得写进提交材料当作能力证明；
- 本文第 3 节的吞吐与显存是**本机开发机**数字，不是官方板卡帧率，也不构成端侧承诺；
- 训练集上的指标不作展示；测试集冻结后只报一次；
- 漏检、低置信度、不可观察必须保留为“未知”，不能自动折算成“正常”。

## 8. 冒烟测试记录（仅证明链路，不构成效果）

2026-11-01 用**合成的两个几何色块类别**（`smoke_red` / `smoke_blue`，48 张训练 / 12 张验证，320 与 640 两种尺寸）跑了 1–2 epoch：

- 训练正常结束，`weights/best.pt`、`last.pt` 生成；
- `best.pt` 导出 ONNX 成功（11.7 MB），`onnx.checker` 通过，onnxruntime 前向输出 `(1, 6, 8400)`；
- 训练日志里的 mAP 数值**没有意义**（2 epoch、合成图形），**不予记录、不得引用**。

产物在 `runs/smoke_training/` 与 `work/smoke_ds/`，两者都在 `.gitignore` 里；确认环境没问题后可以整个删掉。

## 9. 从零重建（换机器或环境损坏时）

```powershell
cd E:\hw\soft\robot
python -m venv .venv-train
.\.venv-train\Scripts\python.exe -m pip install --upgrade pip
# torch：优先用交大镜像下 whl 再本地安装（见坑 3），保留原始文件名
curl.exe -L --retry 5 -o work\wheels\torch-2.7.1+cu118-cp312-cp312-win_amd64.whl `
  'https://mirror.sjtu.edu.cn/pytorch-wheels/cu118/torch-2.7.1%2Bcu118-cp312-cp312-win_amd64.whl'
.\.venv-train\Scripts\python.exe -m pip install --no-cache-dir `
  'work\wheels\torch-2.7.1+cu118-cp312-cp312-win_amd64.whl' -i https://mirrors.aliyun.com/pypi/simple
.\.venv-train\Scripts\python.exe -m pip install --no-cache-dir -i https://mirrors.aliyun.com/pypi/simple `
  "ultralytics==8.3.228" "opencv-python>=4.10,<5" "onnx<=1.19.1" onnxruntime onnxslim
.\.venv-train\Scripts\python.exe -c "import torch;print(torch.__version__, torch.cuda.is_available())"
```

## 10. 空间占用与清理

| 目录 | 大小 | 说明 |
|---|---|---|
| `.venv-train` | 5.9 GB | 环境本体，删掉即卸载 |
| `work\wheels` | 2.7 GB | torch 安装包，装完可删，留着可离线重装 |
| `work\pretrained` | 5.3 MB | 手动下的 `yolov8n-cls.pt`（seg 权重未下到） |
| `runs\smoke_training` / `work\smoke_ds` | 小 | 冒烟产物，可删 |

`.gitignore` 已覆盖 `runs/` 和 `work/`；`.venv-train/` 也已加入忽略列表。
