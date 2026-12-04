import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

try:
    from operator_ui.service import Manager, ControlError
except ImportError:
    Manager = None


@unittest.skipIf(Manager is None, 'Install requirements-ui.txt for operator service tests')
class OperatorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root/'simulation').mkdir()
        (self.root/'simulation/scenarios.json').write_text(json.dumps({
            'executable':[{'id':'window_open'}], 'coverage':[]}))
        self.manager = Manager(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def test_risk_halt_is_a_terminal_task_and_stop_failure_is_failed(self):
        for task_id,stop_error,expected in [('halt',None,'HALTED'),('stop_failure','unsafe stop','FAILED')]:
            folder=self.manager.runs/task_id;folder.mkdir()
            (folder/'progress.json').write_text(json.dumps({'state':'HALTED','stop_error':stop_error}))
            with self.manager.db() as db:
                db.execute('INSERT INTO tasks VALUES (?,?,?,?,?,?)',(task_id,'global_patrol','OBSERVING',1,None,None))
            process=Mock(returncode=0);process.poll.return_value=0
            self.manager._watch(task_id,process,self.manager.world_generation)
            task=next(t for t in self.manager.snapshot()['tasks'] if t['id']==task_id)
            self.assertEqual(task['status'],expected)
            self.assertIsNotNone(task['ended'])

    def test_ingest_is_idempotent_and_ack_keeps_original_abnormal_event(self):
        folder = self.manager.runs/'task1'/'mission'
        folder.mkdir(parents=True)
        event = {'event_id':'mission-001','status':'ABNORMAL','note':'window open'}
        (folder/'events.jsonl').write_text(json.dumps(event)+'\n'+'incomplete')
        self.manager.ingest('task1'); self.manager.ingest('task1')
        events = self.manager.snapshot()['events']
        self.assertEqual(len(events), 1)
        self.manager.acknowledge(events[0]['id'])
        acknowledged = self.manager.snapshot()['events'][0]
        self.assertEqual(acknowledged['payload'], event)
        self.assertIsNotNone(acknowledged['acknowledged_at'])

    def test_cancel_targets_only_the_active_worker_and_waits_for_result(self):
        folder = self.manager.runs/'active'
        folder.mkdir()
        self.manager.active_id = 'active'
        self.manager.process = Mock()
        self.manager.process.poll.return_value = None
        with self.assertRaises(ControlError): self.manager.cancel('other')
        self.assertFalse((folder/'cancel.request').exists())
        self.assertEqual(self.manager.cancel('active')['state'], 'CANCELLING')
        self.assertTrue((folder/'cancel.request').exists())
        self.manager.process.kill.assert_not_called()

    def test_planned_scenario_cannot_be_run(self):
        with self.assertRaises(ControlError): self.manager.start_task('gas_smoke')

    def test_restart_does_not_claim_a_lost_worker_is_running(self):
        with self.manager.db() as db:
            db.execute('INSERT INTO tasks VALUES (?,?,?,?,?,?)',('old','window_open','NAVIGATING',1,None,None))
        restarted = Manager(self.root)
        task = restarted.snapshot()['tasks'][0]
        self.assertEqual(task['status'],'FAILED')
        self.assertIsNotNone(task['ended'])

    def test_ready_world_stays_ready_when_startup_log_scrolls_away(self):
        self.manager.world = Mock(pid=123)
        self.manager.world.poll.return_value = None
        log = self.manager.runs/'world.log'
        log.write_text('Successfully spawned entity')
        self.assertEqual(self.manager.world_status()['state'],'STARTING')
        log.write_text('Successfully spawned entity\n[lifecycle_manager_navigation]: Managed nodes are active')
        self.assertEqual(self.manager.world_status()['state'],'READY')
        log.write_text('new navigation log')
        self.assertEqual(self.manager.world_status()['state'],'READY')

    def test_server_crash_revokes_cached_ready_state(self):
        self.manager.world=Mock(pid=123);self.manager.world.poll.return_value=None
        self.manager.world_ready=True
        (self.manager.runs/'world.log').write_text('[ERROR] [gzserver-1]: process has died [exit code -6]')
        self.assertEqual(self.manager.world_status()['state'],'FAILED')
        self.assertFalse(self.manager.world_ready)
