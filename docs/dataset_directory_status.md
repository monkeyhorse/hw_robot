# 数据集目录与整理状态说明

核对日期：**2026-11-17**。工程根目录：`E:\hw\soft\robot`。

**2026-11-18更新：已另建规范化分组副本** [training_v1_20261117](E:/hw/soft/robot/data/curated/training_v1_20261117)，原`data/public`目录不变。窗train/val/test=1200/257/257；门=2497/535/535；室内火烟=1143/245/245，另隔离4张。32张EXIF修复、641行多边形转框、配置和分组重划分已完成；阈值内跨集合候选复验为0，全量语义复标仍待审。训练使用新副本的`data.yaml`。详见[规范化记录](training_data_normalization.md)及[新叠加预览](E:/hw/soft/robot/runs/dataset_annotation_review/training_v1.html)。下表继续说明原始/旧筛选目录。

本文件区分原始下载数据、拆分类别副本、剔除后当前数据及可恢复备份。数量和大小均为当前磁盘快照；文件夹大小含标签、README与清单，采用MiB（1 MiB=1024²字节），不等于仅图片大小。图片数量可能含增强/衍生版本，不代表独立拍摄或物理对象数量。本文不修改数据、不训练模型。

## 1. 门窗数据：现在应该打开哪个目录

| 名称 | 当前状态 | 图片总数 | train / valid / test | 大小 |
|---|---|---:|---|---:|
| [原始门窗四类数据](<E:/hw/soft/robot/data/public/window_door_candidates/Window Door Status Detection.v2i.yolov8>) | 下载解压原件；本次拆分/清理未修改 | 7601 | 6651 / 634 / 316 | 196.10 MiB |
| [门二类数据](E:/hw/soft/robot/data/public/door_status_2class) | 用户删图后，已同步移出351份孤立标签；未另做视觉筛选 | **3567** | **2976 / 368 / 223** | **72.43 MiB** |
| [窗二类数据（当前）](E:/hw/soft/robot/data/public/window_status_2class) | 经用户删图、孤立标签同步、明显外立面及圆形/椭圆形窗户剔除 | **1714** | **1552 / 124 / 38** | **51.24 MiB** |
| [窗户移出文件备份](E:/hw/soft/robot/data/quarantine/window_cleanup_20261116) | 非训练数据；包含被移出的图像/标签和清理记录 | 985张外立面图 | 保留原相对路径 | 41.19 MiB |

**接下来人工筛选：门去 `door_status_2class`，窗去 `window_status_2class`。** 原始四类目录留作溯源和恢复，不在原件上继续筛图。拆分目录中有数据不等于已可直接开始正式训练，尚有下述质量问题待处理。

### 类别与文件对应

| 数据 | 类别编号 |
|---|---|
| 原始四类 | 0=door_closed，1=door_open，2=window_closed，3=window_open |
| 门二类 | 0=door_closed（门关），1=door_open（门开） |
| 窗二类 | 0=window_closed（窗关），1=window_open（窗开） |

两个拆分数据集均采用如下结构；保留原图片名，图片和标签的stem完全相同：

```text
数据集根目录/
  data.yaml
  README.md
  split_manifest.json
  README.dataset.txt
  README.roboflow.txt
  train/images/xxx.jpg
  train/labels/xxx.txt
  valid/images/...
  valid/labels/...
  test/images/...
  test/labels/...
```

文件名不表示开关类别，实际类别在标签中。此次核对原始四类、门二类和当前窗二类的图片/标签均一一配对，没有孤立标签或缺失标签。

## 2. 窗数据清理前后变化

门数据最新变化（2026-11-17）：初次拆分3918张（3317/368/233），用户手动删除351张后，剩3567张（2976/368/223）。本轮仅移出train的341份、test的10份孤立标签，没有进一步删图或改标。当前门对象数：train关1683/开1305，valid关183/开185，test关93/开130；仍有256行多边形标注未转换。图片与标签一一配对，保留文件及备份哈希验证通过，原划分和其他质量问题仍保留。

