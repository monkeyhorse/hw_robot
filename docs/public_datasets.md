# 公开数据集调研（视觉训练用）

2026-11-01。本文件回答一个问题：**这台设备上要开始训练视觉模型，哪些公开数据集真的能拿到、能用来训练、能写进提交材料。**

所有结论都标明"已核实的实测"与"待核实"。没有实测过的下载地址不写成可用；没有任何一条被表述为家庭场景准确率。

## 0. 结论速览

| 任务 | 公开数据够不够 | 首选来源 | 本机能不能直接下 |
|---|---|---|---|
| 窗户 开／闭／不可观察（三态 Detect） | **没有现成公开集**，只有"窗户在哪"的定位数据 | 自采 + ADE20K 定位预训练 | ADE20K 可 |
| 门 开／半开／闭（三态） | 够，且质量好 | DeepDoors2（3000 张，RGB+D） | **否**，仅 Google Drive |
| 灯／电器可见状态（Classify） | 室内没有；只有街景路灯 | 自采为主，路灯集做辅助 | 可 |
| 跌倒／人体动作（Pose+时序） | 够做研发，不够证明家庭准确率 | URFD（可直连整段下载） | 可 |
| 地面障碍／可通行 | 部分够 | ADE20K、SUN RGB-D | 可（Open Images 不可） |
| 烟雾／火焰（已后置） | 够 | D-Fire | 可 |
| 人脸身份 | 不需要数据集 | YuNet＋SFace 预训练权重 | 已有 |

一句话：**公开数据里只有"门"和"跌倒"有真正对口的集。跌倒现在就能下；门要先解开下载渠道；窗户和灯态必须自己拍。** 公开数据可以把"找到窗户"这一步做掉，但不能给出开／闭标签。

## 1. 本机网络实测（决定"能不能下"）

两次探测，`Invoke-WebRequest`：第一次 2026-11-01 21:30–21:50（旧网络），第二次 22:10–22:35（用户更换网络后复测）。

| 主机 | 旧网络 | 现网络 | 影响 |
|---|---|---|---|
| `hf-mirror.com` | 可用 | 可用（实测 3.9 MB/s） | **替代 huggingface.co，HF 数据集都走这里** |
| `huggingface.co` | 超时 | **仍超时** | 必须设 `HF_ENDPOINT`，直连不可用 |
| `data.csail.mit.edu` | 可用 | 可用 | ADE20K 官方 zip 可直下（967 MB） |
| `fenix.ur.edu.pl` | 可用 | 可用 | URFD 官方 70 段可直下 |
| `api.github.com` / `codeload.github.com` | 可用 | 可用 | 可读 README、可下 release |
| `raw.githubusercontent.com` | TLS 失败 | **已恢复** | 可直接取 GitHub 原始文件 |
| `storage.googleapis.com` | TLS 失败 | **已恢复** | 但 Open Images 的**图片对象仍返回 403**，见下 |
| `download.pytorch.org` / `cdn.jsdelivr.net` | 403 / TLS 失败 | **已恢复** | 装 CUDA 版 PyTorch 不再受阻 |
| `drive.google.com` | 超时 | **仍超时** | **DeepDoors2 依然下不了** |
| `www.kaggle.com`（API） | 可用 | 可用 | 只能读元数据；**下载要 kaggle 凭证，本机没有 `~/.kaggle/kaggle.json`** |
| `universe.roboflow.com` | 403 | **仍 403**（Cloudflare） | 脚本访问被拦，浏览器可能能开 |
| `dl.acm.org` | 403 | **仍 403** | 但 WinSet 的 PDF 已从作者主页取到并读完，见 2.1 |
| `modelscope.cn` / `pypi.org` / `arxiv.org` | 可用 | 可用 | 备选镜像与文献 |

两条结论：**（1）换网解决了 GitHub raw、Google 存储、PyTorch 下载；DeepDoors2 和 HuggingFace 直连仍是死路，前者要继续找镜像，后者继续用 hf-mirror。（2）Open Images 到手方式要换——桶的匿名读已不对 HTTP 开放，图片对象 403。**

