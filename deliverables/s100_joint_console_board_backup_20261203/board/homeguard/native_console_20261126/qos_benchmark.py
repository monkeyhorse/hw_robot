from pathlib import Path
import json, math, time, traceback
from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QApplication
import cv2
from native_console import ConsoleWindow, STYLE
from native_pipeline import NativePipeline

DURATION = 30.
modes = ('preview', 'face', 'pose')
root = Path.home() / 'homeguard/current'
cv2.setNumThreads(2)

class MeasuredPipeline(NativePipeline):
    def __init__(self):
        super().__init__(root/'camera/astra_rgb_only.launch.py', root/'rknn/models/yunet.rknn',
                         Path.home()/'face-test-gallery.json', Path.home()/'captures')
        self.source_times = []
    def submit(self, image):
        self.source_times.append(time.monotonic())
        super().submit(image)

class MeasuredWindow(ConsoleWindow):
    def __init__(self, pipeline):
        self.presents = []
        super().__init__(pipeline)
    def tick(self):
        super().tick()
        latest = self.video.last_paint_at
        if latest is not None and (not self.presents or latest != self.presents[-1]):
            self.presents.append(latest)

def statistics(timestamps, start, end):
    instants = [stamp for stamp in timestamps if start <= stamp <= end]
    gaps = sorted((new-old)*1e3 for old,new in zip(instants,instants[1:]))
    assert gaps, instants
    return {'frames':len(instants),'fps':round(len(instants)/(end-start),2),
            'p95_gap_ms':round(gaps[math.ceil(.95*len(gaps))-1],2),
            'max_gap_ms':round(gaps[-1],2),'gaps_over_100_ms':sum(gap>100 for gap in gaps)}

app = QApplication([])
app.setStyle('Fusion')
app.setStyleSheet(STYLE)
p = MeasuredPipeline()
window = MeasuredWindow(p)
window.showFullScreen()
p.start()
ordinal = 0
measuring_at = None
ready_deadline = time.monotonic() + 12
results = []
inferences = {}
screen = app.primaryScreen().name()
platform = app.platformName()
print(f'Benchmark window is on {screen} ({platform})', flush=True)
assert platform == 'wayland'
t = QTimer()

def progress():
    global ordinal, measuring_at, ready_deadline, inferences
    try:
        if not window.isVisible():
            raise RuntimeError('Benchmark window was closed or hidden')
        mode = modes[ordinal]
        now = time.monotonic()
        frame, request, loaded, result, camerr, modeerr, _ = p.snapshot()
        assert not camerr and not modeerr, (camerr, modeerr)
        assert request[1] == mode, ('Unexpected mode switch', request)
        ready = (loaded == request and frame is not None and now-frame.received_at < .4
                 and window.video.painted_frames > 0 and (mode == 'preview' or result is not None))
        if measuring_at is None:
            if not ready:
                assert now < ready_deadline, (request, loaded, platform, window.video.painted_frames)
                return
            measuring_at = now
            print(f'Starting 30 s sample: {mode}', flush=True)
        if mode != 'preview' and result is not None:
            assert 'error' not in result[1], result[1].get('error')
            inferences[result[0]] = result[1]['total_ms']
        if now - measuring_at < DURATION:
            return
        summary = {'mode':mode,'duration_s':round(now-measuring_at,2),
                   'ros_receipt':statistics(p.source_times,measuring_at,now),
                   'qt_draw':statistics(window.presents,measuring_at,now),
                   'observed_inference_outputs':len(inferences)}
        print(json.dumps(summary), flush=True)
        results.append(summary)
        data = {'qos':'reliable + keep_last(1)','screen':screen,'platform':platform,'modes':results}
        Path('qos_benchmark.json').write_text(json.dumps(data,indent=2)+'\n',encoding='utf8')
        ordinal += 1
        if ordinal == len(modes):
            t.stop()
            app.exit(0)
        else:
            window.buttons[modes[ordinal]].click()
            measuring_at, ready_deadline, inferences = None, now+12, {}
    except BaseException:
        traceback.print_exc()
        t.stop()
        app.exit(1)

t.timeout.connect(progress)
t.start(100)
try:
    code = app.exec_()
finally:
    window.refresh.stop()
    p.close()
raise SystemExit(code)
