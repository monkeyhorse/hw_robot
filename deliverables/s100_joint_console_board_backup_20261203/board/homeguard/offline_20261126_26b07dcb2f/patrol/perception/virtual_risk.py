"""Rules over recorded virtual sensor data. No access to fixture requests or ROS."""
import json
import time
from pathlib import Path
from .base import Detector,DetectionResult
from simulation.risk_fixtures import LABELS,OPTIONS

NORMAL={'door':{'closed'},'appliance':{'off'},'gas':{'normal'},'smoke':{'clear'},
        'obstacle':{'clear'},'visitor':{'none','authorized'},'elder':{'upright','lying'},'child':{'safe'}}
NOTES={'door':'入户门未关','appliance':'厨房电器未关（虚拟工作状态）','gas':'燃气泄漏模拟信号：请人工确认并停止靠近',
       'smoke':'烟雾报警模拟信号：请人工确认','obstacle':'通道检测到地面障碍；避障效果需另查导航轨迹',
       'visitor':'人员身份未知，需人工授权确认；不等同于入侵者认定',
       'elder':'持续地面躺卧模拟状态，疑似跌倒，需人工确认','child':'儿童模型进入厨房危险区域，需监护人确认'}


class VirtualRiskDetector(Detector):
    def __init__(self,channel):self.channel=channel
    def detect(self,image_path):
        metrics={'scope':'Gazebo virtual scenario telemetry only; not visual recognition or real-world accuracy'}
        method='gazebo_virtual_sensor_rules'
        def result(state,label,reason):return DetectionResult(state,label,1. if state!='UNCERTAIN' else 0.,method,reason,metrics)
        try:
            record=json.loads(Path(str(image_path)+'.sensor.json').read_text(encoding='utf-8'))
            if record['source']!='gazebo_model_pose_virtual_sensor' or record['channel']!=self.channel:raise ValueError('Wrong virtual sensor source')
            samples=record['samples'];metrics['sensor_evidence']=record
            if not samples or any(not s['valid'] or not 0<=time.time()-s['at']<=20 for s in samples):raise ValueError('Sensor missing, invalid or stale')
            labels={s['value'] for s in samples}
            if len(labels)!=1:raise ValueError('State changed during observation')
            value=samples[-1]['value']
            if value not in OPTIONS[self.channel]:raise ValueError('Unknown sensor value')
            if value=='offline':return result('UNCERTAIN',value,'虚拟传感器失联，不能判为正常')
            if value=='steam':return result('UNCERTAIN',value,'蒸汽干扰模拟信号，不能直接确认为烟雾风险')
            if self.channel=='elder' and (len(samples)<3 or samples[-1]['at']-samples[0]['at']<1.8):raise ValueError('Insufficient posture persistence evidence')
            if value in NORMAL[self.channel]:return result('NORMAL',value,LABELS[self.channel]+'：仿真观测符合要求（'+value+'）')
            return result('ABNORMAL',value,NOTES[self.channel]+'；依据为虚拟传感器／模型反馈，非视觉模型')
        except (ValueError,KeyError,TypeError,OSError) as exc:
            return result('UNCERTAIN','unknown','虚拟观测无法确认：'+str(exc))
