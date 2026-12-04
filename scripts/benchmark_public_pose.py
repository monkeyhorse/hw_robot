"""Public-sample model smoke/stress test, never a home-accuracy benchmark."""
from pathlib import Path
import argparse,json,hashlib,time,platform,html,sys
from datetime import datetime
import cv2,numpy as np
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from perception.human_pose import HumanPoseEngine,annotate
from perception.base import read_image


def transform(image,name):
    if name=='original':return image.copy()
    if name=='dark':return np.clip(image.astype(float)*.35,0,255).astype(np.uint8)
    if name=='bright':return np.clip(image.astype(float)*1.7,0,255).astype(np.uint8)
    if name=='blur':return cv2.GaussianBlur(image,(19,19),7)
    if name=='occluded':
        result=image.copy();h,w=image.shape[:2];result[int(h*.25):int(h*.7),int(w*.35):int(w*.65)]=100;return result
    raise ValueError(name)


def run(output,repeats=3):
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    cv2.setNumThreads(2);manifest=json.loads((ROOT/'data/public_samples/manifest.json').read_text(encoding='utf-8'))
    start=time.perf_counter();engine=HumanPoseEngine();load_ms=(time.perf_counter()-start)*1000
    engine.infer(read_image(ROOT/manifest['entries'][0]['image'])) # excluded warm-up
    rows=[]
    for entry in manifest['entries']:
        source=ROOT/entry['image'];image=read_image(source)
        if hashlib.sha256(source.read_bytes()).hexdigest()!=entry['sha256']:raise ValueError('Sample checksum mismatch')
        for variant in ('original','dark','bright','blur','occluded'):
            stem=entry['id']+'-'+variant;frame=transform(image,variant);timings=[];record=None;error=None
            try:
                for _ in range(repeats):
                    record=engine.infer(frame);timings.append(record['elapsed_ms'])
            except Exception as exc:error=str(exc)
            cv2.imwrite(str(output/(stem+'-input.png')),frame)
            if record is not None:cv2.imwrite(str(output/(stem+'-overlay.jpg')),annotate(frame,record))
            row=dict(id=stem,source=entry['source'],session=entry['session'],variant=variant,
                     foreground_count_reference=entry['expected_foreground_people'],people=len(record['people']) if record else None,
                     poses=sum(bool(p['landmarks']) for p in record['people']) if record else None,
                     raw_ms=timings,p50_ms=float(np.median(timings)) if timings else None,p95_ms=float(np.percentile(timings,95)) if timings else None,
                     model_output=record,error=error,scope='Public image stress probe; derived variants share the same source session; not independent home accuracy')
            (output/(stem+'.json')).write_text(json.dumps(row,ensure_ascii=False,indent=2),encoding='utf-8');rows.append(row)
    summary=dict(created_at=datetime.now().astimezone().isoformat(),platform=platform.platform(),cpu=platform.processor(),opencv=cv2.__version__,threads=2,
                 load_ms=round(load_ms,3),model_hashes=engine.model_hashes,repeats=repeats,source_images=len(manifest['entries']),variants=len(rows),
                 scope='Public smoke/stress test only. Counts are diagnostic; background crowds are not fully annotated. No precision/recall or real-home accuracy is claimed.',rows=rows)
    (output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    cards=[]
    for row in rows:
        cards.append(f'<section><h2>{html.escape(row["id"])}</h2><p>检出人数 {row["people"]} · 姿态 {row["poses"]} · 推理 P50 {row["p50_ms"]} ms</p><img width="600" src="{row["id"]}-overlay.jpg"><p><a href="{row["id"]}.json">原始模型输出与耗时</a> · <a href="{html.escape(row["source"],quote=True)}">公开原图来源</a></p></section>')
    page='<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>公开样例视觉验证</title><style>body{font:17px/1.7 system-ui;max-width:1050px;margin:auto;padding:30px;background:#f2f6f3}section{background:white;padding:20px;margin:20px 0}img{max-width:100%}</style><h1>人体检测与姿态模型：公开样例验证</h1><p>真实 ONNX 图像推理；3 张公开图片及其派生干扰图。不能据此报告真实家庭准确率，也不能由单帧姿态认定跌倒、身份或年龄。</p><a href="summary.json">设备、模型校验与完整结果</a>'+''.join(cards)+'</html>'
    (output/'report.html').write_text(page,encoding='utf-8')
    print(json.dumps({k:summary[k] for k in ['platform','load_ms','source_images','variants']},ensure_ascii=False))
    for row in rows:print(row['id'],row['people'],row['poses'],round(row['p50_ms'] or 0,1),row['error'])
    return summary

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=ROOT/'runs/public_pose_windows');parser.add_argument('--repeats',type=int,default=3);args=parser.parse_args()
    if not 1<=args.repeats<=20:parser.error('repeats must be 1..20')
    run(args.output,args.repeats)
