import unittest
from simulation.acceptance_cases import cases
from simulation.risk_fixtures import OPTIONS
from scripts.audit_gazebo_scenarios import validate_evidence

class SimulationAcceptanceTests(unittest.TestCase):
    def test_suite_covers_every_supported_virtual_state(self):
        suite=cases();self.assertEqual(len({c['id'] for c in suite}),len(suite))
        for key,values in OPTIONS.items():
            self.assertEqual({c['preset']['extended'][key] for c in suite},set(values),key)
        self.assertTrue(any(c.get('review') for c in suite))
        self.assertTrue(any(c['policy']=={'window':'open','lamp':'on'} for c in suite))

    def test_finished_task_without_point_evidence_cannot_pass(self):
        case=cases()[0]
        errors=validate_evidence(case,[],{'preset':case['preset'],'policy':case['policy'],'human_observation':'virtual'},{'state':'COMPLETED'})
        self.assertTrue(errors)

    def test_wrong_mode_and_unconfirmed_stop_cannot_pass(self):
        case=cases()[-1]
        errors=validate_evidence(case,[],{'preset':case['preset'],'policy':case['policy'],'human_observation':'yolo_edge'},{'state':'HALTED'},{'stop_confirmed':False,'pending_points':[]})
        self.assertIn('Non-virtual detector requested',errors)
        self.assertIn('Risk stop unconfirmed',errors)

    def test_simulation_api_rejects_vision_modes(self):
        try:
            from operator_ui.service import TaskRequest
        except ImportError:
            self.skipTest('Install requirements-ui.txt for API schema validation')
        from pydantic import ValidationError
        for source in ('vision','yolo_edge','yolo_enhanced'):
            with self.assertRaises(ValidationError):TaskRequest(scenario='global_patrol',human_observation=source)

if __name__=='__main__':unittest.main()