磁盘：E: 剩 138.7 GB。**`.venv-train` 尚未创建**（按 `docs/retraining_guide.md` 执行）。

**环境注意（22:10 实测）**：`.venv-yolo` 与 `.venv-tools` 都是**在另一台机器上建的**——`pyvenv.cfg` 指向 `D:\Users\11932\miniconda3\python.exe`，本机执行直接报 `No Python at ...`。`docs/retraining_guide.md` 里"现有 `.venv-yolo` 是 CPU 版 PyTorch、保留它跑控制台"这句在这台设备上**不成立**，两个旧环境都需要重建；这不影响新建 `.venv-train`。

仓库里**已经下载过**的公开数据（不要重复下）：

- `data/public_light_states/`：`jackstev/hw1-image-light-sources-on-off`（CC BY 4.0，只有 30 张原始教学照片，其余是合成变体）——量太少，只能当冒烟测试。
- `data/public_samples/`：URFD `fall-01`、`adl-01` 各 1 段（CC BY-NC-SA 4.0）＋ Wikimedia 灯泡开／关各 1 张。

## 2. 逐任务清单

### 2.1 窗户三态（第一优先）

**核实结论：公开数据里没有"室内窗户开／闭／不可观察"的框级或图级标注集。** 搜索了 HF、Kaggle、GitHub、Roboflow 索引与中英文关键词，命中的都是别的东西：

| 命中项 | 实际内容 | 能不能用 |
|---|---|---|
| WinSet（Fan, Tsai, Hsu, Liu, Venkatasubramanian，ACM BuildSys 2021） | 多模态窗户状态集（RGB＋热成像＋深度＋LiDAR＋超声）；dataset A 是**校园 4 扇外墙窗**，距离 3/6/12 m、极角 0°/30°、方位角 0°/30°/60°；dataset B 是多种窗型、1/2/3 m、0° 视角 | 可用于"状态分类"的思路参考，**不做训练**：①论文脚注明确"请向作者索取"，**没有公开下载**；②视角是 7 m 三脚架从室外看 3–12 m 外的窗，和家用机器人 0.5–2 m 室内观察差距太大 |
| 车窗状态检测集（299 张 3 类） | 汽车车窗 | 不可用，域完全不同 |
| WindowPerson-dataset | 5000+ 张"窗边有人"的 YOLO 标注 | 只能做窗户附近的干扰／负样本；完整版需发邮件申请，仓库只有样例 |

**真正能帮上忙的是"窗户定位"，不是"窗户状态"：**

| 数据集 | 规模 | 标注 | 许可 | 本机 | 用途 |
|---|---|---|---|---|---|
| ADE20K（`ADEChallengeData2016`） | 20,210 训练 / 2,000 验证，150 类 | 语义分割掩膜，含 `windowpane`、`door`、`curtain`、`floor` | BSD-3（HF 镜像 `zhoubolei/scene_parse_150` 标注为 BSD-3-Clause） | **可直下，967 MB**；HF 那个仓库只有加载脚本，图片仍从 `data.csail.mit.edu` 取 | 把掩膜取外接框 → 窗户／门定位预训练；真实室内照片 |
| ZInD（Zillow Indoor） | 67,448 张 360° 全景，1,575 套真实住宅 | 窗户／门／洞口 2D 框 + 房间布局 | 仓库 Apache-2.0；**数据本身条款需另行核对** | **不能直下**：`download_data.py` 走 Bridge Data Output 的 API（`api.bridgedataoutput.com`），需要申请 token | 真实住宅窗户／门定位；缺点是全景、空房、非机器人视角 |
| Open Images V7 | ~900 万图，含 `Window`、`Door` 框 | 框 | CC BY 2.0（逐图不同） | **仍不可**：网络恢复后元数据 CSV 能下，但**图片对象 403**（桶不再对它匿名读开放） | 需要换下载通道（官方工具或镜像）才谈得上用；本机暂不纳入 |
| SUN RGB-D | 1 万级室内 RGB-D | 37 类含窗户／门 | 研究用途 | HF 有镜像 `ZHAO11564/SUNRGBD.zip`（未逐个核对内容） | 室内窗户／门定位的补充 |

