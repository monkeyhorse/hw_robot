"""Collision, history and distance regressions for the optional departure retreat."""
import math
from types import SimpleNamespace
import unittest

import numpy as np

from homeguard_phase1 import departure_retreat as rt
from homeguard_phase1.obstacle_layers import Costmap


NOW = 30_000_000_000
OUTLINE = ((-.29,-.17),(-.29,.17),(.13,.17),(.13,-.17))
ORIGIN = (0.,0.,0.)


def scan(base, side, wall=.33):
    laser = rt.compose(base,(.10115,0.,0.))
    angles = np.arange(720)*math.tau/720
    dy = np.sin(angles+laser[2])
    ranges = np.full(720,3.)
    toward = side*dy < -.001
    ranges[toward] = np.minimum(3.,(-side*wall-laser[1])/dy[toward])
    ranges[(angles>math.radians(120)) & (angles<math.radians(230))] = np.nan
    ranges[ranges<.20] = np.nan
    points = [(laser[0]+d*math.cos(a+laser[2]),laser[1]+d*math.sin(a+laser[2]))
              for d,a in zip(ranges,angles) if math.isfinite(d)]
    return laser,ranges,points


def fixture(side):
    center = SimpleNamespace(x=0.,y=0.)
    _,_,points = scan(ORIGIN,side)
    cells = np.zeros((120,120),dtype=np.uint8)
    cells[math.floor((-side*.33+1.2)/.02),:] = 254
    grid = Costmap(120,120,.02,-1.2,-1.2,0.,cells.tobytes())
    scene = (OUTLINE,points,grid,center,0.)
    # Approach the station along the same curve now being considered backwards.
    samples = []
    for i,pose in enumerate(list(reversed(rt.reverse_arc(.96,.48,side)))[::4]):
        laser,ranges,_ = scan(pose,side)
        samples.append(rt.Sample(NOW-4_400_000_000+i*200_000_000,pose,laser,True,0.,
                                 math.tau/720,.20,ranges))
    return scene,samples


class ShortRetreat(unittest.TestCase):
    def test_side_and_bounded_arc(self):
        for side in (-1,1):
            scene,samples = fixture(side)
            self.assertEqual(rt.open_side(scene),side)
            arc = rt.reverse_arc(.30,.48,side)
            self.assertLess(arc[-1][0],0.)
            self.assertGreater(side*arc[-1][1],0.)
            self.assertLess(side*arc[-1][2],0.)
            result = rt.choose_retreat(scene,ORIGIN,samples,NOW,side*math.radians(155))
            self.assertIsNotNone(result)
            self.assertLessEqual(result.distance,.30)
            self.assertEqual(result.side,side)

    def test_both_kinds_of_evidence_are_required(self):
        scene,samples = fixture(1)
        points = rt.newly_swept(rt.reverse_arc(.30,.48,1),OUTLINE,ORIGIN)
        self.assertGreater(rt.evidence_until(samples,points,OUTLINE,NOW),NOW)
        self.assertFalse(rt.evidence_until(samples,points,OUTLINE,NOW+rt.HISTORY_NS))
        for s in samples:s.moving=False
        self.assertFalse(rt.evidence_until(samples,points,OUTLINE,NOW))
        for s in samples:
            s.moving=True
            s.ranges[:]=np.inf
        # Invalid samples (including positive infinity) are never clearing rays.
        self.assertFalse(rt.evidence_until(samples,points,OUTLINE,NOW))

    def test_no_retreat_without_side_evidence(self):
        scene,samples = fixture(-1)
        outline,_,grid,center,heading = scene
        self.assertIsNone(rt.choose_retreat((outline,[],grid,center,heading),ORIGIN,samples,NOW,-2.7))
        points = scene[1] + [(x,-y) for x,y in scene[1]]
        self.assertIsNone(rt.choose_retreat((outline,points,grid,center,heading),ORIGIN,samples,NOW,-2.7))

    def test_clear_turn_and_unknown_grid_do_not_start_retreat(self):
        scene,history = fixture(1)
        small_turn = math.radians(15)
        self.assertTrue(rt.pose_clear(scene,ORIGIN,small_turn))
        self.assertIsNone(rt.choose_retreat(scene,ORIGIN,history,NOW,small_turn))
        grid = scene[2]
        unknown = Costmap(grid.width,grid.height,grid.resolution,grid.x,grid.y,grid.yaw,
                          bytes([255])*len(grid.cells))
        self.assertIsNone(rt.choose_retreat((*scene[:2],unknown,*scene[3:]),ORIGIN,history,NOW,-2.7))

    def test_retrace_rejects_a_gap(self):
        scene,samples = fixture(1)
        route = rt.retrace(samples,ORIGIN,.20,1,NOW)
        self.assertIsNotNone(route)
        self.assertGreater(route[-1][1],0)
        self.assertIsNone(rt.retrace(samples[:2],ORIGIN,.20,1,NOW))

    def test_retreat_is_followed_by_one_fresh_departure(self):
        from threading import Event
        from unittest.mock import Mock,patch
        from homeguard_phase1 import phase2_nav as nav
        from test_offline import DepartureAlignment
        robot = Mock(spec=nav.Navigation)
        robot.retreat_trail = object()
        robot.cancelled = Event()
        robot.tf,robot.node,robot.event=Mock(),Mock(),Mock()
        robot._position_error=nav.Navigation._position_error
        robot._departure_path.return_value=DepartureAlignment.path([(0,0),(-2,0)])
        robot._wait.side_effect=lambda ready,*a,**kw:ready()
        start=nav.Settled(1,ORIGIN,20)
        end=nav.Settled(2,(-.18,.04,-.4),20)
        robot._confirm_departure.side_effect=[start,end]
        with patch.object(nav,"ActionClient"),patch.object(nav,"HeadingClearance") as clearance,patch.object(rt,"try_retreat",return_value=True) as back:
            clearance.return_value.clearance.return_value=(False,"wall")
            goals=[(-2.,0.,math.pi)]
            nav.Navigation._align_departure(robot,goals,"out",start)
            back.assert_called_once()
            robot._align_departure.assert_called_once_with(goals,"out",end,after_retreat=True)
            robot._run_action.assert_not_called()


if __name__ == '__main__':
    unittest.main()
