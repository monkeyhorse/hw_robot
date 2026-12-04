# 窗户/门识别 + 跌倒优化：本阶段改动包

时间范围：**2026-11-02 22:00 ~ 2026-11-03 09:20**（从开始训练门窗模型，到跌倒判定优化，再到拆分两个专用模型）

本包只放**代码、配置、文档、best 权重**。数据集、ONNX、训练日志、中间产物都不放——原因见第 6 节。

---

## 1. 新增文件

| 文件 | 大小 | 时间 | 作用 |
|---|---|---|---|
| `configs/window_door_status.yaml` | 0.5 KB | 11-02 22:03 | 门窗 4 类训练配置（door_closed / door_open / window_closed / window_open） |
| `scripts/run_window_web.py` | 17.4 KB | 11-03 09:17 | **门窗状态识别网页 UI**：实时流 + 红/绿框 + 计数 + 置信度滑块 + **三模型运行时切换** |
| `docs/window_door_training.md` | 8.8 KB | 11-03 09:02 | 训练全记录：数据来源、参数、三套评估、混淆矩阵、拆分实验与结论 |
| `deliverables/fall_detection/` + `fall_detection_20261102.zip` | 11.6 MB | 11-02 23:18 | 跌倒候选验证台独立包（主仓库另存） |

## 2. 修改文件

| 文件 | 大小 | 时间 | 改了什么 |
|---|---|---|---|
| `scripts/run_fall_web.py` | 33.1 KB | 11-03 09:18 | 跌定判定重做：双通道（动态下坠 / 静态倒地）、状态驱动告警（起身 2s 解除、离画面 3s 解除）、`解除跌倒告警` 按钮与人工抑制、`--selftest` 8 项自检、`unknown` 姿态不再算横躺、BGR/RGB 标签颜色、摄像头缺失不退出 |
| `scripts/face_overlay.py` | 5.2 KB | 11-03 09:17 | 视频按原帧率节流；**摄像头掉线自动重连**（3 秒重试，不再 exit）；标签颜色修正 |
| `scripts/run_face_web.py` | 15.8 KB | 11-03 09:18 | 摄像头缺失时服务照常启动并提示，插回自动恢复 |
| `docs/fall_camera_usage.md` | 6.7 KB | 11-02 23:18 | 重写判定章节：为什么重做、新结构、参数、自检结果 |

## 3. 模型（新增）

| 权重 | 类别 | 关键指标（干净评估集） | 建议用途 |
|---|---|---|---|
| `models/window_door_4class/yolov8n_4class_best.pt` | 4 类 | window_open R 0.577 / mAP50 0.675；door mAP50 0.99 | **当前默认**，窗户更强且能同时看门 |
| `models/window_2class/window_yolov8n_best.pt` | 窗 关/开 | window_open R 0.596；53 张图上只覆盖 46 张 | 对照用，**比 4 类差**，不建议部署 |
| `models/door_2class/door_yolov8n_best.pt` | 门 关/开 | mAP50 **0.994** / mAP50-95 **0.902** | 单独做门禁/门状态巡检时用 |

三个模型都在 UI 下拉框里，可运行时切换，下一帧生效。

## 4. 训练与数据（可重建，未打包）

数据集都是 Roboflow **Window Door Status Detection v2**（CC BY 4.0）派生的，仓库内路径：

```text
data/public/Window Door Status Detection.v2i.yolov8   # 原始 4 类，6651/634/316
data/public/window_only        # 窗 2 类，3334/266/83
data/public/door_only          # 门 2 类，3317/368/233
data/public/window_only_clean_valid|test   # 去掉与 train 同源图
data/public/door_only_clean_valid|test
```

重建命令（脚本见 `docs/window_door_training.md`）：

```powershell
# 4 类
.\.venv-train\Scripts\yolo.exe detect train model=models/yolov8/yolov8n.pt `
  data=configs/window_door_status.yaml epochs=50 imgsz=512 batch=32 device=0 workers=8

