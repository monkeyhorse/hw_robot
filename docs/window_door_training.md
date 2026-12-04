# 窗户/门状态检测：yolov8n 训练记录

## 2026-11-17 门数据删图后的标签同步（不是新训练）

用户从门二类数据手动删除351张图后，已将对应351份孤立标签移到`data/quarantine/door_label_cleanup_20261117/`（train 341、test 10）。当前门数据train/valid/test为2976/368/223，共3567对；未进一步删图、复标或重划分。当前manifest/README已同步，配对及保留文件/备份哈希验证通过。下文门3918张是初次拆分历史值；本轮未修改窗数据或原始四类数据。

## 2026-11-17 圆窗剔除（不是新训练）

在下述外立面清理基础上，再移出71张圆形/椭圆形窗户图片及配对标签，包含逐图确认的增强版本。当前窗数据train/valid/test为1552/124/38张，共1714对；拱顶但主体矩形的窗户保留。备份和逐文件恢复清单见`data/quarantine/window_round_cleanup_20261117/`。原四类及门数据未改，保留原划分和其余标签；图/标配对、保留文件和备份哈希已验证。下文1785张为本轮清理前历史数量。

## 2026-11-16 数据整理补充（不是新训练）

**后续窗户清理已覆盖下列初次拆分数量：** 窗户当前train/valid/test为1618/127/40张，共1785张。已同步手动删图遗留的913份孤立标签，移出985张明确外立面图及配对标签；恢复清单位于`data/quarantine/window_cleanup_20261116/operations.json`，当前统计见窗户目录README及split_manifest.json。原划分、多边形格式和其余标注不变，不代表已消除划分泄漏或完成室内状态审核。

按用户要求，将当前四类原始数据按标签拆为两个独立文件夹，保留原件及原train/valid/test划分，不清理或重划分数据：

- 门：`data/public/door_status_2class`；0=`door_closed`、1=`door_open`；train/valid/test分别3317/368/233张。
- 窗：`data/public/window_status_2class`；0=`window_closed`、1=`window_open`；train/valid/test分别3334/266/83张。

当前源数据没有同时含门窗标签的图片。每份附`data.yaml`、来源README及`split_manifest.json`（溯源/哈希）。图片为独立副本，原始目录仍在`data/public/window_door_candidates/Window Door Status Detection.v2i.yolov8`。

本次只筛选类别并重编号；原多边形坐标保持不变，正式Detect训练前仍需规范格式和审核标注。原有同源/连拍泄漏及数据域问题未消除，不表示新模型训练或家庭效果改善。

2026-11-02。数据集：Roboflow **Window Door Status Detection v2**（CC BY 4.0），4 类
`door_closed / door_open / window_closed / window_open`，6,651 / 634 / 316 张（512×512）。

## 训练配置

```powershell
$env:PYTORCH_CUDA_ALLOC_CONF='expandable_segments:True'
.\.venv-train\Scripts\yolo.exe detect train `
  model=models/yolov8/yolov8n.pt data=configs/window_door_status.yaml `
  epochs=50 imgsz=512 batch=32 device=0 workers=8 seed=42 patience=12 `
  project=runs/window_door name=yolov8n_v1 plots=True
