"""Attach family actions to the existing Qt inspection panel."""
from queue import SimpleQueue
from threading import Event, Thread
from time import monotonic

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QApplication

from .inspection_points import live_map_id
from .site_mapping import in_progress
from .family_http import Handler, Server

PROGRESS = {'task_started': '准备巡检', 'station_started': '前往巡检点', 'stop_confirmed': '已到点停稳',
            'inspection_started': '正在检查', 'station_completed': '已完成点位检查', 'parked': '已返位'}


class LinkAPI(Handler):
    def do_GET(self):
        if self.path == '/state':
            self.json(self.server.link.state)
        else:
            self.send(404)

    def do_POST(self):
        if self.path not in ('/start', '/cancel'):
            self.send(404)
            return
        try:
            command = self.body()
        except ValueError as error:
            self.json({'error': str(error)})
            return
        done, result = Event(), {}
        self.server.link.actions.put((monotonic() + 1.4, self.path, command, done, result))
        self.json(result if done.wait(1.5) else {'error': '车端操作超时，请查看当前状态'})


class FamilyLink:
    def __init__(self, window):
        self.window, self.panel = window, window.phase2
        self.actions = SimpleQueue()
        self.state = {}
        self.progress = ''
        self.panel.update_event.connect(self.update_progress)
        self.panel.completed.connect(lambda *_: self.clear_progress())
        self.server = Server(('127.0.0.1', 8767), LinkAPI)
        self.server.link = self
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.timer = QTimer(window)
        self.timer.timeout.connect(self.tick)
        self.timer.start(100)
        QApplication.instance().aboutToQuit.connect(self.close)

    def update_progress(self, event):
        if event.get('event') == 'goal_sent' and event.get('leg') == 'parking':
            self.progress = '正在返位'
        elif event.get('event') in PROGRESS:
            self.progress = PROGRESS[event['event']]
            if point := event.get('point'):
                self.progress += f' · {point}'

    def clear_progress(self):
        self.progress = ''

    def update(self):
        panel, window = self.panel, self.window
        telemetry = window.navigation.reader.snapshot()
        try:
            map_id = live_map_id(telemetry)
        except ValueError:
            map_id = None
        active = panel.worker is not None
        controls = getattr(window.rviz, 'controls', None)
        rviz_busy = bool(controls and controls.claims_motion)
        modal = QApplication.activeModalWidget() is not None
        ready = (panel.armed and not active and not rviz_busy and not modal and not in_progress()
                 and map_id is not None and telemetry.odom is not None and telemetry.nav2_visible)
        camera = window.pipeline.rgb_status()
        can_start = bool(ready and telemetry.stationary and camera[1] and camera[2]
                         and not panel.speed_controls.updating)
        message = panel.mission_notice() or ((self.progress or panel.banner.text()) if active else
                                            ('小车已停稳' if can_start else '等待定位、导航和相机就绪'))
        self.state = {'manual': bool(ready), 'canStart': can_start, 'active': active, 'message': message,
                      'terminal': None if active else panel.last_terminal}
        return map_id

    def tick(self):
        map_id = self.update()
        for _ in range(6):
            if self.actions.empty():
                break
            deadline, path, data, done, result = self.actions.get()
            try:
                if monotonic() >= deadline:
                    raise ValueError('车端操作超时')
                if path == '/cancel':
                    if self.panel.worker is not None:
                        self.panel.cancel()
                elif not self.state['canStart']:
                    raise ValueError('小车需要停稳，且定位、导航和相机全部就绪')
                else:
                    point = next((p for p in self.panel.point_store.load() if p['id'] == data.get('point')), None)
                    if not point or point['map_id'] != map_id:
                        raise ValueError('该巡检点不属于当前地图，请在联合控制台重新录入')
                    self.panel.start_worker(None, None, (), (point,))
                    if self.panel.worker is None:
                        raise ValueError(self.panel.banner.text())
                result['ok'] = True
            except Exception as error:
                result['error'] = str(error)
            finally:
                map_id = self.update()
                done.set()

    def close(self):
        self.timer.stop()
        self.server.shutdown()
        self.server.server_close()
