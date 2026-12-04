# 真实家庭图像数据规范

当前合成数据只验证软件链路。要得到可用于比赛的视觉能力，需要采集真实门窗和电器图像。

## 建议目录

```text
data/real/
├── manifests/
│   └── window_manifest.json
├── window/
│   ├── capture_001/
│   ├── capture_002/
│   └── capture_003/
├── lamp/
└── door/
```

## 清单格式

```json
{
  "entries": [
    {
      "image": "data/real/window/capture_001/frame_001.jpg",
      "label": "closed",
      "session": "capture_001",
      "target": "window",
      "room": "bedroom",
      "view": "front",
      "lighting": "day",
      "notes": "主观察位"
    }
  ]
}
```

`session`表示一次独立拍摄批次，而不是单张图片。不同房间、日期、光照或设备位置应使用不同批次。

## 采集原则

- 每种状态覆盖白天、夜间、背光、局部遮挡和轻微视角变化；
- 主观察位和备用观察位分别采集；
- 保留真实困难样本，不只挑选清晰图片；
- 训练、验证和测试按拍摄批次划分，不能随机拆分相邻视频帧；
- 保留一个完全不参与阈值调整的最终测试批次；
- 记录数据来源、授权、拍摄日期和标注人；
- 不用网络图片冒充团队真实机器人运行结果。

## 按批次划分数据

```powershell
python scripts/split_dataset.py data/real/manifests/window_manifest.json runs/real_window_split
```

输出`train.json`、`val.json`、`test.json`和`summary.json`，并自动检查批次重叠。

## 真实模型评估至少报告

- 各状态Precision、Recall、F1；
- 每次完整巡检的误报次数；
- 无法确认比例；
- 主动复核前后误报变化；
- 推理耗时P50/P95；
- 不同光照和观察位的分组结果；
- 失败案例与改进方法。

不要只报告总体准确率，也不要将训练集结果用于展示。
