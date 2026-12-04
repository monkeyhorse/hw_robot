import unittest
from scripts.check_hardware_readiness import audit
class HardwareReadinessTests(unittest.TestCase):
    def test_unknown_platform_never_claims_ready(self):
        result=audit({});self.assertEqual(result['status'],'NOT_READY');self.assertIn('tested_on_official_hardware',result['missing'])
    def test_configuration_needs_explicit_physical_evidence_flags(self):
        data={'official_manual':'vendor.pdf','compute':dict(architecture='test',os='test',ram_gb=8),'interfaces':{k:'test' for k in ('chassis','lidar','rgb_depth_camera','gas_smoke','touchscreen','microphone_speaker')},'verified_physical_stop':False,'tested_on_official_hardware':False}
        self.assertEqual(audit(data)['status'],'NOT_READY')
