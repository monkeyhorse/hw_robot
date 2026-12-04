"""Exercise existing Gazebo HTTP controls; verify actual saved observations, never run ML."""
import argparse,hashlib,html,json,sys,time,urllib.request
from datetime import datetime
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from simulation.acceptance_cases import cases,POINTS
from simulation.risk_fixtures import OPTIONS

def validate_evidence(case,events,request,progress,response=None):
    errors=[]
    if request.get('human_observation')!='virtual':errors.append('Non-virtual detector requested')
    if request.get('preset')!=case['preset'] or request.get('policy')!=case['policy']:errors.append('Frozen settings mismatch')
    if request.get('stop_on_risk')!=case['stop_on_risk']:errors.append('Frozen risk mode mismatch')
    ids=[e['point_id'] for e in events]
    if len(ids)!=len(set(ids)) or set(ids)!=set(case['expected']):errors.append('Missing, extra or duplicate inspection points')
    for event in events:
        point=event['point_id'];observations=event.get('observations',[])
        if event['status']!=case['expected'].get(point):errors.append(point+': unexpected status '+event['status'])
        if not observations:errors.append(point+': no observation');continue
        detection=observations[-1].get('detection') or {}
        if point.startswith('risk_'):
            key=point[5:];sensor=detection.get('metrics',{}).get('sensor_evidence',{})
            if detection.get('method')!='gazebo_virtual_sensor_rules' or sensor.get('source')!='gazebo_model_pose_virtual_sensor':errors.append(point+': missing actual virtual source')
            samples=sensor.get('samples',[])
            if not samples or any(not s.get('valid') or s.get('value')!=case['preset']['extended'][key] for s in samples):errors.append(point+': feedback differs from applied fixture')
            if key=='elder' and (len(samples)<3 or samples[-1]['at']-samples[0]['at']<1.8):errors.append('No elderly persistence evidence')
        else:
            expected_method='gazebo_window_color_geometry_baseline' if point=='living_window' else 'gazebo_lamp_color_geometry_baseline'
            if detection.get('method')!=expected_method:errors.append(point+': unexpected rule source')
    if case.get('review'):
        window=next((e for e in events if e['point_id']=='living_window'),{})
        obs=window.get('observations',[])
        if len(obs)<2 or obs[0]['detection']['state']!='UNCERTAIN' or obs[-1]['view']!='review':errors.append('Window active review not evidenced')
    if progress.get('state')!=case['terminal']:errors.append('Incorrect terminal state')
    if case['terminal']=='HALTED':
        if not response or not response.get('stop_confirmed'):errors.append('Risk stop unconfirmed')
        if not response or set(response.get('pending_points',[]))!=set(POINTS)-set(ids):errors.append('Pending inspection list mismatch')
    return errors

