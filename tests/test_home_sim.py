import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from collections import deque
from pathlib import Path

import cv2
import numpy as np

from tools.build_home_sim import build


class HomeSimulationTests(unittest.TestCase):
    def test_world_map_and_patrol_points_are_consistent_and_reachable(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            build(root)
            world=ET.parse(root/'home.world').getroot().find('world')
            layout=json.loads((root/'layout.json').read_text())
            models={m.attrib['name']:m for m in world.findall('model')}
            occupancy=cv2.imread(str(root/'home.pgm'),cv2.IMREAD_GRAYSCALE)
            self.assertEqual(occupancy.shape,(180,220))
            for box in layout['boxes']:
                self.assertIsNotNone(models[box['name']].find('link/collision'))
                x,y=box['x'],box['y']
                self.assertEqual(occupancy[int((4.5-y)/.05),int((x+5.5)/.05)],0)
            # Inflate by 0.20 m to ensure a small robot can traverse each doorway.
            blocked=cv2.dilate((occupancy==0).astype(np.uint8),np.ones((9,9),np.uint8))
            def cell(x,y): return int((4.5-y)/.05),int((x+5.5)/.05)
            spawn=layout['spawn']; start=cell(spawn['x'],spawn['y'])
            pending=deque([start]); reached={start}
            while pending:
                row,col=pending.popleft()
                for r,c in ((row-1,col),(row+1,col),(row,col-1),(row,col+1)):
                    if 0<=r<180 and 0<=c<220 and not blocked[r,c] and (r,c) not in reached:
                        reached.add((r,c)); pending.append((r,c))
            for point in layout['points']:
                self.assertIn(cell(point['pose']['x'],point['pose']['y']),reached,point['point_id'])
