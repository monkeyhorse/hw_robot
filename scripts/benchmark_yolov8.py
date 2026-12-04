"""Same-input two-profile smoke/stress comparison, not an accuracy benchmark."""
import argparse,hashlib,html,json,platform,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import cv2,numpy as np
from perception.yolov8 import YoloProfileEngine,annotate
from perception.base import read_image
from scripts.benchmark_public_pose import transform

def run(output,repeats=3):
    import onnxruntime
    output=Path(output);output.mkdir(parents=True,exist_ok=True);cv2.setNumThreads(2)
    manifest=json.loads((ROOT/'data/public_samples/manifest.json').read_text(encoding='utf-8'))
    summary=dict(platform=platform.platform(),cpu=platform.processor(),runtime=onnxruntime.__version__,provider='CPUExecutionProvider',threads=2,input_size=640,threshold=.25,repeats=repeats,
                 scope='3 public source images; transformed variants are correlated. Foreground references are not full box/keypoint annotations. No home accuracy, identity or confirmed fall metric.',profiles={})
    for profile in ('edge','enhanced'):
        started=time.perf_counter();engine=YoloProfileEngine(profile);load_ms=(time.perf_counter()-started)*1000
        image=read_image(ROOT/manifest['entries'][0]['image']);engine.infer(image,force=True)
        rows=[];all_ms=[]
        for entry in manifest['entries']:
            source=ROOT/entry['image']
            if hashlib.sha256(source.read_bytes()).hexdigest()!=entry['sha256']:raise ValueError('Public sample checksum mismatch')
            for variant in ('original','dark','bright','blur','occluded'):
                frame=transform(read_image(source),variant);times=[]
                for _ in range(repeats):
                    record=engine.infer(frame,force=True);times.append(record['elapsed_ms'])
                all_ms.extend(times);stem=profile+'-'+entry['id']+'-'+variant
                people=record['channels']['pose']['detections']
                row=dict(id=stem,source=entry['source'],variant=variant,foreground_reference=entry['expected_foreground_people'],people=len(people),
                         visible_keypoints=sum(sum(p[2]>=.5 for p in person['keypoints']) for person in people),raw_ms=times,model_output=record)
                (output/(stem+'.json')).write_text(json.dumps(row,ensure_ascii=False,indent=2),encoding='utf-8')
                cv2.imwrite(str(output/(stem+'.jpg')),annotate(frame,record));rows.append(row)
        # Deterministic timestamp replay exercises real model scheduling; not live video throughput.
        replay=YoloProfileEngine(profile);calls={'detector':0,'pose':0};replay_ms=[]
        for i in range(20):
            record=replay.infer(image,timestamp=i*.05)
            replay_ms.append(record['elapsed_ms'])
            for name in calls:calls[name]+=int(record['channels'][name]['fresh'])
        summary['profiles'][profile]=dict(config=engine.config,load_ms=load_ms,p50_ms=float(np.median(all_ms)),p95_ms=float(np.percentile(all_ms,95)),rows=rows,
            timestamp_replay=dict(input_frames=20,input_spacing_s=.05,scope='Repeated still image with synthetic timestamps, not action validation or measured live FPS',fresh_calls=calls,raw_ms=replay_ms))
    (output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    render_report(output,summary)
    print(json.dumps({p:{k:v for k,v in x.items() if k!='rows'} for p,x in summary['profiles'].items()},ensure_ascii=False,indent=2))
    return summary

def render_report(output,summary):
    cards=[];table=[]
    for profile,stats in summary['profiles'].items():
        table.append(f'<tr><td>{profile}</td><td>{stats["p50_ms"]:.1f}</td><td>{stats["p95_ms"]:.1f}</td><td>{stats["load_ms"]:.1f}</td></tr>')
        for row in stats['rows']:
            stem=row['id'];cards.append(f'<section><h2>{html.escape(stem)}</h2><p>人体 {row["people"]}；可见关键点 {row["visible_keypoints"]}；P50 {np.median(row["raw_ms"]):.1f} ms</p><img src="{stem}.jpg"><p><a href="{stem}.json">原始输出与耗时</a> · <a href="{html.escape(row["source"],quote=True)}">公开原图</a></p></section>')
    page='<!doctype html><html lang="zh"><meta charset="utf-8"><title>YOLOv8 两档实际验证</title><style>body{max-width:1100px;margin:auto;background:#f1f5f4;font:17px/1.6 system-ui;padding:25px}section{background:white;padding:20px;margin:20px 0}td,th{padding:10px;border:1px solid #ccc}img{max-width:100%;max-height:550px}</style><h1>YOLOv8 两档实际验证</h1><p>官方 COCO 检测＋17点姿态权重，真实 ONNX CPU 推理。未训练门窗、电器、烟雾、人脸身份及跌倒；这些状态保持未知。3 张公开图片及派生干扰图不代表真实家庭准确率。</p><p>下表每帧强制运行两个模型，含预处理和后处理；不含冷启动、磁盘、网络和页面渲染。加载另列。低频调度重放仅验证调用次数，并非实测视频 FPS。</p><table><tr><th>方案</th><th>P50 ms</th><th>P95 ms</th><th>加载 ms</th></tr>'+''.join(table)+'</table><a href="summary.json">完整环境、调度重放、模型输出与计时</a>'+''.join(cards)+'</html>'
    (Path(output)/'report.html').write_text(page,encoding='utf-8')

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=ROOT/'runs/yolov8-comparison');parser.add_argument('--repeats',type=int,default=3);parser.add_argument('--render-only',action='store_true');args=parser.parse_args()
    if not 1<=args.repeats<=20:parser.error('repeats must be 1..20')
    if args.render_only:render_report(args.output,json.loads((args.output/'summary.json').read_text(encoding='utf-8')))
    else:run(args.output,args.repeats)
