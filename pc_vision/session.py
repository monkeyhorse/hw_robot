"""Bounded real-input sessions, lossless observations, H264 playback and live reports."""
import hashlib,html,json,math,os,shutil,subprocess,time
from datetime import datetime
from pathlib import Path
import cv2
import numpy as np
from perception.base import read_image
from perception.yolov8 import YoloProfileEngine,annotate

ROOT=Path(__file__).resolve().parents[1]
CAPABILITIES={
 'doors_windows':'指定区域 CLIP 零样本／本地参考开闭候选，需复核及独立验证',
 'appliances':'指定区域可见亮灭／指示状态候选，不代表实际通断电',
 'gas_smoke':'未训练烟雾模型；普通 RGB 相机不能测量燃气浓度',
 'obstacles':'通行区域内物体候选；没有深度和安全间距证明',
 'intrusion':'YuNet＋SFace 本地登记匹配候选；不含活体，未知不等于入侵',
 'vulnerable':'17 点时序／地面及休息区规则，持续地面躺卧候选；角色需手动登记',
}
SCENE_NAMES=dict(zip(CAPABILITIES,('门窗','电器','燃气／烟雾','地面障碍','人员进入','老人／儿童')))

def video_timestamp(index,fps,reported_ms,previous=None):
    value=reported_ms/1000
    if math.isfinite(value) and value>=0 and (previous is None or value>previous):return value,'decoder_pos_msec'
    value=max(index/fps,(previous+1/fps) if previous is not None else 0.)
    return value,'nominal_fps_fallback'

def verify_simulation_gate():
    path=ROOT/'runs/gazebo-scenario-audit-r11-ros-state/summary.json'
    record=json.loads(path.read_text(encoding='utf-8'))
    if record.get('status')!='PASSED_BACKGROUND_WORKFLOW' or len(record.get('cases',[]))!=8 or not all(c['passed'] for c in record['cases']):
        raise RuntimeError('Gazebo workflow acceptance must pass before this PC validation stage')
    return hashlib.sha256(path.read_bytes()).hexdigest()

def atomic_json(path,record):
    tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8');os.replace(tmp,path)

class TimedVideo:
    """Repeat the previous displayed result to preserve source/display elapsed time."""
    def __init__(self,path,width,height,fps=10.):
        import imageio_ffmpeg
        self.fps=fps;self.next_tick=0;self.last_time=None;self.origin=None;self.previous=None;self.count=0;self.shape=(height,width,3)
        self.log=path.with_suffix('.encoder.log').open('wb')
        self.process=subprocess.Popen([imageio_ffmpeg.get_ffmpeg_exe(),'-hide_banner','-loglevel','error','-y','-f','rawvideo','-pix_fmt','bgr24','-s',f'{width}x{height}','-r',str(fps),'-i','pipe:0','-an','-c:v','libx264','-preset','ultrafast','-crf','23','-vf','pad=ceil(iw/2)*2:ceil(ih/2)*2','-pix_fmt','yuv420p','-movflags','+faststart',str(path)],stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=self.log)
    def add(self,frame,timestamp):
        if frame.shape!=self.shape:raise ValueError('Recording frame dimensions changed')
        if not math.isfinite(timestamp) or timestamp<0 or self.last_time is not None and timestamp<self.last_time:raise ValueError('Recording timestamp regressed')
        if self.origin is None:self.origin=timestamp
        relative=timestamp-self.origin
        if self.previous is not None:
            while self.next_tick<relative-1e-9:
                self.process.stdin.write(self.previous.tobytes());self.count+=1;self.next_tick+=1/self.fps
        self.previous=np.ascontiguousarray(frame);self.last_time=timestamp
    def close(self):
        try:
            if self.previous is not None:
                self.process.stdin.write(self.previous.tobytes());self.count+=1
            self.process.stdin.close();code=self.process.wait(timeout=30)
            if code:raise RuntimeError('H264 encoding failed; see recording.encoder.log')
        finally:
            if self.process.poll() is None:self.process.kill();self.process.wait(timeout=5)
            self.log.close()

