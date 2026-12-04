import tempfile,unittest
from unittest.mock import patch
try:
    from fastapi.testclient import TestClient
    from pc_vision.service import create_app
except (ImportError,RuntimeError):
    TestClient=None

@unittest.skipIf(TestClient is None,'Install UI dependencies for PC console API tests')
class PcVisionApiTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.client=TestClient(create_app(self.temp.name),base_url='http://127.0.0.1:8001')
    def tearDown(self):self.client.close();self.temp.cleanup()
    def test_web_upload_does_not_open_camera_or_run_inference(self):
        with patch('pc_vision.session.cv2.VideoCapture') as camera,patch('pc_vision.session.YoloProfileEngine') as model:
            response=self.client.post('/api/upload?name=photo.png',content=b'bytes')
            self.assertEqual(response.status_code,200);camera.assert_not_called();model.assert_not_called()
            self.assertFalse(self.client.get('/api/state').json()['camera_opened'])
    def test_missing_input_invalid_type_and_cross_origin_are_rejected(self):
        self.assertEqual(self.client.post('/api/upload?name=file.exe',content=b'x').status_code,422)
        self.assertEqual(self.client.post('/api/upload?name=x.png',content=b'').status_code,422)
        self.assertEqual(self.client.post('/api/upload?name=x.png',content=b'x',headers={'Origin':'https://example.com'}).status_code,403)
        with patch('pc_vision.service.verify_simulation_gate',return_value='verified'):
            self.assertEqual(self.client.post('/api/sessions',json={'upload_id':'0'*32}).status_code,404)

    def test_enrollment_and_calibration_do_not_run_without_confirmation(self):
        with patch('perception.face_identity.FaceEngine') as face:
            response=self.client.post('/api/faces/enroll',json={'upload_id':'0'*32,'name':'A','authorized':False})
            self.assertEqual(response.status_code,422);face.assert_not_called()
        with patch('perception.visual_state.VisualStateEngine') as state:
            response=self.client.post('/api/states/calibrate',json={'upload_id':'0'*32,'roi':{},'label':'on','confirmed':False})
            self.assertEqual(response.status_code,422);state.assert_not_called()

if __name__=='__main__':unittest.main()
