from __future__ import annotations

import html
import json
import math
import shutil
from collections import Counter
from datetime import datetime
from pathlib import Path

from .event_log import InspectionEvent

_STATUS_LABELS = {
    "CANCELLED": "已取消",
    "IDLE": "等待开始", "NAVIGATING": "正在导航", "OBSERVING": "正在观察",
    "REVIEWING": "正在主动复核", "RECORDING": "正在保存事件",
    "REPORTING": "正在更新报告", "COMPLETED": "巡检完成", "FAILED": "巡检失败", "HALTED": "因风险停止，等待人工确认",
}
_STATE_LABELS = {
    "NORMAL": "正常", "ABNORMAL": "异常", "UNCERTAIN": "无法确认", "COLLECTED": "已采集",
}


def _percentile95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, math.ceil(len(ordered) * 0.95) - 1)]


class HtmlReportGenerator:
    """Generate a self-contained report with perception and navigation evidence."""

    def __init__(self, run_dir: str | Path) -> None:
        self.run_dir = Path(run_dir)
        self.evidence_dir = self.run_dir / "evidence"
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        self.report_path = self.run_dir / "report.html"

    def _map_svg(self, grid: dict, navigation_records: list[dict]) -> str:
        rows = grid.get("rows", [])
        if not rows:
            return ""
        cell = 34
        width, height = len(rows[0]) * cell, len(rows) * cell
        parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">']
        for y, row in enumerate(rows):
            for x, value in enumerate(row):
                color = "#334155" if value == "#" else "#e8eef4"
                parts.append(f'<rect x="{x*cell}" y="{y*cell}" width="{cell}" height="{cell}" fill="{color}" stroke="#b6c2cf"/>')
        colors = ["#2563eb", "#7c3aed", "#059669", "#dc2626"]
        for index, record in enumerate(navigation_records):
            path = record.get("path", [])
            if not path:
                continue
            points = " ".join(f"{x*cell+cell/2},{y*cell+cell/2}" for x, y in path)
            parts.append(f'<polyline points="{points}" fill="none" stroke="{colors[index%len(colors)]}" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>')
            gx, gy = record.get("goal", path[-1])
            parts.append(f'<circle cx="{gx*cell+cell/2}" cy="{gy*cell+cell/2}" r="8" fill="{colors[index%len(colors)]}"/>')
        parts.append("</svg>")
        (self.run_dir / "map.svg").write_text("".join(parts), encoding="utf-8")
        return '<section><h2>实际A*导航轨迹</h2><img class="map" src="map.svg" alt="A* navigation map"></section>'

    def generate(
        self,
        mission_id: str,
        scene_id: str,
        status: str,
        events: list[InspectionEvent],
        navigation_records: list[dict] | None = None,
        report_metrics: list[dict] | None = None,
        grid: dict | None = None,
    ) -> Path:
        navigation_records = navigation_records or []
        report_metrics = report_metrics or []
        latency_by_event = {item["event_id"]: item["latency_ms"] for item in report_metrics}
        cards: list[str] = []
        used_reference_baseline = False
        for event_index, event in enumerate(events, start=1):
            observations = event.observations
            if not observations:
                from reporting.event_log import Observation
                observations = [Observation("primary", event.image_path, event.captured_at, event.image_source, event.robot_pose)]
            observation_html: list[str] = []
            for observation_index, observation in enumerate(observations, start=1):
                source = Path(observation.image_path)
                suffix = source.suffix.lower() or ".png"
                name = f"{event_index:02d}-{observation_index:02d}-{event.point_id}-{observation.view}{suffix}"
                if source.is_file():
                    shutil.copy2(source, self.evidence_dir / name)
                    image_html = f'<a href="evidence/{html.escape(name)}" target="_blank"><img class="evidence" src="evidence/{html.escape(name)}" alt="{html.escape(event.point_id)}"></a>'
                else:
                    image_html = '<span class="bad">图像缺失</span>'
                detection = observation.detection
                if detection:
                    method = detection.get("method", "")
                    used_reference_baseline |= method == "reference_image_baseline"
                    details = html.escape(json.dumps(detection.get("metrics", {}), ensure_ascii=False, indent=2))
                    detection_html = (
                        f'<p><strong>{html.escape(observation.view)}</strong>：'
                        f'{html.escape(_STATE_LABELS.get(detection.get("state", ""), detection.get("state", "")))} / '
                        f'{html.escape(detection.get("predicted_label", ""))} / '
                        f'置信度 {detection.get("confidence", 0):.2f} / '
                        f'{detection.get("processing_ms", 0):.2f} ms</p>'
                        f'<p>{html.escape(detection.get("reason", ""))}</p>'
                        f'<details><summary>检测指标与方法：{html.escape(method)}</summary><pre>{details}</pre></details>'
                    )
                else:
                    detection_html = "<p>仅采集图像，未执行异常检测。</p>"
                observation_html.append(f'<div class="observation">{image_html}<div>{detection_html}</div></div>')
            latency = latency_by_event.get(event.event_id)
            latency_text = f"{latency:.2f} ms" if latency is not None else "待下次报告刷新"
            cards.append(
                f'<section class="event {html.escape(event.status.lower())}">'
                f'<h3>#{event_index} {html.escape(event.room)} / {html.escape(event.point_id)} '
                f'<span class="badge">{html.escape(_STATE_LABELS.get(event.status, event.status))}</span></h3>'
                f'<p>目标：{html.escape(event.target_type)}　事件时间：{html.escape(event.captured_at)}　报告延迟：{latency_text}</p>'
                f'<p>{html.escape(event.note)}</p>{"".join(observation_html)}</section>'
            )

        counts = Counter(event.status for event in events)
        latencies = [float(item["latency_ms"]) for item in report_metrics]
        p95 = _percentile95(latencies)
        replans = sum(int(record.get("replans", 0)) for record in navigation_records)
        navigation_rows = "".join(
            f'<tr><td>{html.escape(str(record.get("point_id", "")))}</td><td>{html.escape(str(record.get("view", "")))}</td>'
            f'<td>{len(record.get("path", []))}</td><td>{record.get("replans", 0)}</td><td>{html.escape(str(record.get("recovery", "")))}</td></tr>'
            for record in navigation_records
        )
        baseline_notice = (
            '<p class="notice">感知使用真实图像计算的参考图像规则基线，不是训练后的神经网络。'
            '所有合成数据指标仅验证软件链路，不能代表真实家庭场景准确率。</p>'
            if used_reference_baseline else
            '<p class="notice">当前仅验证采集与报告链路，尚未执行异常识别。</p>'
        )
        generated_at = datetime.now().astimezone().isoformat(timespec="seconds")
        map_html = self._map_svg(grid, navigation_records) if grid else ""
        document = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="2">