def write_report(folder,summary):
    esc=lambda v:html.escape(str(v));rows=''.join(f'<tr><td>{esc(SCENE_NAMES[k])}</td><td>{esc(v)}</td></tr>' for k,v in summary.get('capabilities',CAPABILITIES).items())
    cards=''.join(f'<div><a href="frames/{r["index"]:06d}.jpg"><img width="260" src="frames/{r["index"]:06d}.jpg"><br>#{r["index"]} · {r["source_time_s"]:.2f}s · 姿态人框 {r["people"]} / 目标人框 {r.get("detector_people","—")}</a><p><a href="input/{r["index"]:06d}.png">原始观察帧</a></p></div>' for r in summary['recent'])
    video='<video controls width="850" src="recording.mp4"></video><p>录像按源视频时间或摄像头显示时间播放；重复上一结果的帧不代表新推理。逐帧时间见日志。未录制音频。</p>' if summary.get('recording_ready') else '<p>录像完成后可在这里播放。</p>'
    page='<!doctype html><html lang="zh"><meta charset="utf-8"><title>电脑真实视觉验证</title><style>body{font:17px/1.7 system-ui;max-width:1100px;margin:25px auto;padding:20px;background:#f2f5f4}td,th{border:1px solid #ddd;padding:8px}table{border-collapse:collapse}video{max-width:100%}.grid{display:flex;gap:15px;flex-wrap:wrap}.grid a{background:white;padding:10px}</style><h1>电脑真实视觉验证</h1><p>真实图片／视频／摄像头输入，独立于 Gazebo。通用目标＋17 点姿态，不代表所有家庭风险识别已完成。</p><p>状态：'+esc(summary['status'])+' · '+esc(summary['profile'])+' · 已处理 '+str(summary['frames'])+' 帧</p><p>风险结论：UNKNOWN。人员身份、年龄、跌倒与家庭状态均未确认。检出人数是模型输出，不能直接作为风险告警或准确率。</p><p>'+esc(summary.get('error',''))+'</p>'+video+'<p><a href="summary.json">配置、来源哈希与性能</a> · <a href="frames.jsonl">逐帧原始输出</a></p><h2>各场景能力边界</h2><table>'+rows+'</table><h2>最近观察</h2><div class="grid">'+cards+'</div></html>'
    if summary.get('inference_ms'):
        metric=summary['inference_ms'];page=page.replace('<h2>各场景能力边界</h2>',f'<h2>本次电脑性能</h2><p>YOLO 分支 CPU FP32、640 输入，包含首帧、未排除预热；状态分支为 224 输入的量化 CLIP。单帧双模型 P50 {metric["p50"]:.1f} ms／P95 {metric["p95"]:.1f} ms。整段耗时 {summary["elapsed_wall_s"]:.2f} 秒（包含读图、推理、保存与编码，不含浏览器显示）。这些是离线实验，不能直接声称摄像头实时性能。</p><h2>各场景能力边界</h2>')
    if summary.get('source',{}).get('file'):
        page=page.replace('<h2>最近观察</h2>','<p><a href="'+esc(summary['source']['file'])+'">下载本次原始输入文件</a> · 橙色框为通用目标，绿色框／点为姿态输出；两个模型的人框数分别保留。</p><h2>最近观察</h2>')
    if summary.get('latest_findings') is not None:
        module_timing=''
        if summary.get('visual_modules_ms'):
            timings=summary['visual_modules_ms'];module_timing=f'<p>额外人脸／状态／区域模块 P50 {timings["p50"]:.1f} ms，P95 {timings["p95"]:.1f} ms；上述双模型耗时仅指 YOLO 目标与姿态。</p>'
        page=page.replace('风险结论：UNKNOWN。人员身份、年龄、跌倒与家庭状态均未确认。','当前结论：'+esc(summary['risk'])+'。REVIEW 表示存在视觉候选需复核，不是确定危险；UNKNOWN 不能视为安全。人脸匹配不含活体，姿态规则不确认跌倒。')
        page=page.replace('<h2>最近观察</h2>',module_timing+'<h2>视觉模块结果</h2><p>以下包括可见状态候选、人脸候选、姿态轨迹和区域候选。参考样本回放不计独立验证；各模块附错误及来源。</p><pre style="white-space:pre-wrap;overflow-wrap:anywhere">'+esc(json.dumps(summary['latest_findings'],ensure_ascii=False,indent=2))+'</pre><p>累计候选事件 '+str(len(summary.get('alerts',[])))+' 条，原始逐帧依据见 JSONL。</p><h2>最近观察</h2>')
    tmp=folder/'report.tmp';tmp.write_text(page,encoding='utf-8');os.replace(tmp,folder/'report.html')
    atomic_json(folder/'summary.json',summary)