**做法（不改现有架构）：**
1. 三态标签**只能自采**，继续按 `docs/retraining_guide.md` 的 500 张目标与标注约定。
2. 用 ADE20K 先训一个"窗户／门定位"分支（掩膜→外接框，单类或两类），跑通后再接三态。好处是标注量能减一半：先定位，再对裁剪块做三分类，和现有 Classify 路线一致。
3. ADE20K 的 `windowpane` 掩膜是**关闭状态的窗**为主，绝不能当 `window_open` 的负样本标签用，只能用于"这是窗户"。

### 2.2 门三态（第二优先）

首选 **DeepDoors2**（Ramôa, Lopes, Alexandre, Mogo，*SN Applied Sciences* 2021，开放全文 PMC8082488；前身 icarsc2020）：

| 项目 | 内容 |
|---|---|
| 规模 | 分类子集 3,000 张 RGB + 3,000 张对应深度；检测／分割子集 3,000 张 |
| 类别 | closed 1,000 / open 1,000 / semi-open 1,000 |
| 划分 | train 2,400 / val 300 / test 300（每类各 100） |
| 采集 | RealSense D435，480×640，相机旋转 90°；大学、公共场所、**居民住宅**的门 |
| 许可 | 仓库**没有 LICENSE 文件** → 默认保留所有权利，比赛使用前应联系作者确认 |
| 下载 | GitHub `gasparramoa/DeepDoors2` 给的是 **Google Drive 文件夹链接 → 换网后仍超时，下不了** |
| 换网后核实的替代通道 | ①Dataset Ninja 有 DeepDoors2 页面（标注 6,000 张图 / 6,142 个 door 框 / 约 1 GB，许可标为 "publicly available"），页面可访问，但实际下载通常要注册账号，**未验证能拿到**；②其重标注版 `micheleantonazzi/deep-doors-2-labelled` 也仍指向 Drive；③Kaggle 上有几个 `door-state`／`doors-state` 集（Apache 2.0，188 MB／1.1 GB／1.2 GB），**文件列表接口返回空，无法确认是不是 DeepDoors2 转存**，本机也没有 kaggle 凭证 |

备选：`gasparramoa/DoorDetect-Class-Dataset`（v1，1,206 张：closed 468 / open 588 / semi-open 150，另 240 张分割／检测），同样在 Google Drive。

`micheleantonazzi/deep-doors-2-labelled` 把 DeepDoors2 重新标成"检测 + 框"格式（每张含 RGB、深度、三个状态的框），也有 PyPI 包 `deep-doors-2-labelled`；数据同样走 Drive。

**落地建议：** 门是唯一"公开数据够用"的任务，值得花力气解锁。按成本从低到高：Kaggle 注册拿 token → 试 `doors-state`／`door-state` 三套（Apache 2.0，先下一套小的看目录结构，能对上 open/closed/semi-open 就用）→ Dataset Ninja 注册 → 最后才是邮件问作者或挂代理。拿不到就不硬等，直接自采门数据，门比窗户好标。

类别映射（需在配置里显式写死，不要临时改）：`open → door_open`、`semi-open → door_open`（微开算未关）或单独 `door_ajar`、`closed → door_closed`。**半开到底归哪类必须先定，否则门窗两边口径不一致。**

### 2.3 灯／电器可见状态

| 数据集 | 内容 | 许可 | 本机 | 判断 |
|---|---|---|---|---|
| `ngocleltt/lamp-state-detection`（HF） | 8,428 张 1280×720 街景路灯，`lamp_on`/`lamp_off`/`lamp_occluded`，YOLO TXT + JSON + metadata | CC BY 4.0 | 可（走 hf-mirror） | 三分类结构与项目设想一致，可做**辅助预训练**；域是街景，不是室内 |
| `jackstev/hw1-image-light-sources-on-off` | 30 张原始教学照 + 合成变体 | CC BY 4.0 | 已下载 | 只够冒烟测试 |

室内灯具、电视屏幕、电器指示灯的开／关：**没有公开集**。这条必须自采，且必须同灯具开关配对、覆盖不同环境光，否则模型只会学"房间整体亮暗"。

### 2.4 跌倒与人体动作