| 时间/阶段 | train图片 | valid图片 | test图片 | 图片总数 | 状态说明 |
|---|---:|---:|---:|---:|---|
| 2026-11-16 初次拆分 | 3334 | 266 | 83 | 3683 | 只筛选窗类别并重编号，未清洗 |
| 用户手动删除后、标签清理前 | 2446 | 266 | 58 | 2770 | 图片已少913张，标签仍有3683份 |
| 同步孤立标签之后 | 2446 | 266 | 58 | 2770 | 移出train的888份、test的25份孤立标签；图片数量不变 |
| 移除明显外立面后 | 1618 | 127 | 40 | 1785 | 再移出828 / 139 / 18张图及配对标签，合计985对 |
| 2026-11-17 移除圆形/椭圆形窗户后（当前） | **1552** | **124** | **38** | **1714** | 再移出66 / 3 / 2张图及配对标签，合计71对；拱顶矩形窗保留 |

算式：**3683 − 用户删除913张 − 外立面985张 − 圆形/椭圆形窗71张 = 1714张**。孤立标签913份是对已删图片的同步，不能在图片数量里重复扣减。

初次拆分大小约121.35 MiB、外立面清理后约53.57 MiB均为历史值；当前窗目录约51.24 MiB，后续以当前目录和本表为准。

### 当前标签统计

以下是标签对象数量，不是图片数量；一张图片可包含多个窗户。

| 划分 | 图片/标签对 | window_closed对象 | window_open对象 | 多边形标注行 |
|---|---:|---:|---:|---:|
| train | 1552 | 1019 | 688 | 374 |
| valid | 124 | 74 | 60 | 5 |
| test | 38 | 28 | 16 | 6 |
| 合计 | 1714 | 1121 | 764 | 385 |

### 已处理与仍未处理

- 已处理：用户删图留下的标签、人工确认的明显外立面、圆形/椭圆形窗户、对应图/标配对、当前manifest/README数量同步。
- 保留：室内向外观察、窗外能看到对面楼房的图片，以及视角不明确的样本。商品图、渲染图和其他不适合家庭使用的图片未在本轮全部筛除。
- 视觉检查范围：按来源文件名预览870组，再逐图展开993个候选版本；985张被移出。来源名归组只用于预览，不证明同一物理对象或划分无泄漏。
- 尚未处理：完整状态复标、全部漏标审查、近重复/同窗同房间泄漏、独立真实室内测试集、多边形统一成Detect框。
- 圆窗筛选：预览当前529个来源名组，逐图展开确认71个候选（含增强版本），移出全部71对；保留拱顶但主体矩形的窗户。原件未改，保留图/标哈希及移出备份哈希均校验通过。
- 原train/valid/test划分保留，未重新分组。当前test仅38张，不能据此声称家庭泛化可靠；旧模型的评估数字也不能直接转用于新数据集。

## 3. 可恢复备份与操作清单

门孤立标签备份：[data/quarantine/door_label_cleanup_20261117](E:/hw/soft/robot/data/quarantine/door_label_cleanup_20261117)。`orphan_label/`包含351份标签，保留原划分与文件名；`operations.json`记录原路径、原因、备份路径和SHA256；`summary.json`记录当前统计，`before-*`保存本轮清理前的README及manifest。用户手动删掉的图片不在此备份内；恢复标签前先从原始四类数据按清单找回对应图片，检查同名冲突。备份不加入训练路径。

本轮圆窗备份：[data/quarantine/window_round_cleanup_20261117](E:/hw/soft/robot/data/quarantine/window_round_cleanup_20261117)。`round_image/`及`round_label/`分别包含71张图和71份标签，保留原相对路径；`operations.json`记录逐文件路径、原因和SHA256，`summary.json`记录计数与验证结果，`before-*`保存本轮清理前的README和manifest。与下列先前备份分别保存，不加入训练路径。

备份位置：[data/quarantine/window_cleanup_20261116](E:/hw/soft/robot/data/quarantine/window_cleanup_20261116)。**不把quarantine加入训练路径。**

