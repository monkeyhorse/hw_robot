# USB 摄像头人脸识别（PC 端，对应 K230 例程）

2026-11-02。用 YuNet 检测 + SFace 特征，复刻 K230 `07.Face / 06.2_face_recognition` 的"先登记、再实时认人"流程。
**本地模板比对 + 可选 RGB 活体，不是门禁结论**：开启活体后能挡下明显的翻拍，但关闭时没有任何活体保护。

## 1. 和 K230 例程的对应

| 环节 | K230 例程 | 本工具 |
|---|---|---|
| 检测 | `face_detection_320.kmodel`，320×320，conf 0.5，nms 0.2 | YuNet，320×320，conf 0.9，nms 0.3 |
| 对齐 | 5 点 Umeyama → 112×112 | SFace `alignCrop`（同样 5 点） |
| 特征 | `face_recognition.kmodel`，112×112 | `sface.onnx`，112×112 |
| 比对 | 余弦，阈值 0.65 | 余弦 ≥ 0.50 且与第二名差 ≥ 0.05 |
| 登记库 | `/data/face_database/<id>/` | `runs/private_vision/face_gallery.json` |

区别：K230 的 `.kmodel` 只能在板端 KPU 跑，PC 用不了；这里用的是同一类算法的 PC 权重，已在 `models/face/`。

## 2. 先确认摄像头被系统认到

```powershell
Get-CimInstance Win32_PnPEntity | Where-Object { $_.PNPClass -eq 'Camera' } | Select-Object Name,Status
```

没有输出 = Windows 根本没看到摄像头，任何代码都打不开。检查：插在 USB 3.0 口、换线、设备管理器里有没有"其他设备/未知设备"、笔记本的相机隐私开关、远程桌面会话会禁用本地摄像头。

设备在但 OpenCV 打不开时，先枚举索引：

```powershell
.\.venv-train\Scripts\python.exe -c "import cv2;[print(i, cv2.VideoCapture(i, cv2.CAP_DSHOW).isOpened()) for i in range(4)]"
```

## 3. 登记一个人

```powershell
# A. 用一张照片（最快；照片里的人脸至少要 60 像素、且不糊）
.\.venv-train\Scripts\python.exe scripts\run_face_camera.py `
  --enroll-from 我的照片.jpg --name 张三 --role adult --consent

# B. 对着摄像头现场登记（默认采 6 秒，自动挑最清晰的一帧）
.\.venv-train\Scripts\python.exe scripts\run_face_camera.py `
  --enroll-camera --name 张三 --role adult --consent
```

- `--role` 只有 `adult / elder / child`，**是人工配置的照护角色**，不从外观推断年龄。
- `--consent` 必须显式加：登记需要本人同意，这是代码里的硬性检查。
- 同一个人最多 10 个模板；登记库上限 30 人；换模型（sha256 变了）旧库会拒绝加载。
- 现场登记会保存一张证据图到 `runs/face_camera/`。

查看已登记：

```powershell
.\.venv-train\Scripts\python.exe scripts\run_face_camera.py --list
```

## 4. 网页 UI：点一下就录入，实时叠框

```powershell
.\.venv-train\Scripts\python.exe scripts\run_face_web.py --source 0 --port 8010
```

浏览器打开 **http://127.0.0.1:8010/**（只监听本机）。

页面左边是实时画面，右边是操作区：

1. 在"登记新成员"里填名字、选照护角色、勾"已获得本人同意"；
2. 人站到镜头前，看到脸被框住后点 **录入当前画面**——服务端会取当前帧，若这一帧不合格会在 4 秒内自动找下一帧，成功则写入登记库并保存证据图；
3. 已登记列表可以随时删除某个成员（删模板，不删照片）；
4. 画面下方实时显示：画面人脸数、当前匹配数、帧数、运行时长；
5. 底部按钮：**暂停识别**（省 CPU）、**存快照**（原图存到 `runs/face_camera/`）。

接口（脚本或调试时可直接调）：