```

- 设备：RTX 3070（CUDA 11.8），AMP 开启
- 显存：**3.0 GB**；速度约 **6.2 it/s → 40 秒/epoch**；50 epoch 约 33 分钟
- 50 epoch 全部跑完（patience 未触发），最佳权重在 epoch 31 附近
- 注意：`workers=0` 时会退化成 1.2 s/it（4.2 分钟/epoch），**必须给 workers**

## 结果

### 官方 valid（634 张，**含 11.5% 划分泄漏**，偏乐观）

| 类别 | P | R | mAP50 | mAP50-95 |
|---|---|---|---|---|
| all | 0.883 | 0.864 | 0.892 | 0.762 |
| door_closed | 0.980 | 0.984 | 0.994 | 0.935 |
| door_open | 0.983 | 0.995 | 0.991 | 0.870 |
| window_closed | 0.896 | 0.891 | 0.918 | 0.787 |
| **window_open** | 0.672 | 0.587 | **0.667** | **0.455** |

### 官方 test（316 张，含 9.5% 泄漏）

| 类别 | P | R | mAP50 | mAP50-95 |
|---|---|---|---|---|
| all | 0.873 | 0.817 | 0.866 | 0.745 |
| door_closed | 0.978 | 0.978 | 0.991 | 0.922 |
| door_open | 0.980 | 1.000 | 0.995 | 0.901 |
| window_closed | 0.868 | 0.837 | 0.935 | 0.786 |
| **window_open** | 0.667 | 0.453 | **0.543** | **0.374** |

### 干净 test（286 张，源图组与 train 无重叠）

| 类别 | P | R | mAP50 | mAP50-95 |
|---|---|---|---|---|
| all | 0.790 | 0.845 | 0.825 | 0.690 |
| door_closed | 0.966 | 0.978 | 0.991 | 0.922 |
| door_open | 0.970 | 1.000 | 0.995 | 0.901 |
| window_closed | 0.628 | 0.909 | 0.768 | 0.559 |
| **window_open** | 0.597 | 0.493 | **0.548** | **0.377** |

> `window_closed` 在干净 test 里只有 13 个实例（去掉泄漏图后剩得很少），这一行噪声很大，别单独引用。

### 干净 valid（561 张，样本更多，推荐引用这一行看窗户）

| 类别 | P | R | mAP50 | mAP50-95 |
|---|---|---|---|---|
| all | 0.863 | 0.840 | 0.866 | 0.728 |
| door_closed | 0.980 | 0.984 | 0.994 | 0.935 |
| door_open | 0.983 | 0.995 | 0.991 | 0.870 |
| window_closed | 0.804 | 0.804 | 0.802 | 0.644 |
| **window_open** | 0.685 | 0.577 | **0.675** | **0.462** |

## 混淆矩阵说了什么（干净 valid）

| 真实 → 预测 | 数量 |
|---|---|
| window_open → window_open（正确） | 127 |
| **window_open → 背景（漏检）** | **86** |
| window_open → window_closed（错判为关） | 3 |
| window_closed → window_closed（正确） | 37 |
| window_closed → 背景（漏检） | 11 |
| window_closed → window_open | 4 |
| door_closed → door_closed | 181 |
| door_open → door_open | 185 |

**关键结论：窗户开的失败方式是"漏检"，不是"把开判成关"。** 189 个开窗实例里 86 个完全没检出，
只有 3 个被错判成关。这个失败模式对你的系统是可接受的——漏检应该进 `UNKNOWN` 等复核，
而不是被当成"关好了"；真正危险的是"开→判成关"，这一项几乎为零。

门的两类（闭/开）已经很好（mAP50 0.99），可以直接用。

## 导出与一致性

```powershell
.\.venv-train\Scripts\yolo.exe export model=runs/window_door/yolov8n_v1/weights/best.pt `
  format=onnx imgsz=512 opset=17 simplify=False device=0
```

- 产物：`best.pt`（5.94 MB）、`best.onnx`（11.62 MB）
- PT vs ONNX 在 12 张干净测试图上对比：**14/14 框完全一致**（类别一致，最小 IoU **0.9997**）

## 必须保留的边界

1. **数据域是网络商品图**：文件名可见 `istockphoto-…`、`91004Pfs0rL__AC_SL1500__`（亚马逊商品图）、
   `Door1797_png`、`Plastic103_png`。画面是干净的产品照/装修照，**没有家庭巡检的杂乱背景、
   距离变化、夜间照明、部分遮挡、人物干扰**。这些指标不能当作家庭场景准确率。
2. **划分泄漏**：官方 test 有 9.5%、valid 有 11.5% 的图和 train 同源（Roboflow 增强副本），
   所以"官方 test"那几个数仍偏乐观；引用请用上面的**干净集**。
3. **类别里没有 `unobservable`**：你的项目定义是三态（开/关/不可观察），这个数据集只有两态，
   部署时必须自己补"不可观察"的判定（低置信度、玻璃反光、被遮挡都归未知）。
4. **标注格式混用**：train 里 948 个对象是多边形标注，Ultralytics 只用其外接框，会打 WARNING。
5. 这是 yolov8n、512 输入的结果；换 640 或换 s 模型需要重训后重新评估，不能直接假定更好。

## 实时界面（2026-11-02 新增）

`powershell
 = "E:\hw\soft\robot\runs\yolo-settings"
.\.venv-train\Scripts\python.exe scripts\run_window_web.py --source 0 --port 8017
`

浏览器打开 **http://127.0.0.1:8017/**。

- 左边实时画面：**开 = 红框，关 = 绿框**，标签写成 窗-开 0.87 / 门-关 0.94；
  一旦画面里出现"开"态，整屏加红边提示；
