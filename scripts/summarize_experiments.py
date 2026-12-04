"""Summarize captured experiments without treating synthetic results as home accuracy."""
from pathlib import Path
import json,hashlib,sys
ROOT=Path(__file__).resolve().parents[1]
def run():
 rows=[];times=[]
 for log in (ROOT/'runs').glob('*/mission/events.jsonl'):
  folder=log.parent.parent
  try:events=[json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()]
  except ValueError:continue
  def load(name):return json.loads((folder/name).read_text(encoding='utf-8')) if (folder/name).exists() else {}
  request=load('request.json');fixture=load('fixture.json')
  for event in events:
   observations=event.get('observations',[])
   if event.get('method')!='gazebo_window_color_geometry_baseline' or not observations:continue
   actual=request.get('preset',fixture).get('window');expected=request.get('policy',{}).get('window','closed')
   if actual not in ('closed','open'):continue
   primary=folder/'camera'/Path(observations[0]['image_path']).name
   if not primary.exists():continue
   rows.append(dict(task_id=folder.name,actual_fixture=actual,inspection_policy=expected,expected_result='NORMAL' if actual==expected else 'ABNORMAL',primary=observations[0]['detection']['state'],after_review=event['status'],views=len(observations),primary_sha256=hashlib.sha256(primary.read_bytes()).hexdigest()))
  metric=folder/'mission/report_metrics.jsonl'
  if metric.exists():times.extend(dict(task_id=folder.name,**json.loads(line)) for line in metric.read_text(encoding='utf-8').splitlines())
 rows=list({(r['primary_sha256'],r['inspection_policy']):r for r in rows}.values())
 summary=dict(scope='Offline replay of fixed Gazebo captures, image SHA duplicates removed; not randomized or real-home accuracy',window_cases=rows,cases=len(rows),first_uncertain=sum(r['primary']=='UNCERTAIN' for r in rows),uncertain_after=sum(r['after_review']=='UNCERTAIN' for r in rows),review_resolved=sum(r['primary']=='UNCERTAIN' and r['after_review']!='UNCERTAIN' for r in rows),report_latency_samples=times)
 output=ROOT/'runs/experiment_summary';output.mkdir(exist_ok=True);(output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8');return summary
if __name__=='__main__':print({k:v for k,v in run().items() if k not in ('window_cases','report_latency_samples')})