def save_report(output,summary):
    output.mkdir(parents=True,exist_ok=True)
    (output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    rows=[]
    for row in summary['cases']:
        rows.append('<tr><td>'+html.escape(row['id'])+'</td><td>'+('PASS' if row.get('passed') else 'FAIL')+'</td><td>'+html.escape(str(row.get('counts',{})))+'</td><td><a href="'+html.escape(row.get('report_url','#'),quote=True)+'">巡检证据</a></td><td>'+html.escape('; '.join(row.get('errors',[])))+'</td></tr>')
    page='<!doctype html><html lang="zh"><meta charset="utf-8"><title>Gazebo 六类场景验收</title><style>body{font:17px/1.7 system-ui;max-width:1150px;margin:35px auto;padding:20px}td,th{padding:10px;border:1px solid #ddd}table{border-collapse:collapse}</style><h1>Gazebo 六类场景流程验收</h1><p>状态：'+html.escape(summary['status'])+'</p><p>依据用户提供的六类题目背景制定的工程用例；不是官方评分认证。规则／虚拟状态用于仿真流程验证，不代表视觉模型效果。真实图片和电脑摄像头验证属于后续阶段。</p><table><tr><th>案例</th><th>结果</th><th>事件</th><th>原始报告</th><th>问题</th></tr>'+''.join(rows)+'</table><p><a href="summary.json">原始验收记录与状态覆盖</a></p></html>'
    (output/'report.html').write_text(page,encoding='utf-8')

def verify_saved(output):
    summary=json.loads((output/'summary.json').read_text(encoding='utf-8'))
    definitions={c['id']:c for c in cases()}
    for row in summary['cases']:
        folder=output/row['id'];case=definitions[row['id']]
        read=lambda name:json.loads((folder/name).read_text(encoding='utf-8'))
        events=[json.loads(line) for line in (folder/'mission/events.jsonl').read_text(encoding='utf-8').splitlines()]
        response=read('mission/risk_response.json') if case['terminal']=='HALTED' else None
        errors=validate_evidence(case,events,read('request.json'),read('progress.json'),response)
        for image in row['images']:
            if hashlib.sha256((folder/image['file']).read_bytes()).hexdigest()!=image['sha256']:errors.append('Image hash mismatch: '+image['file'])
        row.update(errors=errors,passed=not errors)
    complete={r['id'] for r in summary['cases']}==set(definitions)
    summary['state_coverage']={key:sorted({row['preset']['extended'][key] for row in summary['cases']}) for key in OPTIONS}
    complete=complete and all(set(summary['state_coverage'][key])==set(values) for key,values in OPTIONS.items())
    summary['status']='PASSED_BACKGROUND_WORKFLOW' if complete and all(r['passed'] for r in summary['cases']) else 'FAILED'
    summary['verified_at']=datetime.now().astimezone().isoformat();save_report(output,summary)
    if summary['status']=='FAILED':raise RuntimeError('Saved acceptance evidence verification failed')
    print('Verified',len(summary['cases']),'cases and recorded image hashes')
    return summary

def run(base,output):
    if (output/'summary.json').exists():raise ValueError('Existing audit evidence preserved; select a new --output directory')
    def api(path,body=None):
        data=None if body is None else json.dumps(body).encode()
        request=urllib.request.Request(base+path,data=data,headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(request,timeout=55) as response:return json.load(response)
    def artifact(task,path):
        try:
            with urllib.request.urlopen(base+'/artifacts/'+task+'/'+path,timeout=20) as response:return response.read()
        except Exception as exc:raise RuntimeError('Cannot read '+task+'/'+path+': '+str(exc)) from exc
    state=api('/api/state')
    if state['current'] and state['current']['ended'] is None:raise RuntimeError('Another task is active; audit will not interrupt it')
    if state['world']['state']!='READY':raise RuntimeError('Start Gazebo and wait for READY')
    original=state['preset']['values'];summary=dict(created_at=datetime.now().astimezone().isoformat(),status='RUNNING',scope='Six supplied background scenarios, engineering simulation workflow only; no real-image ML',cases=[])
    save_report(output,summary)
    try:
        for case in cases():
            applied=api('/api/preset',case['preset'])
            if not applied['applied']:raise RuntimeError('Preset not applied')
            task=api('/api/tasks',dict(scenario='global_patrol',policy=case['policy'],preset_revision=applied['revision'],stop_on_risk=case['stop_on_risk'],human_observation='virtual'))['id']
            print('START',case['id'],task,flush=True);deadline=time.monotonic()+480
            while True:
                state=api('/api/state');current=next(t for t in state['tasks'] if t['id']==task)
                if current['ended'] is not None:break
                if time.monotonic()>deadline:
                    api('/api/tasks/'+task+'/cancel',{})
                    raise RuntimeError('Audit-owned task timeout; cancellation requested: '+task)
                time.sleep(1)
            folder=output/case['id'];folder.mkdir(parents=True,exist_ok=True)
            if current['status']!=case['terminal']:
                for name in ('request.json','progress.json','worker.log'):
                    (folder/name).write_bytes(artifact(task,name))
                row=dict(id=case['id'],task_id=task,passed=False,errors=[current.get('error') or 'Unexpected task termination: '+current['status']],preset=case['preset'],report_url=base+'/artifacts/'+task+'/mission/report.html')
                summary['cases'].append(row);save_report(output,summary)
                raise RuntimeError('Case '+case['id']+' failed: '+str(current.get('error')))
            saved={}
            for name in ('request.json','progress.json','mission/events.jsonl','summary.html'):
                data=artifact(task,name);path=folder/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data);saved[name]=data
            events=[json.loads(line) for line in saved['mission/events.jsonl'].decode().splitlines()]
            response=None
            if case['terminal']=='HALTED':
                data=artifact(task,'mission/risk_response.json');(folder/'mission/risk_response.json').write_bytes(data);response=json.loads(data)
            errors=validate_evidence(case,events,json.loads(saved['request.json']),json.loads(saved['progress.json']),response)
            images=[]
            for event in events:
                for obs in event['observations']:
                    name=obs['image_path'].replace('\\','/').split('/')[-1];data=artifact(task,'camera/'+name)
                    target=folder/'camera'/name;target.parent.mkdir(exist_ok=True);target.write_bytes(data)
                    images.append(dict(file='camera/'+name,sha256=hashlib.sha256(data).hexdigest()))
            from collections import Counter
            row=dict(id=case['id'],task_id=task,passed=not errors,errors=errors,counts=dict(Counter(e['status'] for e in events)),expected=case['expected'],preset=case['preset'],images=images,report_url=base+'/artifacts/'+task+'/summary.html')
            summary['cases'].append(row);save_report(output,summary);print('PASS' if not errors else 'FAIL',case['id'],row['counts'],errors,flush=True)
            if errors:raise RuntimeError('Case failed: '+case['id'])
        coverage={key:sorted({row['preset']['extended'][key] for row in summary['cases']}) for key in OPTIONS}
        summary['state_coverage']=coverage
        if any(set(coverage[key])!=set(values) for key,values in OPTIONS.items()):raise RuntimeError('Incomplete fixture state coverage')
        summary['status']='PASSED_BACKGROUND_WORKFLOW'
    except Exception as exc:
        summary['status']='FAILED';summary['error']=str(exc);raise
    finally:
        try:
            state=api('/api/state')
            if not state['current'] or state['current']['ended'] is not None:summary['restored_preset']=api('/api/preset',original)['applied']
            else:summary['restored_preset']=False
        except Exception as exc:summary['restore_error']=str(exc)
        save_report(output,summary)
    return summary

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--base',default='http://192.168.75.128:8000');parser.add_argument('--output',type=Path,default=ROOT/'runs'/('gazebo-scenario-audit-'+time.strftime('%Y%m%d-%H%M%S')));parser.add_argument('--verify-saved',action='store_true');args=parser.parse_args()
    if args.verify_saved:verify_saved(args.output)
    else:run(args.base.rstrip('/'),args.output)