| 数据集 | 规模 | 许可 | 本机 | 说明 |
|---|---|---|---|---|
| **URFD**（Kwolek & Kepski） | 70 段：30 跌倒 + 40 ADL，双机位 RGB+深度，640×480 | CC BY-NC-SA 4.0，需引用 | **可直连整段下载**（`fenix.ur.edu.pl/~mkepski/ds/data/fall-01-cam0.mp4` 这一形式） | 最稳的起点；本仓库已有 2 段 |
| Multiple Cameras Fall Dataset | 24 场景 × 8 机位，Kaggle 镜像 3.79 GB | Kaggle 标 "Other" | 需 kaggle 凭证 | 多视角复核用 |
| `unidpro/fall-detection`（Kaggle） | 1,047 段 1920×1080/30fps，284 MB | **CC BY-NC-ND 4.0** | 需 kaggle 凭证 | ND 禁止衍生作品，**训练用途有风险，建议只做评测或不用** |
| Le2i Fall Detection | 191 段，办公室／客厅／咖啡厅 | 各镜像不一致 | 无稳定官方站 | 用前必须逐段核来源与许可 |
| Toyota Smarthome | 约 1.6 万段老人日常活动视频 | 需申请 | — | 老人 ADL 负样本的最佳来源 |
| NTU RGB+D 120 | 12 万级样本、120 类，含 `falling down`、`sitting down` | 需申请 | HF 有多个非官方镜像，许可待核 | 只做动作先验，不当家庭跌倒证明 |

关键：**负样本比正样本重要**。必须含站立、坐下、弯腰、蹲下、床上休息、地面躺卧（有人在收拾东西）。只拿"躺着的人"训模型，一定误报。

### 2.5 地面障碍与可通行

- **ADE20K**：`floor`、`cabinet`、`chair`、`table`、`box` 等掩膜，本机可下 → 可做地面／障碍语义分割的初始化。
- **SUN RGB-D**：HF 镜像 `ZHAO11564/SUNRGBD.zip`；室内场景，含窗户／门类别。
- **Open Images**：鞋、玩具、箱子、瓶子等框标注齐全，但图片被墙，暂不纳入。
- Kaggle 上的室内可通行性小集（`manarhosney/bnu-indoor-traversability-dataset` 49 MB、`sukai3316/indoor-obstacle-avoidance-dataset` 3.6 GB）**未核实质量**，不建议作为主线。

边界不变：物体框／掩膜 ≠ 可安全通过。仍要深度、标定、底盘尺寸与安全余量。

### 2.6 烟雾／火焰（已后置，先记着）

- **D-Fire**（GitHub `gaiasd/DFireDataset`）：21,000+ 张，fire 14,692 框 / smoke 11,865 框，含 9,838 张无目标图（天然负样本）。本机 GitHub 可访问。
- 中文汇总清单：`yuanjun0416/flames-and-smoke-datasets`。
- HF 备选：`UniDataPro/fire-and-smoke-dataset`、`keremberke/smoke-object-detection`（许可逐个核）。

普通 RGB 相机不能检测不可见燃气泄漏，这一点不因数据集而改变。

### 2.7 人脸身份

不需要训练数据集。继续 YuNet＋SFace 预训练权重（`models/face/`），只做本地授权库登记与阈值标定，并如实保留"无活体检测"的限制。

## 3. 许可与合规

| 许可 | 能训练吗 | 能放进提交材料吗 | 备注 |
|---|---|---|---|
| CC BY 4.0 / BSD / Apache-2.0 | 可以 | 可以，需署名 | ADE20K、路灯集属此列 |
| CC BY-NC-SA 4.0 | 争议（非商用＋相同方式共享） | 演示可以，需署名 | URFD。最稳是只用于研发与评测，不宣称商用 |
| CC BY-NC-ND 4.0 | **不建议**（ND 禁止衍生） | 仅原样展示 | 1047 段跌倒集 |
| 无 LICENSE 文件 | 默认保留所有权利 | 需作者书面同意 | DeepDoors2 / DoorDetect |
| 逐图不同（Open Images） | 需逐图核查 | 需逐图核查 | 本机也下不了 |

