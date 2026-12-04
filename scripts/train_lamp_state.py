"""Frozen CLIP + ridge head. Original photos only, subject-disjoint fixed splits."""
import argparse,hashlib,html,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
import cv2,numpy as np
from perception.visual_state import VisualStateEngine

def train(output):
    import pyarrow.parquet as pq
    folder=ROOT/'data/public_light_states';manifest=json.loads((folder/'manifest.json').read_text());splits={};subjects={};hashes={}
    engine=VisualStateEngine();output.mkdir(parents=True,exist_ok=True)
    for entry in manifest['files']:
        source=ROOT/entry['file']
        if hashlib.sha256(source.read_bytes()).hexdigest()!=entry['sha256']:raise ValueError('Dataset checksum mismatch')
        rows=[]
        for row in pq.read_table(source).to_pylist():
            if row['is_augmented']:continue
            image_data=row['image']['bytes'];digest=hashlib.sha256(image_data).hexdigest()
            image=cv2.imdecode(np.frombuffer(image_data,np.uint8),cv2.IMREAD_COLOR)
            if image is None:raise ValueError('Invalid dataset image')
            feature=engine.feature(image,[0,0,1,1])[0]
            record=dict(source_id=row['source_id'],subject_id=row['subject_id'],label=row['label_name'],sha256=digest,feature=feature.tolist())
            rows.append(record)
            path=output/'samples'/entry['split']/(row['source_id']+'.png');path.parent.mkdir(parents=True,exist_ok=True);cv2.imwrite(str(path),image)
        split=entry['split'];splits[split]=rows;subjects[split]={r['subject_id'] for r in rows};hashes[split]={r['sha256'] for r in rows}
    for a,b in [('train','validation'),('train','test'),('validation','test')]:
        if subjects[a]&subjects[b] or hashes[a]&hashes[b]:raise ValueError('Subject/image leakage across splits')
    rows=splits['train'];x=np.array([r['feature'] for r in rows]);y=np.array([1. if r['label']=='on' else -1. for r in rows])
    if set(y)!={-1.,1.}:raise ValueError('Both classes required')
    mean=x.mean(0);ym=y.mean();xc=x-mean;regularization=.1
    weights=xc.T@np.linalg.solve(xc@xc.T+regularization*np.eye(len(rows)),y-ym);bias=float(ym-mean@weights)
    head=dict(schema=1,method='frozen_clip_ridge_lamp',encoder_sha256=engine.encoder_sha,weights=weights.tolist(),bias=bias,unknown_margin=.2,regularization=regularization,dataset=manifest['dataset'],dataset_revision=manifest['revision'],training_samples=[{k:v for k,v in r.items() if k!='feature'} for r in rows],scope='Teaching-data visible emission classifier prototype; no actual power or real-home safety accuracy claim')
    model_dir=ROOT/'models/state_heads';model_dir.mkdir(parents=True,exist_ok=True);model=model_dir/'lamp_clip_ridge.json';model.write_text(json.dumps(head,indent=2),encoding='utf-8')
    (model_dir/'manifest.json').write_text(json.dumps({'file':model.name,'sha256':hashlib.sha256(model.read_bytes()).hexdigest(),'encoder_sha256':engine.encoder_sha},indent=2),encoding='utf-8')
    report=dict(dataset=manifest,training_originals=len(rows),synthetic_training_used=0,subject_disjoint=True,hyperparameters_frozen={'lambda':regularization,'unknown_margin':.2},splits={})
    cards=[]
    for split,records in splits.items():
        results=[]
        for row in records:
            score=float(np.array(row['feature'])@weights+bias);label='on' if score>=.2 else 'off' if score<=-.2 else 'unknown'
            result={k:v for k,v in row.items() if k!='feature'}|{'prediction':label,'score':score};results.append(result)
            cards.append(f'<section><h3>{split} · {html.escape(row["source_id"])}</h3><img width="224" src="samples/{split}/{row["source_id"]}.png"><p>标签 {row["label"]} / 输出 {label} / 得分 {score:.3f}</p></section>')
        report['splits'][split]=dict(total=len(results),correct=sum(r['prediction']==r['label'] for r in results),unknown=sum(r['prediction']=='unknown' for r in results),rows=results,subjects=sorted(subjects[split]))
    (output/'metrics.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    table=''.join(f'<tr><td>{name}</td><td>{s["correct"]}/{s["total"]}</td><td>{s["unknown"]}</td></tr>' for name,s in report['splits'].items())
    page='<!doctype html><html lang="zh"><meta charset="utf-8"><title>可见灯态分类原型</title><style>body{font:17px/1.7 system-ui;max-width:1100px;margin:auto;padding:25px}section{display:inline-block;vertical-align:top;width:260px;margin:10px;padding:10px;background:#f2f5f4}td{padding:10px;border:1px solid #ddd}</style><h1>可见灯态分类原型</h1><p>冻结 CLIP＋岭回归分类头；仅使用作者原始照片，排除 320 张合成增强图。按灯具分组，测试不参与拟合或调参。仅 30 张原始图，不能代表家庭准确率或实际电器功率。</p><p>数据作者 jackstev，CC BY 4.0，<a href="https://huggingface.co/datasets/jackstev/hw1-image-light-sources-on-off">来源与限制</a>。</p><table><tr><th>划分</th><th>正确／总数</th><th>未知</th></tr>'+table+'</table><a href="metrics.json">原始指标、样本及来源哈希</a><div>'+''.join(cards)+'</div></html>'
    (output/'report.html').write_text(page,encoding='utf-8')
    print({k:{f:v for f,v in s.items() if f not in ('rows','subjects')} for k,s in report['splits'].items()})
    return report

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=ROOT/'runs/pc-vision/lamp-state-training');args=parser.parse_args();train(args.output)
