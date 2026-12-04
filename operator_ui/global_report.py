"""Operator-level summary; original mission evidence stays unchanged."""
from collections import Counter
import html
import json


def write_global_summary(folder,request):
    events=[json.loads(line) for line in (folder/'mission/events.jsonl').read_text(encoding='utf-8').splitlines()]
    counts=Counter(event['status'] for event in events)
    escape=lambda value:html.escape(str(value))
    names={'NORMAL':'正常','ABNORMAL':'异常','UNCERTAIN':'无法确认','COLLECTED':'仅采集'}
    states={'closed':'关闭','open':'打开','off':'关闭','on':'开启','none':'无','primary':'主视角遮挡'}
    preset=request['preset'];policy=request['policy']
    configuration=''.join(f'<tr><td>{label}</td><td>{states[preset[key]]}</td><td>{states[policy[key]] if key in policy else "不参与状态判定"}</td></tr>' for key,label in [('window','窗户'),('lamp','灯具'),('occlusion','遮挡')])
    if 'extended' in preset:
        from simulation.risk_fixtures import LABELS
        configuration+=''.join(f'<tr><td>{escape(LABELS[k])}</td><td>{escape(v)}</td><td>虚拟观测规则；非视觉识别</td></tr>' for k,v in preset['extended'].items())
    rows=''.join(f'<tr><td>{escape(e["room"])}</td><td>{escape(e["point_id"])}</td><td>{escape(e.get("predicted_label") or "—")}</td><td class="{escape(e["status"])}">{names.get(e["status"],escape(e["status"]))}</td><td>{len(e.get("observations",[]))}</td><td>{escape(e.get("method","未检测"))}</td></tr>' for e in events)
    page='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>全局巡检汇总</title><style>body{font:17px/1.8 system-ui;max-width:1050px;margin:35px auto;padding:20px;background:#f0f5f2;color:#254438}section{background:white;padding:24px;margin:20px 0;border-radius:12px}table{width:100%;border-collapse:collapse}th,td{text-align:left;border-bottom:1px solid #e3ebe4;padding:12px;font-size:14px}.ABNORMAL{color:#b64b31}.NORMAL{color:#258260}.COLLECTED,.UNCERTAIN{color:#9a7c32}a{color:#087b70}</style><h1>全局巡检汇总</h1><p>窗户／灯具使用相机规则；其余场景使用 Gazebo 模型反馈虚拟观测，非视觉识别、非真实传感器。不代表真实家庭识别能力。</p>'''
    response_path=folder/'mission/risk_response.json'
    if response_path.exists():
        response=json.loads(response_path.read_text(encoding='utf-8'))
        pending='、'.join(response['pending_points']) or '无'
        page+=f'<section><h2>因风险停止，等待人工确认</h2><p>{escape(response["reason"])}</p><p>停止调用确认：{escape(response["stop_confirmed"])}；触发点：{escape(response["point_id"])}</p><p>未检查 {len(response["pending_points"])} 项：{escape(pending)}。未检查项不能视为正常。</p><a href="mission/risk_response.json">查看风险处置原始记录</a></section>'
    mode='风险停止模式' if request.get('stop_on_risk',False) else '继续巡检演示模式'
    page+=f'<p>本次模式：{mode}。停止调用确认不等同于物理硬件急停验证。</p>'
    page+=f'<section><strong>观察点 {len(events)} · 正常 {counts["NORMAL"]} · 异常 {counts["ABNORMAL"]} · 无法确认 {counts["UNCERTAIN"]} · 仅采集 {counts["COLLECTED"]}</strong></section>'
    page+=f'<section><h2>开始前已应用的场景设置与判定标准</h2><p>预设版本 {request["revision"]}；下表是控制命令设置，检测器不读取这些实际状态标签。</p><table><tr><th>对象</th><th>已应用设置</th><th>巡检要求</th></tr>{configuration}</table></section>'
    page+=f'<section><h2>逐点结果</h2><table><tr><th>房间</th><th>观察点</th><th>观测判断（来源见原始证据）</th><th>结果</th><th>观察次数</th><th>判断来源</th></tr>{rows}</table><p>“仅采集”表示尚未执行检测，不能视为正常。</p></section>'
    page+='<section><a href="mission/report.html">查看原始图像、主动复核与巡检报告</a> · <a href="request.json">开始时冻结的预设与策略</a></section></html>'
    (folder/'summary.html').write_text(page,encoding='utf-8')