- 右侧计数：窗-开 / 窗-关 / 门-开 / 门-关 / 目标总数 / 帧数；
- **置信度滑块**（0.05–0.95，默认 0.35）：实时生效，方便现场调松紧；
- 按钮：暂停、存快照（存到 uns/window_camera/）；
- 接口：GET /api/status、POST /api/conf、POST /api/pause、POST /api/snapshot。

实测（用干净的 window_open 测试图）：window_open 检出 2 个框，置信度 0.42 / 0.39，界面红框与中文标签正常。

**现场使用预期**：这个模型只见过网络商品图，**在你家里大概率会漏检或误检**。先用滑块把阈值降到 0.2 看看能不能检出，再决定要不要补数据重训。界面顶部已经写明"网络商品图训练，家庭场景待验证"。
## 拆分专用模型实验（2026-11-03）

按"窗户、门各训一个 2 类模型"的要求做了对照实验，各 200 轮。

### 数据集

| 数据集 | train | valid | test | 干净评估集 |
|---|---|---|---|---|
| window_only（关/开） | 3,334 图 / 3,889 框 | 266 / 308 | 83 / 118 | clean_test 53、clean_valid 193 |
| door_only（关/开） | 3,317 图 / 3,329 框 | 368 / 368 | 233 / 233 | clean_test 233、clean_valid 368 |

拆分规则：只保留该类别的框，另一类别的图整张丢弃（窗户模型丢 3,317 张纯门图，反之亦然）。

### 训练配置（两者相同）

`powershell
yolo detect train model=models/yolov8/yolov8n.pt data=data/public/<task>/data.yaml 
  epochs=200 imgsz=512 batch=64 device=0 workers=4 seed=42 patience=40 
  project=runs/split_models name=<task>_yolov8n
`

显存 **5.6 GB**，约 13 秒/轮。workers=8 会因系统内存不足崩（DataLoader worker exited unexpectedly），必须用 4。

### 门模型：很好

| 评估集 | all mAP50 / mAP50-95 | door_closed R | door_open R |
|---|---|---|---|
| test 233 | 0.994 / 0.917 | 0.989 | 0.993 |
| clean_test 233 | 0.994 / 0.917 | 0.989 | 0.993 |
| clean_valid 368 | 0.992 / 0.902 | 0.980 | 0.984 |

最佳 mAP50-95 = **0.901**（epoch 175）。

### 窗户模型：**没有变好，反而更差**

| 评估集 | window_open R | window_open mAP50 | window_closed R |
|---|---|---|---|
| window test 83 | 0.440 | 0.528 | 0.773 |
| clean_test 53 | 0.440 | 0.529 | 0.532 |
| clean_valid 193 | 0.596 | 0.659 | 0.696 |

和旧的 4 类模型在同一 clean_valid 上对比：

| 指标 | 4 类模型 | 窗户专用 | 变化 |
|---|---|---|---|
| window_open 召回 | 0.577 | 0.596 | +0.019（噪声内） |
| window_open mAP50 | 0.675 | 0.659 | −0.016 |
| window_closed 召回 | 0.804 | 0.696 | **−0.108** |
| 总体 mAP50 | 0.866 | 0.677 | −0.189 |

在 53 张干净测试图上的覆盖率对比（conf 0.25）：

| 模型 | 检出窗的图 | 窗框总数 | 平均置信度 |
|---|---|---|---|
| 窗户专用 | 46 / 53 | 66 | 0.715 |
| **门窗 4 类** | **50 / 53** | **75** | **0.755** |

**结论：拆分没有带来收益。** 同一张窗图，4 类模型能检出 2 个 window_open，专用模型一个都检不出。

推测原因：拆掉 3,317 张纯门图后，训练量从 6,651 降到 3,334，模型少见了大量室内背景、材质、光照，反而变得更保守。也就是说，那些"别的类别的图"当作背景/困难负样本是有价值的。

### 当前建议

- **部署仍用 4 类模型**（uns/window_door/yolov8n_v1），它在窗户上更强、且能同时看门；
- 门专用模型留着，因为门的指标确实高，将来如果单独做门禁巡检可以用；
- **继续在商品图上调参不会解决你遇到的问题**。下一步应该是：用电脑摄像头在真实房间拍 20–50 张窗/门（开、关、白天、晚上各几张），先看现有模型在上面漏成什么样，再决定微调还是重训。
