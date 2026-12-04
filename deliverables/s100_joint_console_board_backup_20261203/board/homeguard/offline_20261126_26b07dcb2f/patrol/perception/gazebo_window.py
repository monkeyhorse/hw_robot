"""Constrained color/geometry baseline for the project's rendered window only."""
import time
from pathlib import Path

import cv2
import numpy as np

from .base import DetectionResult, Detector, read_image


class GazeboWindowDetector(Detector):
    """Read camera pixels; never reads Gazebo model state or scenario labels.

    Wooden frame localizes the window; visible blue glass fraction separates
    closed from open. This does not generalize to uncalibrated real windows.
    """
    def __init__(self,expected_state='closed'):
        if expected_state not in ('closed','open'):raise ValueError('Invalid expected window state')
        self.expected_state=expected_state

    def detect(self, image_path: str | Path) -> DetectionResult:
        started=time.perf_counter()
        image=read_image(image_path)
        hsv=cv2.cvtColor(image,cv2.COLOR_BGR2HSV)
        frame=cv2.inRange(hsv,np.array([5,120,45]),np.array([30,255,255]))
        count,labels,stats,_=cv2.connectedComponentsWithStats(frame)
        components=[s for s in stats[1:] if s[4]>=20]
        metrics={'scope':'project Gazebo window only; not real-world accuracy'}
        state,label,confidence='UNCERTAIN','unknown',0.0
        reason='未定位到完整的仿真窗框，需要调整观察位'
        if components:
            xs=[s[0] for s in components]; ys=[s[1] for s in components]
            x1,y1=min(xs),min(ys)
            x2=max(s[0]+s[2] for s in components); y2=max(s[1]+s[3] for s in components)
            width,height=x2-x1,y2-y1
            if width>=35 and height>=25:
                region=hsv[y1:y2,x1:x2]
                blue=cv2.inRange(region,np.array([85,100,45]),np.array([120,255,255]))
                fraction=float(np.count_nonzero(blue)/blue.size)
                neutral=cv2.inRange(region,np.array([0,0,65]),np.array([179,60,220]))
                neutral_fraction=float(np.count_nonzero(neutral)/neutral.size)
                metrics.update(window_bbox=[int(x1),int(y1),int(x2),int(y2)],blue_fraction=round(fraction,4),neutral_fraction=round(neutral_fraction,4))
                if neutral_fraction>.45:
                    reason='窗框内存在明显中性遮挡区域，需要换位复核'
                elif fraction>=.60:
                    state,label,confidence='NORMAL','closed',min(.98,.8+(fraction-.60)*.5)
                    reason='仿真窗框内蓝色玻璃覆盖较完整，判断窗户关闭'
                elif fraction<=.30:
                    state,label,confidence='ABNORMAL','open',min(.98,.8+(.30-fraction)*.6)
                    reason='检测到窗框内明显开口，窗户打开；预期为关闭，请检查'
                else:
                    reason='玻璃覆盖比例处于边界范围，无法确认窗户状态'
        if label!='unknown':
            state='NORMAL' if label==self.expected_state else 'ABNORMAL'
            reason=f'图像判断窗户{label}；巡检要求{self.expected_state}；'+('符合要求' if state=='NORMAL' else '状态不符，请检查')
        metrics['expected_state']=self.expected_state
        return DetectionResult(state,label,confidence,'gazebo_window_color_geometry_baseline',reason,
                               metrics,(time.perf_counter()-started)*1000)