<title>家庭巡检报告 - {html.escape(mission_id)}</title><style>
body{{font-family:Arial,'Microsoft YaHei',sans-serif;margin:0;background:#eef2f6;color:#172033}}main{{max-width:1400px;margin:auto;padding:28px}}
h1{{margin-bottom:6px}}.summary{{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin:20px 0}}
.card,.event,section.map{{background:white;padding:16px;border-radius:12px;box-shadow:0 2px 8px #17203312}}.event{{margin:18px 0}}
.badge{{padding:4px 10px;border-radius:20px;background:#e3ebf5;font-size:14px}}.abnormal{{border-left:6px solid #d92d20}}.normal{{border-left:6px solid #079455}}.uncertain{{border-left:6px solid #dc6803}}
.observation{{display:grid;grid-template-columns:260px 1fr;gap:18px;margin:14px 0;align-items:start}}.evidence{{width:250px;max-height:180px;object-fit:contain;background:#e5e7eb}}
pre{{white-space:pre-wrap;background:#f1f5f9;padding:10px;font-size:12px}}.notice{{background:#fff5d6;padding:14px;border-radius:8px}}
table{{border-collapse:collapse;width:100%;background:white}}th,td{{padding:9px;border-bottom:1px solid #dce3ea;text-align:left}}.map{{max-width:100%;height:auto;background:white}}
.muted{{color:#667085}}.bad{{color:#b42318}}@media(max-width:700px){{.observation{{grid-template-columns:1fr}}}}
</style></head><body><main><h1>家庭安全巡检报告</h1>
<p class="muted">任务 {html.escape(mission_id)}　场景 {html.escape(scene_id)}　状态 {html.escape(_STATUS_LABELS.get(status,status))}　更新 {html.escape(generated_at)}</p>
<div class="summary"><div class="card">巡检点<br><strong>{len(events)}</strong></div><div class="card">正常<br><strong>{counts['NORMAL']}</strong></div>
<div class="card">异常<br><strong>{counts['ABNORMAL']}</strong></div><div class="card">无法确认<br><strong>{counts['UNCERTAIN']}</strong></div>
<div class="card">路径重规划<br><strong>{replans}</strong></div><div class="card">报告P95延迟<br><strong>{f'{p95:.2f} ms' if p95 is not None else '测量中'}</strong></div></div>
{baseline_notice}{map_html}{''.join(cards) if cards else '<p>尚无巡检事件</p>'}
<section><h2>导航记录</h2><table><thead><tr><th>巡检点</th><th>观察位</th><th>路径节点数</th><th>重规划</th><th>恢复说明</th></tr></thead><tbody>{navigation_rows or '<tr><td colspan="5">无网格导航记录</td></tr>'}</tbody></table></section>
<p class="muted">报告由运行日志增量生成；图像、轨迹和检测指标均可追溯。</p></main></body></html>"""
        temporary = self.report_path.with_suffix(".html.tmp")
        temporary.write_text(document, encoding="utf-8")
        temporary.replace(self.report_path)
        return self.report_path
