# 图像人体模型、困难样例与实验报告（r9）

## 实现与模式

- OpenCV Zoo MediaPipe person detection + pose estimation，ONNX CPU 推理，33 个身体关键点。上游固定 commit `48b10fa505aeb51fbd127fc60a5c660040e823b7`，模型 SHA256 与 Apache-2.0 许可保留在 `models/mediapipe/manifest.json` 和 `third_party/opencv_zoo/`。
- `human_pose` 检测器读取图像，不读 Gazebo 状态；单帧输出 UNCERTAIN，不能认定身份、年龄或跌倒。缺失／损坏权重与运行失败也返回无法确认，不回退为虚拟标签。
- `pose_tracking.py` 提供短时几何关联与持续横卧规则。跟踪 ID 不代表身份；需要连续、不同、时间递增的帧，并配置图像中的地面／休息区域。该模块已做单元测试，尚无真实跌倒视频效果验证，也未接入连续 ROS 视频风险处置。
- Ubuntu ROS 系统 Python 的 OpenCV 4.5.4 保持不动，以免影响 cv_bridge；人体模型通过 `.venv/bin/python`（OpenCV 4.14）独立进程运行。原生推理时间与跨进程总耗时分开记录。
- 控制台“视觉实验”运行公开样例；“场景预设 → 人员观测来源”可选择真实相机模型。虚拟状态模式继续保留。每次请求冻结来源模式，真实图像模式不会切换回虚拟答案。

## 公开样例与失败

用户确认暂无团队真实家庭数据，先用公开样例验证。使用 Google MediaPipe pose.jpg、OpenCV messi5.jpg 与 basketball1.png；URL、文件校验、拍摄批次（按来源图片分组）、人工前景人数参考见 `data/public_samples/manifest.json`。这些图片不作为团队采集数据；背景人群没有完整标注，也没有跌倒或身份标注。

3 张原图，每张生成原图／暗光／过曝／模糊／遮挡 5 种探测图，各运行 3 次，共 45 次预热后调用。派生图并非独立样本。足球原图漏检；篮球原图少检，模糊后漏检。所有失败输出保留，不报告 Precision/Recall 或真实家庭准确率。

两端原生推理（2 线程，不含模型加载与独立进程启动）：Windows P50 98.5 ms、P95 126.2 ms；Ubuntu VM P50 63.7 ms、P95 107.7 ms。样例检出人数影响工作量，负载未严格控制，数值不是硬件性能承诺。

## Gazebo 真实图像模式

任务 `20261031-115505-aede85b5` 完成 10 项检查：窗户与灯具异常，三个简化人偶检查项无法确认，其他虚拟观测正常。人员检查方法为 `opencv_zoo_mediapipe_onnx_cpu`，保留相机 JPEG、`.vision.json` 原始输出及 `.vision.jpg` 标注图。简化人偶未被可靠检出，不能声称已在仿真中完成真实人员识别。

录像 `deliverables/patrol_vision_demo.mp4` 来自实际 ROS 相机与控制台状态采集；传感器源帧率不同，录像使用最新快照。采集约 168 秒，输出 797 帧／5fps，编码约 159 秒；不是严格实时帧率测量，也没有生成机器人运动动画。

## 对照与报告时延

`runs/experiment_summary/summary.json` 对现有固定 Gazebo 窗户记录按主图 SHA256 去重，共 7 组；首次无法确认 3 组，允许复核后 0 组。不是随机对照，也没有独立真实家庭测试集。66 条本地报告写入记录 P50 3.72 ms、P95 15.04 ms；不含网络传输与浏览器绘制。

## 复现

```bash
python scripts/fetch_pose_assets.py --public-samples
python scripts/benchmark_public_pose.py --output runs/public_pose_windows
python -m perception.human_pose_cli --image data/public_samples/mediapipe_pose.jpg --output runs/pose_demo/result.json
python scripts/summarize_experiments.py
# 使用已安装 matplotlib 的工具环境：
python scripts/plot_experiments.py
python -m unittest discover -s tests -v
python scripts/run_all_checks.py
```

Ubuntu 模型实验改用 `.venv/bin/python`。不要在 ROS 系统 Python 中覆盖 cv2 / NumPy。真实家庭准确率、真实跌倒效果和官方计算板部署仍待数据与实物验证。


## 本轮困难导航验证与最终验收

- 全堵：`runs/blocked-path-probe-20261031-120116/probe.json`。回读门口障碍坐标 `2 1 .6` 后实跑，Nav2 状态 6，约 21.2 秒返回不可达，测试障碍已移除。
- 移动障碍：`runs/moving-obstacle-20261031-121202/probe.json`。障碍沿通道横向移动，记录 7 次实际障碍位置反馈与机器人采样；Nav2 约 28.8 秒到达，测试物已移除。单次受控试验不代表实际家庭安全率，未宣称重规划次数或通用最小安全距离。
- 最终 Windows/Ubuntu 各 59 项单元测试、6/6 完整验收通过；前端 8 项回归测试及生产构建通过。
- 探针会实际控制仿真机器人，只可在控制台空闲且世界就绪时串行运行，不得与巡检任务并行。