| 内容 | 目录/文件 | 用途 |
|---|---|---|
| 用户删图对应的913份孤立标签 | `orphan_label/` | 保留原划分及名称；恢复前应先找回对应图片，不能仅恢复标签 |
| 移出的985张外立面图 | `exterior_image/` | 按原相对路径恢复或人工复查 |
| 对应985份标签 | `exterior_label/` | 与移出图片配对保存 |
| 逐文件移出清单 | [operations.json](E:/hw/soft/robot/data/quarantine/window_cleanup_20261116/operations.json) | 原路径、理由、备份路径和SHA256 |
| 清理汇总 | [summary.json](E:/hw/soft/robot/data/quarantine/window_cleanup_20261116/summary.json) | 本轮变化和剩余数量 |
| 清理前记录 | `before-split_manifest.json`、`before-README.md` | 初次拆分记录备份，不能误当当前数量 |

用户已手动删除的913张图片并不保存在这份quarantine内；如需找回，可按原清单在未修改的四类原件中查找。同名文件恢复时先检查冲突，不覆盖后续修订。

审核预览和辅助记录位于 `E:\hw\soft\robot\work\window_cleanup_20261116`。这是工作产物，不是训练集；不要只依赖work目录进行恢复。

## 4. 其他公开候选数据

### 家庭室内火烟数据（2026-11-17新增）

**室内初筛副本已分离：** [data/public/home_fire_indoor](E:/hw/soft/robot/data/public/home_fire_indoor)，1637对（train/val/test=832/274/531）。模型辅助全库初筛后，人工查看1797张室内候选缩略图，保留1626张，另抽查其他候选补入11张；真实室内含住宅、商铺等，不是家庭专属。原图/标签哈希一致，原始6500对不动。其余4863张仍在原始目录，可能含漏选室内图，不能全部称作室外。未去泄漏、复标或训练。详见[副本说明](../data/public/home_fire_indoor/README.md)与[叠加预览](E:/hw/soft/robot/runs/dataset_annotation_review/home_fire_indoor.html)。

叠加预览：[Home-fire图片与原始框](E:/hw/soft/robot/runs/dataset_annotation_review/home_fire.html)。已纳入6500张图和7978个框，支持类别/划分/空标签筛选；红框fire（ID 0）、蓝框smoke（ID 1），映射参考外部类别表并抽查12张核对，不代表全量语义审核。原包无类别配置，仍需训练前正式确认。抽查发现室外及玩具屋素材，尚未清洗。详见数据README和`provenance/annotation_preview.json`。

目录：[data/public/home_fire](E:/hw/soft/robot/data/public/home_fire)。已从作者GitHub Release v1.0.0下载原包并解压，保持原始数据状态，未清洗、训练或修改原划分。

| 内容 | 路径 | 数量/大小 | 状态 |
|---|---|---|---|
| 官方原始压缩包 | `archives/train.zip`、`val.zip`、`test.zip` | 合计1,820,933,129字节（约1.82 GB） | 官方文件大小匹配，ZIP CRC通过；已记录本地SHA256，官方未提供摘要 |
| 训练集 | `dataset/train/images`、`dataset/train/labels` | 3900对 | 完整解码、配对、标签格式检查通过 |
| 验证集 | `dataset/val/images`、`dataset/val/labels` | 1300对 | 同上 |
| 测试集 | `dataset/test/images`、`dataset/test/labels` | 1300对 | 同上 |
| 解压数据总量 | `dataset/` | 6500对，1,826,959,197字节（约1.83 GB） | 原始、未筛选；不是团队实拍 |
| 来源、审计与哈希 | `provenance/` | 原介绍、来源表、发布元数据、下载和逐文件清单 | 许可按作者声明CC BY-NC 4.0，需署名、限非商业用途 |

空标签135份（87/33/15）及2组精确重复图保留原状；未发现跨划分的字节完全相同图像，不代表不存在近重复/视频来源泄漏。三个原包未附类别名称配置，已观察到ID 0/1，语义映射仍需训练前确认。框位置、类别正确性、漏标及家庭适用性尚未人工审核。使用说明见[数据目录README](../data/public/home_fire/README.md)，详细统计见其`provenance/audit_summary.json`。原包和解压数据合计约3.65 GB，注意与本文件其他表的MiB单位区分。

### 门窗候选原件

以下均位于[门窗候选原件根目录](E:/hw/soft/robot/data/public/window_door_candidates)。各项可能含原包与解压副本，不能直接相加当作独立训练样本。四类原件已在第1节列出，不重复计为另一个数据集。