# 窗户专用（200 轮）
.\.venv-train\Scripts\yolo.exe detect train model=models/yolov8/yolov8n.pt `
  data=data/public/window_only/data.yaml epochs=200 imgsz=512 batch=64 device=0 workers=4

# 门专用（200 轮）
.\.venv-train\Scripts\yolo.exe detect train model=models/yolov8/yolov8n.pt `
  data=data/public/door_only/data.yaml epochs=200 imgsz=512 batch=64 device=0 workers=4
```

**注意**：`workers=8` 配 `batch=64` 会因系统内存不足崩（`DataLoader worker exited unexpectedly`），必须用 `workers=4`。显存实测 **5.6 GB**。

## 5. 怎么用

### 门窗 UI

```powershell
cd <repo>
$env:YOLO_CONFIG_DIR = "<repo>\runs\yolo-settings"
.\.venv-train\Scripts\python.exe scripts\run_window_web.py --source 0 --port 8017 --model window_door
```

打开 <http://127.0.0.1:8017/>：左侧画面（开=红框、关=绿框），右侧可切模型、调置信度、存快照。
接口：`/api/status`、`/api/models`、`/api/model`、`/api/conf`、`/api/pause`、`/api/snapshot`。

### 跌倒验证台

```powershell
.\.venv-train\Scripts\python.exe scripts\run_fall_web.py --source 0 --backend pose --port 8016
.\.venv-train\Scripts\python.exe scripts\run_fall_web.py --selftest   # 不连相机跑 8 项逻辑自检
```

打开 <http://127.0.0.1:8016/>，右侧有「解除跌倒告警」按钮。

## 6. 没打包的东西及原因

| 未打包 | 原因 |
|---|---|
| `data/public/**` 全部数据集 | 约 400 MB，且可由 Roboflow 原集 + 拆分脚本重建 |
| `*.onnx`（3 个，各 11.6 MB） | `.pt` 已在包里；需要 ONNX 时一条命令导出（见下） |
| `last.pt` | 训练中间态，无独立用途 |
| `runs/**/results.csv`、曲线图、日志 | 指标已整理进 `docs/window_door_training.md` |
| `.venv-train` | 6 GB，换机应重装 |
| `work/`、`runs/fall_camera`、`runs/window_camera` | 调试快照与临时文件 |

导出 ONNX：

```powershell
.\.venv-train\Scripts\yolo.exe export model=<best.pt> format=onnx imgsz=512 opset=17 simplify=False
```

## 7. 本阶段结论（重要）

1. **拆分专用模型对窗户没有帮助，反而更差**：同一批 53 张干净测试图，4 类模型覆盖 50 张、窗户专用只有 46 张；`window_closed` 召回从 0.804 掉到 0.696。原因是拆掉门图后训练量从 6,651 降到 3,334，模型少见了大量室内背景。
2. **门很容易，窗户很难**：门 mAP50 0.994（门缝透光特征强），窗户 `window_open` 召回只有 0.58 左右（玻璃反光、透射、开窗后窗体跑出框）。
3. **真正的瓶颈是数据域**：所有指标都在网络商品图上测的。真实家庭画面里模型会明显变差——这不是调参能解决的，需要补拍真实照片。
4. **跌倒告警已改为状态驱动**：不再是固定 10 秒，而是"一直躺就保持、起身 2 秒解除、走出画面 3 秒解除、可手动解除"；`unknown` 姿态（只有半身入画）不再被误判成横躺。

## 8. 边界声明

- 以上所有数字都是**公开数据集/开发片段**上的结果，**不是家庭场景准确率**；
- 门窗模型训练图全部来自网络商品照，未在你的房间里验证过；
- 跌倒是"候选"不是"确诊"，没有深度、没有地面标定；
- 匹配/检测结果只作复核线索，不构成门禁或告警处置结论。
