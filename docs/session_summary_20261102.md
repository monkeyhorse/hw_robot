# 本次会话工作总结（2026-11-01 ~ 2026-11-02）

一句话：**把这台设备从"跑不了任何命令"变成"能训练、能开摄像头做实时识别、能出打包件"，同时把数据集、K230 素材、跌倒与活体两条技术路线的真实情况摸清了；最后还找到并验证了一份可用的窗户检测训练集。**

---

## 一、系统与环境层面

| 事项 | 结果 |
|---|---|
| 工作区权限故障 | 一开始任何命令都报 `grantWrite(E:\hw\soft\robot)` 失败。诊断出根因是目录缺少 `WRITE_OWNER`，已修复（备份与回滚脚本在 `E:\hw\soft\robot-acl-recovery\`） |
| 旧虚拟环境 | `.venv-yolo`、`.venv-tools` 是**另一台机器**（`D:\Users\11932`）建的，本机调用直接报 `No Python at ...`，两个都不可用 |
| 新建训练环境 | `E:\hw\soft\robot\.venv-train`（6.0 GB）：Python 3.12.12 + torch 2.7.1+cu118 + torchvision 0.22.1+cu118 + ultralytics 8.3.228 + opencv 4.14.0.94 + onnx/onnxruntime/onnxslim |
| 硬件事实更正 | 这台是 **RTX 3070 8192 MiB / 驱动 560.94**，不是交接文档写的 RTX 3050 Laptop 4 GB / 546.33 |
| 最终自检 | `torch.cuda.is_available()=True`；`yolo checks` 全绿；仓库单元测试 **83 项通过（19 跳过）** |

---

## 二、新增文件

| 文件 | 大小 | 作用 | 状态 |
|---|---|---|---|
| `docs/public_datasets.md` | 17.2 KB | 公开数据集清单：逐任务可用性、许可证、下载可达性实测、禁用清单 | 完成 |
| `docs/training_env_usage.md` | 10.4 KB | `.venv-train` 使用说明：进环境、四类任务命令模板、显存实测、本机 6 个坑 | 完成 |
| `docs/face_camera_usage.md` | 10.3 KB | 人脸登记/实时识别（网页 + 命令行）使用与实测边界 | 完成 |
| `docs/fall_camera_usage.md` | 5.1 KB | 跌倒候选验证台说明 + 失败结论记录 | 完成 |
| `scripts/face_overlay.py` | 4.5 KB | 共用：相机打开、视频/图片源（带帧率节流）、中文标签绘制 | 使用中 |
| `scripts/run_face_camera.py` | 9.3 KB | 命令行版：实时窗口、现场登记、图片登记、`--list` | 使用中 |
| `scripts/run_face_web.py` | 15.5 KB | **网页 UI**：MJPEG 实时流、点一下录入、成员管理、暂停、快照 | **当前运行在 http://127.0.0.1:8010/** |
| `scripts/run_fall_web.py` | 21.0 KB | 跌倒候选验证台（姿态 + 公开检测器双后端） | 可用，判定未达标 |
| `scripts/convert_voc_to_yolo.py` | 4.7 KB | VOC XML → YOLO 布局转换器（带跳过计数、不联网、空目录报错） | 已用 1300 张窗数据验证 |
| `perception/face_liveness.py` | 4.6 KB | 活体检测封装（含退化模型自检） | **已停用，UI 不引用** |
| `models/face/minifasnet_v2.onnx` | 1.66 MB | 公开活体模型 | **已停用，UI 不引用** |
| `models/fall/gahyun_fall_yolov8n.pt` | 5.94 MB | 公开 2 类跌倒检测器（Fallen/Standing，3.01M 参数） | 可用但不可靠 |
| `models/fall/manifest.json` | 0.6 KB | 该权重的来源/哈希/许可/范围声明 | 完成 |
| `deliverables/face_recognition/` | 208.7 MB | 人脸识别独立包（含本机已装好的 `.venv`） | 可直接跑 |
| `deliverables/face_recognition_20261102.zip` | 34.4 MB | 同上，**纯净源码包**（15 个条目，不含 venv、不含活体） | 可分发 |
| `.venv-train/` | 6.0 GB | 训练环境 | 使用中 |

## 三、修改的既有文件

| 文件 | 改动 |
|---|---|
| `README.md` | 文档索引新增 4 条（数据集、训练环境、人脸、跌倒） |
| `.gitignore` | 新增 `.venv-train/` |
| `docs/retraining_guide.md` | 第 55 行后加"换机更正"：RTX 3070 8 GB、旧 venv 不可用、batch 可上调 |
| `docs/public_datasets.md` | 换网后复测改写网络表；补 WinSet 结论、DeepDoors2 替代通道；新增 §2.1.1「窗框级数据集核查」 |
| `models/face/manifest.json` | 追加 `minifasnet_v2.onnx` 条目（随功能停用，主仓库保留、打包版已移除） |

---

## 四、按任务线做了什么

### 1. 公开数据集调研（`docs/public_datasets.md`）

- 逐任务给出"有没有、能不能下、许可能不能用"三项结论；
- 实测本机网络：`hf-mirror.com`/`data.csail.mit.edu`/`fenix.ur.edu.pl`/`api.github.com` 可用；`huggingface.co` 直连、`drive.google.com`、Open Images 图片对象 403 不可用；
- **窗户三态：公开数据里不存在**，WinSet（BuildSys'21）虽有开闭状态但只对 4 扇校园外墙窗、3–12 m 远景、且需向作者索取，与家用 0.5–2 m 不符；
- 门：DeepDoors2（3000 张 RGB+D，开/半开/闭各 1000）质量最好，但只有 Google Drive 链接，本机下不了；Kaggle 需 token。
#### 追加核查（晚间）：确实存在"窗"的框级训练集

场景都是建筑外立面：

| 数据集 | 规模 | 许可 | 状态 |
|---|---|---|---|
| `wohaiyo/StreetSceneWindowDetectionDataset`（GitHub） | **1,300 图 / 9,423 框**，1000/200/100 | 未声明 | **已下载（175 MB）+ 转换验证** |
| `rude009/window-detection-in-street-scenes`（Kaggle SSWD） | 187 MB | **CC0** | 需 kaggle 凭证 |
| `recursive69/window-tv-bed-detection`（Kaggle） | 5 MB | **Apache-2.0** | 需 kaggle 凭证；类别 window/tv/bed，**可能是室内**，最贴近需求但很小 |
| `nderalparslan/dwsonder`（Kaggle） | 2.4 GB | CC BY-SA 4.0 | 需 kaggle 凭证 |

外立面 ≠ 室内：透视、反光、遮挡都不同，**只能用于"窗户在哪"的定位，不能用于开闭状态**。

### 2. 训练环境（`docs/training_env_usage.md`）

- 建成并实测：GPU 推理 `yolov8n@640` **33.8 ms/帧**；训练日志纯推理 2.8 ms/图；
- 显存实测：`yolov8n@640` batch 8 = **1.03 GB**、16 = **1.99 GB**、32 = **3.98 GB**，吞吐约 234 img/s；
- 跑通 detect 训练（2 epoch）、classify 训练（1 epoch）、ONNX 导出 + onnxruntime 载入；
- 记录了 6 个本机坑：GitHub 权重下载 ~25 KB/s 且会断、pip 清华源对 ultralytics 403、`download.pytorch.org` 仅 0.59 MB/s（换交大镜像 30 MB/s）、装 ultralytics 会把 opencv 升到 5.x、ONNX 导出缺 onnx、`| Select-Object -First N` 会杀掉训练进程。

### 3. 人脸识别 + 网页 UI（对应 K230 例程）

- 对照 K230 `07.Face/06.2_face_recognition.py`：检测 320×320、5 点 Umeyama 对齐、112×112 特征、余弦比对；
- PC 侧复用现有 YuNet + SFace；新增网页 UI（实时流 + 点一下录入 + 成员管理 + 快照）；
- 实测：摄像头 UGREEN 640×480 采集 19.7 fps；UI 约 **15–30 fps**（取决于是否有脸）；
- 跨照片验证：同一人换图相似度 **0.7005**，判定 `member_candidate`；
- 打包成独立件（opencv+numpy+pillow 三个依赖），并做过"解压到临时目录 → 起服务 → 登记 → 删除"的完整性验证。

### 4. 跌倒候选验证台

- 找到并接入公开 2 类检测器（Fallen/Standing），再叠加姿态线（17 点 + 肩髋向量 + 快速下坠判据 + 持续时间）；
- 实测结论（全部是开发片段，不是准确率）：公开检测器**把办公椅判成 `Standing`、把深度图块判成 `Fallen`**；只用姿态会因 ADL 里的躺下/弯腰误报（ADL 触发次数一度高于跌倒片段）；加下坠判据后两段又都变成 0 次——因为仓库自带的 URFD 片段是 **RGB+深度并排的 640×240 合成画面**，裁半后目标太小。

### 5. 活体检测（已试、已撤）

- 接入 MiniFASNetV2（cv2.dnn，不引额外依赖），做成 UI 开关；
- 排查发现该模型**是坏的**：全黑图 `[0.000/0.008/0.992]`、随机噪声相同、**真人相机抓拍 `[0.000/0.006/0.994]`** —— `live` 概率恒为 0，输出与输入无关；
- 试过三种归一化、BGR/RGB、cv2.dnn 与 onnxruntime、以及 LiteRT 的 tflite 版本，全部无效；
- 先加"退化模型自检"自动禁用，后按你的要求**把活体相关的 UI、接口、打包内容全部移除**，只在文档里保留失败记录。

---

## 五、解决了什么（有实测证据）

1. **工作区从不可用变成可用**（权限修复 + 83 项测试通过）；
2. **训练环境就绪且验证过**：CUDA 可用、能训 detect/classify、能导出 ONNX、显存与吞吐有实测数字；
3. **人脸登记 + 实时识别能在电脑 + USB 摄像头上跑**，并打成可分发件；
4. **K230 素材盘清楚了**：仓库里 9 个 kmodel 全是配角（昆虫/OCR/KWS/眼部分割），真正要用的都在板子 SD 卡上；官方清单里**门窗、电器、烟雾都没有模型**；
5. **两条"看起来能用"的假象被排除**：公开跌倒检测器不可靠、公开活体模型失效——都留下了证据，不会再被当成可用能力；
6. **数据集的真实可得性摸清**：哪些能直连、哪些被墙、哪些根本没公开；
7. **窗户定位有了真实训练集**：1,300 张 / 9,423 框的街景窗检测集已下载验证，并配了 VOC→YOLO 转换器，当场转出 1000/200/100 三份数据（未知类 0、退化框 0），标签画回原图核对过。

## 六、没解决什么

| 未解决项 | 卡点 | 影响 |
|---|---|---|
| **窗户 开/关/不可观察 训练集** | 公开数据里根本没有这类标签 | 第一优先任务无法开训，只能自采约 500 张 |
| 室内窗户框级数据 | 现有窗检测集全是**建筑外立面**；Kaggle 那个 `window/tv/bed` 只有 5 MB 且需 token | 室内"窗户在哪"仍要靠 ADE20K 生成候选或自采 |
| 窗户定位训练 | 数据有了，**还没训** | `work/window_yolo` 可直接开跑，但外立面域不能代表室内 |
| 门三态数据 | DeepDoors2 只在 Google Drive，本机超时；Kaggle 无 token | 门任务拿不到现成数据 |
| Open Images | 图片对象 403 | 只能换通道或放弃 |
| 跌倒判定 | 公开检测器误检椅子；纯姿态在 ADL 上误报；加下坠判据后 320×240 片段全漏 | 只有候选框架，没有可信判定 |
| 活体 | 公开 ONNX/tflite 两个版本都是退化模型 | UI 已移除，功能空缺 |
| 摄像头实人验证 | 多次探测时画面里无人/只有躯干 | 人脸真机识别、跌倒动作、活体都**没有真人实测数据** |
| `.venv-yolo`/`.venv-tools` | 未重建 | 依赖它们的老脚本在本机仍不可用 |
| ADE20K | 未下载（967 MB 可直连） | "窗户定位"预训练这一环尚未开始 |

## 七、本会话得出的关键判断（后续别重复踩）

1. **窗户三态必须自采**，公开数据只能帮"找到窗户在哪"（ADE20K / ZInD / Open Images），给不了开闭状态；
2. **K230 的 kmodel 一律不能上 PC**，但它的模型清单可以用来校端侧路线；`face_liveness_rgb` 与 `yolov5n-falldown` 说明官方怎么做的；
3. **单帧跌倒检测器不可信**（椅子 → Standing），姿态骨架才是稳的那条线，最终要落到时序模型；
4. **一个"能跑"的模型不等于能判断**：活体那个模型全程输出常数也能"成功运行"，必须加退化自检；
5. **摄像头同一时间只能被一个进程占用**，人脸 UI 与跌倒 UI 不能同时开。

## 八、建议的下一步（按优先级）

1. **先用现成的街景窗数据把"窗户定位"训起来**（`work/window_yolo` 已转好，1300 图/9423 框），验证训练与导出链路，但结论只能写成"外立面窗定位"，不能当室内效果；
2. 自采窗户三态数据（约 500 张，开 200 / 关 200 / 不可观察 100 + 无窗背景），按房间分组划分；
3. 下载 ADE20K，用 `windowpane` 掩膜生成**室内**窗户候选框池，把人工从"画框"降到"确认+补漏"；
4. 解决门数据下载（Kaggle token 或作者邮箱），拿不到就自采；
5. 用真实摄像头把跌倒动作跑一遍（站立→坐下→弯腰→躺床→坐地上，再加一次床垫软跌倒），据实调阈值；
6. 若要在 PC 上做活体：采集自己的真人与翻拍样本训二分类；否则把活体留到端侧。

## 九、产物位置速查

```text
E:\hw\soft\robot\
├─ .venv-train\                       训练环境（6.0 GB）
├─ docs\public_datasets.md            数据集清单
├─ docs\training_env_usage.md         训练环境说明
├─ docs\face_camera_usage.md          人脸 UI 说明
├─ docs\fall_camera_usage.md          跌倒验证台说明
├─ scripts\run_face_web.py            人脸网页 UI（当前运行于 :8010）
├─ scripts\run_face_camera.py         人脸命令行
├─ scripts\run_fall_web.py            跌倒验证台
├─ scripts\face_overlay.py            共用绘图/取流
├─ scripts\convert_voc_to_yolo.py     VOC→YOLO 转换器
├─ work\window_yolo\                  街景窗数据已转好（1300 图/9423 框，YOLO 格式）
├─ work\window_ds\                    原始下载（175 MB，VOC）
├─ models\fall\                       跌倒权重 + manifest
├─ models\face\                       人脸权重（+ 停用的活体模型）
└─ deliverables\
   ├─ face_recognition\               可直接运行（含 .venv）
   └─ face_recognition_20261102.zip   分发包（34.4 MB）
```

> 边界：以上所有数字都是**开发机与公开片段上的实测**，不构成家庭场景准确率，也不构成端侧性能承诺。

