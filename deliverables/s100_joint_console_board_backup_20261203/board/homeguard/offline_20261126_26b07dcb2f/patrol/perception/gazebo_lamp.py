"""Pixel-only baseline for the calibrated simulated lamp fixture."""
import time
from pathlib import Path
import cv2
import numpy as np
from .base import Detector,DetectionResult,read_image


class GazeboLampDetector(Detector):
    def __init__(self,expected_state='off'):
        if expected_state not in ('off','on'):raise ValueError('Invalid expected lamp state')
        self.expected_state=expected_state

    def detect(self,image_path:str|Path)->DetectionResult:
        started=time.perf_counter()
        hsv=cv2.cvtColor(read_image(image_path),cv2.COLOR_BGR2HSV)
        frame=cv2.inRange(hsv,np.array([40,90,30]),np.array([85,255,255]))
        contours,_=cv2.findContours(frame,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        state,label,confidence='UNCERTAIN','unknown',0.
        metrics={'scope':'project Gazebo lamp only; no electrical power measurement'}
        reason='未定位到灯具，无法判断开关状态'
        if contours:
            x,y,w,h=cv2.boundingRect(max(contours,key=cv2.contourArea))
            if w>=20 and h>=25:
                roi=hsv[y:y+h,x:x+w]
                yellow=cv2.inRange(roi,np.array([15,80,140]),np.array([40,255,255]))
                neutral=cv2.inRange(roi,np.array([0,0,30]),np.array([179,65,180]))
                lit=float(np.count_nonzero(yellow)/yellow.size)
                dark=float(np.count_nonzero(neutral)/neutral.size)
                metrics.update(lamp_bbox=[int(x),int(y),int(w),int(h)],lit_fraction=round(lit,4),off_fraction=round(dark,4))
                if lit>.4:
                    state,label,confidence='ABNORMAL','on',min(.98,.8+(lit-.4)*.3)
                    reason='灯具亮面明显，判断仍然开启；当前巡检策略要求关闭'
                elif dark>.5:
                    state,label,confidence='NORMAL','off',min(.98,.8+(dark-.5)*.3)
                    reason='灯具面板处于未发光状态，判断关闭'
                else:reason='灯具可见状态不充分，无法确认'
        if label!='unknown':
            state='NORMAL' if label==self.expected_state else 'ABNORMAL'
            reason=f'图像判断灯具{label}；巡检要求{self.expected_state}；'+('符合要求' if state=='NORMAL' else '状态不符，请检查')
        metrics['expected_state']=self.expected_state
        return DetectionResult(state,label,confidence,'gazebo_lamp_color_geometry_baseline',reason,metrics,(time.perf_counter()-started)*1000)