| 目录/名称 | 当前内容与数量 | 大小 | 使用状态 |
|---|---|---:|---|
| `door_windows detection.v1i.yolov8` | 3789张；train/valid/test=3357/277/155，配对检查通过 | 85.69 MiB | 另一套混合候选原件；不是拆分后的门二类数据，不可直接与四类集拼接 |
| `indoor_window_detection_swf` | 3个Parquet分片；磁盘无独立JPG/PNG不代表里面没有图像 | 688.16 MiB | 发布者标注train2632/test658；含分割信息，尚未逐条完成图像/标签转换审核 |
| `winleak` | 6330个JPG文件，含RGB、热像、掩膜及衍生版本 | 260.43 MiB | 原README记录1266条元数据；6330不是独立窗户数；漏风标签不能直接转开闭 |
| `datacluster_window_images` | 24个JPG文件，另有ZIP等资料 | 1.25 MiB | 小规模候选；需核对来源、许可和标签 |
| `door_windows-detection` | 3个JSON，无图片 | 约1.36 KiB | 访问/下载记录，不是另一个完整训练集 |
| `window-door-status-detection` | 3个JSON，无图片 | 约1.36 KiB | 同上；不要与四类解压目录混淆 |

四类原包 `Window Door Status Detection.v2i.yolov8.zip`（此前统计约199.4 MiB）与另一候选ZIP（约86.9 MiB）也在候选根目录；它们是归档副本，不属于新增样本。本表解压目录大小不包含同级ZIP。

## 5. 其他实验、评估与演示数据

| 目录（均位于工程下） | 当前文件内容 | 大小 | 状态/用途 |
|---|---|---:|---|
| `data/public_light_states` | 3个Parquet＋1份JSON | 15.87 MiB | 公开灯态小样本实验数据；无散图不表示为空，不是正式家庭灯态库 |
| `data/public_samples` | 7张图、4个MP4、1个AVI及来源/日志 | 13.25 MiB | 公共视觉/姿态回放素材，开发使用不能当独立家庭测试 |
| `test_images` | 用户提供8张JPG | 14.19 MiB | 现有开发/示例素材；参与过参考或调试的图不能再当独立测试 |
| `data/demo` | 13张PNG | 2.97 MiB | 软件演示/仿真资产，不作真实家庭训练证明 |
| `data/evaluation` | 24张PNG＋1份JSON | 5.47 MiB | 原软件基线评估数据，不是实拍门窗独立测试集 |
| `data/reference` | 18张PNG | 4.11 MiB | 原参考图像基线资产，不等同训练数据集 |
| `data/sample_images` | 1张PNG | 约2.29 KiB | 示例资产 |

`data/window_state`当前不存在：它只是三态自采训练配置里预留的目录，不能理解为已有完整三态数据集。`models/`存放权重，`runs/`与`work/`多为推理、训练或审计产物，不与原始数据混算。

## 6. 配置选择和后续维护

- 门二类配置：[door_status_2class/data.yaml](E:/hw/soft/robot/data/public/door_status_2class/data.yaml)。
- 窗二类当前配置：[window_status_2class/data.yaml](E:/hw/soft/robot/data/public/window_status_2class/data.yaml)。路径有效不代表已清洗到训练验收标准。
- 原工程 `configs/window_door_status.yaml` 仍指向缺少中间`window_door_candidates`层级的旧路径，本轮只记录，不修改训练配置。原始下载包自带data.yaml的路径也应在实际运行前核验。
- `configs/window_state_train.yaml` 是开/关/不可观察三态设计，不能直接套用当前二类或四类标签。
- 再次人工删图后，应重新检查标签配对并更新manifest/数量；不要只修改README数字。图片重命名时标签也要同步。
- 当前所有“剔除后”描述仅指上述窗二类副本。门二类没有执行同一套外立面筛选，原始四类和其他候选原件未随之删除。

相关记录：[训练与历史实验](window_door_training.md)、[室内数据审计与训练方案](indoor_door_window_training_plan_20261102.md)、[原候选资料说明](../data/public/window_door_candidates/README.md)。