| 方法与路径 | 用途 |
|---|---|
| `GET /stream` | MJPEG 实时流 |
| `GET /api/status` | 帧率、人脸数、匹配数、错误、来源 |
| `GET /api/members` | 已登记成员 |
| `POST /api/enroll` | `{name, role, consent}`，`consent` 必须为 true |
| `DELETE /api/members?id=` | 删除成员 |
| `POST /api/pause` | `{paused: true/false}` |
| `POST /api/snapshot` | 保存当前帧 |

`--source` 除了摄像头索引，也可以给图片或视频路径（`--source work/demo.jpg`），用于在没有摄像头时验证界面。

## 4.5 活体检测（**UI 已移除，仅存实验记录**）

> **2026-11-02 更新**：界面上与活体有关的一切（勾选框、真人/翻拍计数、横幅、标签后缀、`/api/liveness` 接口）都已删除，打包版也不再包含活体模型。下面保留的是这次尝试的失败记录，换模型或改用端侧方案时可以直接参考，不用重复踩坑。

### 为什么禁用

候选模型 `models/face/minifasnet_v2.onnx`（MiniFASNetV2，Silent-Face 系）在这台机器上的实测：

| 输入 | 输出 `[live, print, replay]` |
|---|---|
| 全黑图 | `0.000 / 0.008 / 0.992` |
| 随机噪声 | `0.000 / 0.008 / 0.992` |
| 真人相机抓拍 | `0.000 / 0.006 / 0.994` |
| 照片 | `0.000 / 0.005 / 0.994` |

**空白图和真人脸输出几乎一样**，`live` 概率恒为 0——它根本没在做判断。

排查过的组合（全部无效）：
- 归一化 `x/255`、`(x-127.5)/127.5`、原始 0–255 三档；
- BGR / RGB 通道顺序；
- `cv2.dnn` 与 `onnxruntime` 两种推理后端；
- 另换了 LiteRT 的 tflite 版本（`silentface.tflite`），输出同样几乎恒定。

结论：这两个公开转换版本都是坏的（或与标准预处理不匹配），**不能用来做任何判断**。

### 现在的行为

- 启动时对模型做自检：空白输入与噪声输入的输出分布差异 < 0.05 就判定为"退化模型"，直接禁用；
- 禁用后勾选框置灰，接口返回 409 并说明原因，页面横幅显示「活体：不可用」；
- **不会退回"看起来能用"的假结果。**

### 想真正用上活体，需要

1. 换一个经过验证的模型（自己用 K230 那套 `face_liveness_rgb.kmodel` 在板端跑，PC 端不一定要有）；
2. 或者自己采数据训二分类：真人视频 vs 手机屏/打印照各几十段，用 SFace 之前的裁剪块做输入，一人一下午能标完；
3. 无论如何都要保留自检——模型退化时必须拒绝出结论。
## 5. 命令行实时识别

```powershell
.\.venv-train\Scripts\python.exe scripts\run_face_camera.py --camera 0
```

窗口里：绿框 = 认出登记成员（显示名字和相似度），橙框 = 未登记陌生人，灰框 = 人脸太小/太糊。
按键 `s` 存快照，`q` 或 `ESC` 退出。

无窗口跑一段做验证（会写 JSON 汇总）：

```powershell
.\.venv-train\Scripts\python.exe scripts\run_face_camera.py --camera 0 --headless --max-seconds 15
```

## 6. 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--camera` | 0 | 摄像头索引 |
| `--width/--height` | 640 / 480 | 期望分辨率。本机实测 720p 只能采到 10 fps、480p 约 19.7 fps，所以默认 640×480 |
| `--gallery` | `runs/private_vision/face_gallery.json` | 登记库路径；测试时用单独文件避免污染正式库 |
| `--list` | — | 列出成员 |
| `--enroll-from` | — | 图片登记 |
| `--enroll-camera` | — | 摄像头登记，配合 `--enroll-seconds`（默认 6 秒） |
| `--name/--role/--consent` | — | 登记必填 |
| `--face-index` | 自动选最大 | 图片里有多张脸时指定第几张 |
| `--headless` | 关 | 不开窗口 |
| `--max-frames` / `--max-seconds` | 0（不限） | 自动停止条件 |

