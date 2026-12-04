import cv2, json, time, traceback
from pathlib import Path
from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QApplication
from native_console import ConsoleWindow, STYLE
from native_pipeline import NativePipeline, RGB_PROFILES

root=Path.home()/'homeguard/current'
output=Path.home()/'captures'
p=NativePipeline(Path.cwd()/'astra_rgb_only.launch.py',root/'rknn/models/yunet.rknn',
                 Path.home()/'face-test-gallery.json',output)
cv2.setNumThreads(2)
app=QApplication([])
app.setStyle('Fusion')
app.setStyleSheet(STYLE)
window=ConsoleWindow(p)
window.showFullScreen()
p.start()
assert app.platformName()=='wayland'
order=(*RGB_PROFILES,RGB_PROFILES[0])
index=0
started=None
before=0,0
results=[]
deadline=time.monotonic()+26
t=QTimer()

def sample():
    global index,started,before,deadline
    try:
        target=order[index]
        now=time.monotonic()
        target_state,actual,owned,notice=p.rgb_status()
        frame,_,_,_,error,_,_=p.snapshot()
        assert not error,(target,error)
        assert now<deadline,(target,actual,owned,notice)
        assert target==target_state,(target,target_state,actual,notice)
        if started is None:
            if actual!=target[:2] or frame is None:
                return
            assert owned is True
            assert window.resolution.count()==3
            assert window.resolution.currentData()==target
            started=now
            before=frame.sequence,window.video.painted_frames
            print('Receiving '+str(target)+' on '+app.primaryScreen().name(),flush=True)
        if now-started<5:
            return
        assert frame is not None and actual==target[:2] and now-frame.received_at<.7
        assert tuple(frame.pixels.shape[:2][::-1])==target[:2]
        record={'selected':target,'received_size':actual,'seconds':round(now-started,2),
                'camera_fps':round((frame.sequence-before[0])/(now-started),2),
                'display_fps':round((window.video.painted_frames-before[1])/(now-started),2)}
        assert record['camera_fps']>3 and record['display_fps']>3,record
        results.append(record)
        print(json.dumps(record),flush=True)
        Path('rgb_profiles_smoke.json').write_text(json.dumps(results,indent=2)+'\n',encoding='utf8')
        index+=1
        if index==len(order):
            t.stop()
            app.exit(0)
        else:
            combo_index=window.resolution.findData(order[index])
            assert combo_index>=0
            window.resolution.activated.emit(combo_index)
            started=None
            deadline=now+26
    except BaseException:
        traceback.print_exc()
        t.stop()
        app.exit(1)

t.timeout.connect(sample)
t.start(125)
try:
    result=app.exec_()
finally:
    window.refresh.stop()
    p.close()
raise SystemExit(result)
