import cv2, json, time, traceback
import numpy as np
from pathlib import Path
from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QApplication
from native_console import ConsoleWindow, STYLE
from native_pipeline import NativePipeline, RGB_PROFILES

root=Path.home()/'homeguard/current'
output=Path.home()/'captures'
class IntegrityPipeline(NativePipeline):
    def __init__(self, *args):
        super().__init__(*args)
        self.crops = {}
    def submit(self, image):
        super().submit(image)
        frame = self.frame
        if frame is None or frame.camera_revision in self.crops:
            return
        top = (image.shape[0] - frame.pixels.shape[0]) // 2
        self.crops[frame.camera_revision] = bool(np.array_equal(image[top:top + frame.pixels.shape[0]], frame.pixels))

p=IntegrityPipeline(Path.cwd()/'astra_rgb_only.launch.py',root/'rknn/models/yunet.rknn',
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
        target_state,actual,owned,notice,sensor=p.rgb_status()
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
        assert sensor==(1280,1024) if target[0]==1280 else sensor==target[:2]
        assert p.crops.get(frame.camera_revision) is True
        if target[0]==1280:
            name=f'diagnostics/fixed_{target[0]}x{target[1]}'
            cv2.imwrite(name+'_source.png',frame.pixels)
            assert window.video.grab().save(name+'_qt.png')
            record['mean_adjacent_row_difference']=round(float(np.abs(np.diff(frame.pixels.astype(np.int16),axis=0)).mean()),2)
            assert record['mean_adjacent_row_difference']<16,record
            if index==2:
                assert results[-1]['stream_revision']==p.stream_revision
        record.update(sensor_size=sensor,stream_revision=p.stream_revision,crop_pixels_match_source=True)
        results.append(record)
        print(json.dumps(record),flush=True)
        Path('hd_integrity.json').write_text(json.dumps(results,indent=2)+'\n',encoding='utf8')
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