网页服务（`run_face_web.py`）另有 `--source`（摄像头索引或图片/视频路径）、`--host`（默认 127.0.0.1）、`--port`（默认 8010）、`--width/--height`、`--gallery`。

## 7. 输出

| 文件 | 内容 |
|---|---|
| `runs/face_camera/live-*.json` | 帧数、FPS、有匹配的帧数、逐帧匹配记录、范围声明 |
| `runs/face_camera/match-*.jpg` | 第一次匹配到成员时的原始帧 |
| `runs/face_camera/enroll-*.jpg` | 现场登记时使用的帧 |
| `runs/private_vision/face_gallery.json` | 登记库（模型 sha256 绑定） |

## 8. 判读与边界（不能越界的地方）

- `similarity` 是余弦相似度，不是准确率，也不是"确认是本人"的概率；
- 匹配失败只说明**身份未确认**，不等于陌生人入侵；
- **活体检测是可选项**：默认关闭；开启后只做 RGB 防翻拍，仍可能被高质量翻拍骗过，也不能证明"本人到场"；
- 人脸太小（短边 < 60 px）或太糊（拉普拉斯方差 < 30）时不算特征，直接判"不可用"，这是有意为之，避免拿垃圾特征去比对；
- 同一人被拒识的常见原因：逆光、侧脸、口罩、分辨率不够。先靠近到 1 米内再试；
- 光照变化会明显影响相似度，正式使用要在实际房间多登记几个角度（同一人最多 10 个模板）。

## 9. 已实测（2026-11-02）

| 测试 | 结果 |
|---|---|
| 图片登记 `data/public_samples/david2.jpg` | 成功，1 个模板 |
| 同图再识别 | `member_candidate`，相似度 1.000（同一张图，必然） |
| **换一张照片** `david1.jpg`（同一个人，放大 1.25×） | `member_candidate`，相似度 **0.7005** |
| 摄像头枚举（插上 UGREEN USB 相机后） | 索引 0 可打开，640×480 |
| 采集帧率 | 640×480 约 **19.7 fps**；1280×720 只有 **10 fps**（USB 带宽限制），因此默认降到 480p |
| 25 秒实时探测（人在画面内） | 494 帧里 **387 帧**检出 1 张人脸，整链路 **19.5 fps** |
| 网页 UI（静态图源） | 页面 200、`/api/status` 正常、MJPEG 流返回 `multipart/x-mixed-replace` |
| 网页 UI 登记 + 匹配 | 用含人脸图片调 `POST /api/enroll` 成功；随后 `status` 显示 `matched=1`；`DELETE /api/members` 生效 |
| 网页 UI（摄像头源） | 服务正常，`source=camera:0`，约 **14.8 fps**（含推理与叠框） |
| 现场登记 | 第一次失败：画面里只有衣服没有脸，150 帧合格人脸 0 帧——工具如实报错，没有造假 |
| 活体模型加载 | MiniFASNetV2 ONNX 经 `cv2.dnn` 载入成功（不依赖 onnxruntime） |
| 照片打分（修正类别顺序后） | 公共样例人脸：`live=0.0003 / print=0.0054 / replay=0.994` → 判为**翻拍(屏幕)**。修正前把 `p[2]`(replay) 当成真人，导致照片显示"真人"——已修 |
| 翻拍拦截分支 | 把阈值临时设到 0.999 强制判翻拍：`matched` 从 1 变 0，`rejected=1`，标注变为"David：翻拍，身份不采信"——**说明身份撤销逻辑生效**（这条是阈值强制触发的分支测试，不是真实翻拍样本的检出率） |

仍有未验证项：**多角度/不同光照下的拒识率与误识率没有测过**，不能给出准确率；登记库目前是空的，需要本人在镜头前完成一次录入。







