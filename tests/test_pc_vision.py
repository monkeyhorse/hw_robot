import json,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import patch,Mock
import numpy as np
import cv2
from pc_vision.session import run_session,video_timestamp,TimedVideo

class PcVisionTests(unittest.TestCase):
    def test_source_timestamps_use_decoder_and_explicit_fallback(self):
        self.assertEqual(video_timestamp(3,10,700,.2),(.7,'decoder_pos_msec'))
        self.assertEqual(video_timestamp(3,10,0,.4),(.5,'nominal_fps_fallback'))

    def test_recording_holds_previous_result_until_next_observation(self):
        writer=TimedVideo.__new__(TimedVideo);writer.fps=10.;writer.next_tick=0;writer.last_time=None;writer.origin=None;writer.previous=None;writer.count=0;writer.shape=(2,2,3)
        writer.process=Mock();a=np.zeros((2,2,3),np.uint8);b=np.ones_like(a)
        writer.add(a,4.);writer.add(b,4.3)
        self.assertEqual(writer.count,3)
        self.assertTrue(all(call.args[0]==a.tobytes() for call in writer.process.stdin.write.call_args_list))
        with self.assertRaises(ValueError):writer.add(b,4.2)
        with self.assertRaises(ValueError):writer.add(np.zeros((3,3,3)),4.5)

    def test_image_keeps_raw_evidence_and_unknown_risk(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/'real.png';cv2.imwrite(str(source),np.zeros((20,20,3),np.uint8))
            record={'channels':{'pose':{'detections':[]},'detector':{'detections':[]}},'elapsed_ms':1.}
            with patch('pc_vision.session.verify_simulation_gate',return_value='verified'),patch('pc_vision.session.YoloProfileEngine') as engine:
                engine.return_value.infer.return_value=record
                summary=run_session(source,root/'output',max_frames=2)
            self.assertEqual(summary['status'],'COMPLETED');self.assertEqual(summary['risk'],'UNKNOWN');self.assertEqual(summary['frames'],1)
            self.assertTrue((root/'output/input/000000.png').exists());self.assertTrue((root/'output/report.html').exists())
            self.assertEqual(len((root/'output/frames.jsonl').read_text().splitlines()),1)

    def test_bad_video_fails_and_never_opens_a_camera(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/'bad.avi';source.write_bytes(b'not a video');capture=Mock();capture.isOpened.return_value=False
            with patch('pc_vision.session.verify_simulation_gate',return_value='verified'),patch('pc_vision.session.cv2.VideoCapture',return_value=capture) as opened:
                with self.assertRaises(RuntimeError):run_session(source,root/'output')
                self.assertIsInstance(opened.call_args.args[0],str)
            self.assertEqual(json.loads((root/'output/summary.json').read_text(encoding='utf-8'))['status'],'FAILED');capture.release.assert_called_once()

    def test_no_new_inputs_when_cancel_requested(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/'real.png';cv2.imwrite(str(source),np.zeros((2,2,3),np.uint8));cancel=threading.Event();cancel.set()
            with patch('pc_vision.session.verify_simulation_gate',return_value='verified'),patch('pc_vision.session.YoloProfileEngine') as model:
                result=run_session(source,root/'output',cancel=cancel)
                self.assertEqual(result['status'],'CANCELLED');self.assertEqual(result['frames'],0)
                model.return_value.infer.assert_not_called()

    def test_past_candidate_remains_pending_when_last_frame_is_unknown(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/'clip.avi';source.write_bytes(b'test-video');frame=np.zeros((20,20,3),np.uint8)
            capture=Mock();capture.isOpened.return_value=True;capture.get.return_value=10.;capture.read.side_effect=[(True,frame),(True,frame),(False,None)]
            record={'channels':{'pose':{'detections':[]},'detector':{'detections':[]}},'elapsed_ms':1.}
            common={'faces':[],'states':[],'tracks':[],'errors':{}}
            first={**common,'risk':'REVIEW','hazards':[{'kind':'test_candidate'}]};last={**common,'risk':'UNKNOWN','hazards':[]}
            with patch('pc_vision.session.verify_simulation_gate',return_value='verified'),patch('pc_vision.session.YoloProfileEngine') as model,patch('perception.scene_vision.SceneVision') as visual,patch('pc_vision.session.cv2.VideoCapture',return_value=capture),patch('pc_vision.session.TimedVideo') as writer:
                model.return_value.infer.return_value=record;visual.return_value.infer.side_effect=[first,last]
                writer.return_value.count=2;writer.return_value.fps=10.;writer.return_value.origin=0.
                result=run_session(source,root/'output')
            self.assertEqual(result['latest_findings']['risk'],'UNKNOWN');self.assertEqual(result['risk'],'REVIEW');self.assertEqual(len(result['alerts']),1)

if __name__=='__main__':unittest.main()