比赛提交材料里要能写清：数据来源 URL、许可、是否改写、训练／验证／测试划分方式。**公开集训出来的指标只能写成"公开集上的结果"，不能写成家庭准确率。**

## 4. 建议执行顺序

1. **环境**：按 `docs/retraining_guide.md` 建 `.venv-train`，实测 `torch.cuda.is_available()` 为 True 再往下。
2. **定位预训练**（今天就能做）：下 ADE20K → 抽 `windowpane`/`door` 掩膜→外接框 → 训一个定位分支，验证"能不能在真实室内照片里框到窗户"。这一步只用公开数据，结果可以如实报告为公开集指标。
3. **窗户三态**：自采 500 张（开 200 / 关 200 / 不可观察 100 + 无窗背景），按 `configs/window_state_train.yaml` 训练。
4. **门三态**：先解决 DeepDoors2 下载；拿不到就自采，门比窗好标。
5. **灯态**：自采同灯具开关配对；路灯集只做分类骨干的预热，并说明域差异。
6. **跌倒时序**：URFD 整段下载先跑通现有规则／时序模块，再补自录负样本。

## 5. 可直接执行的命令

```powershell
# 走镜像（本机 huggingface.co 直连超时）；之后所有 hf/huggingface-cli 都生效
$env:HF_ENDPOINT = "https://hf-mirror.com"

# ADE20K 官方 zip（967 MB，已实测 HTTP 200）
New-Item -ItemType Directory -Force data\public | Out-Null
Invoke-WebRequest -Uri 'http://data.csail.mit.edu/places/ADEchallenge/ADEChallengeData2016.zip' `
  -OutFile 'data\public\ADEChallengeData2016.zip'

# 路灯三态集（HF 镜像，8428 张，CC BY 4.0）
#   先装 huggingface_hub，再：
#   hf download ngocleltt/lamp-state-detection --repo-type dataset --local-dir data\public\lamp_state

# URFD 整段（30 跌倒 + 40 ADL，两机位；CC BY-NC-SA 4.0，需引用）
#   https://fenix.ur.edu.pl/~mkepski/ds/uf.html 页面上的 .mp4 链接可直接下载

# Kaggle（元数据可匿名读，下载要 token）：把 kaggle.json 放到 %USERPROFILE%\.kaggle\
#   然后 python -m pip install kaggle
#   kaggle datasets download -d harshkumar18999/doors-state -p data/public/doors_state
```

## 6. 待核实（不要当成已可用）

1. **DeepDoors2 能不能真下到**：Kaggle 三套 `door-state` 是否为它（或同源同标签）的转存；Dataset Ninja 的下载是否需要付费；作者许可。这是门任务唯一的卡点。
2. **Roboflow Universe** 上的窗户／门社区集：脚本访问被 Cloudflare 403，浏览器可能可用；每个集的许可与标注质量都要自己看，不能默认是 CC BY。
3. **Open Images 的新下载通道**：图片对象 403 之后，官方 `gsutil`／fiftyone 是否还能取；`nlphuji/open_images_dataset_v7` 的 7 GB `images_openImages_miap.zip` 是子集，能否当 `Window`/`Door` 定位数据用。
4. **ZInD** 数据本身的使用条款，以及 Bridge Data Output token 的申请难度。
5. **Le2i** 的官方原始来源。
6. Kaggle 上的室内障碍小集是否真的可用。

已核实、不需要再查的：WinSet（见 2.1，无公开下载且视角不匹配）、HuggingFace 直连（走 hf-mirror 即可）、URFD（可直连）、ADE20K（可直连）。

## 7. 不要做的事

- 不要把 ADE20K 的 `windowpane` 当"关窗"标签训三态模型——它只说明"这是窗户"。
- 不要把街景路灯的开／灭结果说成室内灯态能力。
- 不要把 URFD／1047 段视频上的表现写成家庭跌倒准确率。
- 不要混用"半开"归属：门和窗的两套规则必须显式写进配置。
- 不要用 Open Images 的 `Window` 框去证明"窗户没关"——框只代表窗户存在。
- 不要在许可未确认（DeepDoors2、Le2i）时把对应数据写进提交材料的"已使用数据"里。