def run_session(source,folder,profile='edge',camera=False,max_frames=60,duration=30.,cancel=None,scene=None):
    if not 1<=max_frames<=1000 or not 0<duration<=600:raise ValueError('Frame limit 1..1000; duration 0..600 seconds')
    from perception.visual_state import validate_scene
    scene=validate_scene(scene or {});gate=verify_simulation_gate();folder=Path(folder)
    if (folder/'summary.json').exists():raise ValueError('Session evidence already exists; choose a new output directory')
    folder.mkdir(parents=True,exist_ok=True);(folder/'frames').mkdir(exist_ok=True);(folder/'input').mkdir(exist_ok=True)
    (folder/'frames.jsonl').touch(exist_ok=False)
    summary=dict(schema=2,status='LOADING',created_at=datetime.now().astimezone().isoformat(),profile=profile,provider='CPUExecutionProvider',capabilities=CAPABILITIES,risk='UNKNOWN',frames=0,recent=[],recording_ready=False,scene=scene,latest_findings=None,alerts=[],
                 source_kind='camera' if camera else 'file',simulation_gate_sha256=gate,max_frames=max_frames,duration_limit_s=duration,video_timing='Source timestamps for file input; display wall time for camera. Previous results repeated between observations; not one inference per encoded frame.',metrics_scope='Frame inference and report file writes measured separately; no browser/network latency or real-home accuracy claim')
    capture=None;writer=None;timings=[];visual_timings=[];started=time.perf_counter();error=None
    write_report(folder,summary)
    try:
        if camera:
            if not isinstance(source,int) or source<0:raise ValueError('Explicit nonnegative camera index required')
            summary['source']={'device_index':source,'scope':'Device timestamps and frame age are not hardware synchronized'}
            capture=cv2.VideoCapture(source)
        else:
            original=Path(source).resolve();suffix=original.suffix.lower()
            if suffix not in ('.jpg','.jpeg','.png','.bmp','.mp4','.avi','.mov','.mkv'):raise ValueError('Unsupported image/video extension')
            saved=folder/('source'+suffix);shutil.copy2(original,saved)
            summary['source']={'filename':original.name,'sha256':hashlib.sha256(saved.read_bytes()).hexdigest(),'bytes':saved.stat().st_size,'file':saved.name}
            if suffix not in ('.jpg','.jpeg','.png','.bmp'):capture=cv2.VideoCapture(str(saved))
        if capture is not None:
            if not capture.isOpened():raise RuntimeError('Cannot open selected video/camera')
            fps=float(capture.get(cv2.CAP_PROP_FPS));fps=fps if math.isfinite(fps) and fps>0 else 10.
            summary['capture_properties']={'reported_fps':fps}
            for key,prop in [('reported_frame_count',cv2.CAP_PROP_FRAME_COUNT),('width',cv2.CAP_PROP_FRAME_WIDTH),('height',cv2.CAP_PROP_FRAME_HEIGHT)]:
                value=float(capture.get(prop));summary['capture_properties'][key]=value if math.isfinite(value) else None
        else:fps=1.
        from perception.scene_vision import SceneVision
        load=time.perf_counter();engine=YoloProfileEngine(profile);visual=SceneVision(scene,summary.get('source',{}).get('sha256'));summary['model_load_ms']=(time.perf_counter()-load)*1000
        wall_start=time.perf_counter();summary.update(status='RUNNING',stop_reason='FRAME_LIMIT');previous_time=None
        with (folder/'frames.jsonl').open('w',encoding='utf-8') as log:
            for index in range(max_frames):
                if cancel and cancel.is_set():summary.update(status='CANCELLED',stop_reason='CANCEL_REQUEST');break
                if camera and time.perf_counter()-wall_start>=duration:summary['stop_reason']='DURATION_LIMIT';break
                if capture is None:
                    if index:summary['stop_reason']='IMAGE_COMPLETE';break
                    frame=read_image(saved);source_time=0.;timestamp_kind='still_image'
                else:
                    ok,frame=capture.read()
                    if not ok:
                        if camera:raise RuntimeError('Camera disconnected or frame acquisition failed')
                        summary['stop_reason']='END_OF_FILE';break
                    if camera:source_time=time.perf_counter()-wall_start;timestamp_kind='capture_return_wall'
                    else:source_time,timestamp_kind=video_timestamp(index,fps,capture.get(cv2.CAP_PROP_POS_MSEC),previous_time)
                previous_time=source_time
                observed_wall=datetime.now().astimezone().isoformat();record=engine.infer(frame,timestamp=source_time,force=True);timings.append(record['elapsed_ms'])
                module_start=time.perf_counter();findings=visual.infer(frame,record,source_time,index);findings['processing_ms']=(time.perf_counter()-module_start)*1000
                visual_timings.append(findings['processing_ms'])
                summary['latest_findings']=findings;summary['risk']=findings['risk']
                for hazard in findings['hazards']:
                    key=(hazard['kind'],hazard.get('name'),hazard.get('label'),hazard.get('track_id'))
                    alert=next((a for a in summary['alerts'] if tuple(a['key'])==key),None)
                    if alert is None:alert=dict(key=list(key),first_frame=index,last_frame=index,observations=0,finding=hazard);summary['alerts'].append(alert)
                    alert.update(last_frame=index,observations=alert['observations']+1)
                if summary['alerts']:summary['risk']='REVIEW'
                canvas=annotate(frame,record);people=len(record['channels']['pose']['detections']);detector_people=sum(obj['label']=='person' for obj in record['channels']['detector']['detections'])
                font=max(.5,min(2.,frame.shape[1]/1500))
                for face_index,face in enumerate(findings['faces']):
                    x,y,x2,y2=map(int,face['box']);cv2.rectangle(canvas,(x,y),(x2,y2),(240,160,60),2)
                    cv2.putText(canvas,f'face {face_index}: {face["identity"]}',(x,max(20,y-5)),cv2.FONT_HERSHEY_SIMPLEX,font,(240,160,60),2)
                for roi_state in findings['states']:
                    if 'rect' in roi_state:
                        x1,y1,x2,y2=roi_state['rect'];h,w=frame.shape[:2];cv2.rectangle(canvas,(int(x1*w),int(y1*h)),(int(x2*w),int(y2*h)),(230,50,180),3);cv2.putText(canvas,str(roi_state.get('candidate','unknown')),(int(x1*w),max(14,int(y1*h)-5)),cv2.FONT_HERSHEY_SIMPLEX,font,(230,50,180),2)
                for region in ('walkway_polygon','floor_polygon','rest_polygon','danger_polygon'):
                    if scene.get(region):
                        h,w=frame.shape[:2];polygon=(np.array(scene[region])*[w,h]).astype(np.int32);cv2.polylines(canvas,[polygon],True,(200,160,20),2)
                cv2.putText(canvas,f'{profile} | #{index} | pose={people} detect={detector_people} | {findings["risk"]}',(8,frame.shape[0]-12),cv2.FONT_HERSHEY_SIMPLEX,.5,(0,0,230),2)
                if not cv2.imwrite(str(folder/'input'/f'{index:06d}.png'),frame):raise RuntimeError('Cannot save input frame')
                if not cv2.imwrite(str(folder/'frames'/f'{index:06d}.jpg'),canvas):raise RuntimeError('Cannot save annotated frame')
                if capture is not None:
                    if writer is None:writer=TimedVideo(folder/'recording.mp4',frame.shape[1],frame.shape[0],min(30.,fps))
                    writer.add(canvas,time.perf_counter()-wall_start if camera else source_time)
                entry=dict(index=index,source_time_s=source_time,timestamp_source=timestamp_kind,observed_wall=observed_wall,input=f'input/{index:06d}.png',input_sha256=hashlib.sha256((folder/'input'/f'{index:06d}.png').read_bytes()).hexdigest(),overlay=f'frames/{index:06d}.jpg',overlay_sha256=hashlib.sha256((folder/'frames'/f'{index:06d}.jpg').read_bytes()).hexdigest(),people=people,detector_people=detector_people,risk=findings['risk'],vision_findings=findings,model_output=record)
                log.write(json.dumps(entry,ensure_ascii=False)+'\n');log.flush();summary['frames']+=1
                summary['recent']=(summary['recent']+[dict(index=index,source_time_s=source_time,people=people,detector_people=detector_people)])[-12:]
                before=time.perf_counter();write_report(folder,summary);summary['last_report_file_write_ms']=(time.perf_counter()-before)*1000
            if summary['frames']==0 and summary['status']!='CANCELLED':raise RuntimeError('No input frames decoded')
            if summary['status']!='CANCELLED':summary['status']='COMPLETED'
    except Exception as exc:
        summary.update(status='FAILED',error=str(exc));error=exc
    finally:
        if capture is not None:capture.release()
        if writer is not None:
            try:writer.close();summary.update(recording_ready=True,encoded_frames=writer.count,playback_fps=writer.fps,recording_start_time_s=writer.origin)
            except Exception as exc:summary.update(status='FAILED',error=str(exc));error=exc
        summary['elapsed_wall_s']=time.perf_counter()-started
        summary['inference_ms']={'p50':float(np.median(timings)),'p95':float(np.percentile(timings,95))} if timings else None
        summary['visual_modules_ms']={'p50':float(np.median(visual_timings)),'p95':float(np.percentile(visual_timings,95))} if visual_timings else None
        write_report(folder,summary)
    if error:raise RuntimeError(summary['error']) from error
    return summary
