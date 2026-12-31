import importlib.util
import json
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import MagicMock, Mock, patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'Scripts'))


class StartupTests(unittest.TestCase):
    """/** UE 登记独立于常驻服务的生命周期 */"""

    def setUp(self):
        self.native = types.SimpleNamespace(inspect_private_backend=Mock(return_value=json.dumps({
            'process_id': os.getpid(), 'project_file': str(ROOT/'Fixture/Game.uproject'),
            'editor_path': str(ROOT/'Fixture/UnrealEditor.exe')})),
            start_private_backend=Mock(return_value=json.dumps({'success':True,'owned':True,'running':True,
                'backend_url':'http://127.0.0.1:18000/bbb-mcp-'+'a'*32})))
        self.unreal = types.SimpleNamespace(BBBMcpEditorStartupLibrary=self.native,
            SystemLibrary=types.SimpleNamespace(get_command_line=lambda:''),log=Mock(),log_warning=Mock(),
            register_slate_post_tick_callback=Mock(return_value=1), unregister_slate_post_tick_callback=Mock())
        self.bootstrap = types.SimpleNamespace(register_mcp_toolsets=Mock())
        with patch.dict(sys.modules, {'unreal':self.unreal}):
            spec=importlib.util.spec_from_file_location('startup_under_test',ROOT/'Scripts/BBBMcpEditorStartup.py')
            self.module=importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.module)
        for item in [patch.object(self.module,'_acquire_single_editor_mutex',return_value=1),
                     patch.object(self.module,'publish_host',return_value={'process_id':os.getpid(),'created':'1','project_file':str(ROOT/'Fixture/Game.uproject')}),
                     patch.object(self.module,'_port_available',return_value=18000),
                     patch.object(self.module.shutil,'which',return_value='C:/Python/python.exe'),
                     patch.object(self.module.threading,'Thread'),patch.object(Path,'is_file',return_value=True),
                     patch.dict(sys.modules, {'BBBMcpBootstrap': self.bootstrap}),
                     patch.dict(os.environ,{'BBB_MCP_HOST_ROLE':'editor'})]:
            item.start()
            self.addCleanup(item.stop)

    def test_manual_open_publishes_private_backend_and_starts_heartbeat(self):
        state=self.module.start_editor_mcp()
        self.assertEqual(state['status'],'starting')
        self.module.publish_host.assert_called_once()
        self.module.threading.Thread.assert_called_once()
        self.assertNotIn('process',self.module._startup)
        self.module.start_editor_mcp()
        self.assertEqual(self.native.start_private_backend.call_count,1)
        self.bootstrap.register_mcp_toolsets.assert_called_once()

    def test_registration_failure_does_not_publish_an_incomplete_host(self):
        """/** @return 工具注册失败时不建立后端或发布宿主 */"""
        self.bootstrap.register_mcp_toolsets.side_effect = RuntimeError('MCP_TOOLSET_REGISTRATION_FAILED')
        with self.assertRaisesRegex(RuntimeError, 'MCP_TOOLSET_REGISTRATION_FAILED'):
            self.module.start_editor_mcp()
        self.native.start_private_backend.assert_not_called()
        self.module.publish_host.assert_not_called()
        self.assertIsNone(self.module._startup)

    def test_service_port_and_external_python_are_explicit(self):
        self.unreal.SystemLibrary.get_command_line=lambda:'-BBBMcpServicePort=18100 -BBBMcpServicePython="C:/Python Runtime/python.exe"'
        result=self.module.start_editor_mcp()
        self.assertIn(':18100/',result['endpoint'])
        self.assertEqual(self.module._startup['python'],str(Path('C:/Python Runtime/python.exe').resolve()))

    def test_game_server_and_commandlet_skip_registration(self):
        for command in ['-game','-server','-run=ResavePackages']:
            self.unreal.SystemLibrary.get_command_line=lambda command=command:command
            self.assertEqual(self.module.start_editor_mcp(),{'status':'skipped'})
        self.native.start_private_backend.assert_not_called()

    def test_manual_window_can_register_after_previous_host_exits(self):
        self.module._acquire_single_editor_mutex.side_effect = [None, None, 1]
        with patch.object(self.module.time, "monotonic", side_effect=[0, 1, 3, 6]):
            self.assertEqual(self.module.start_editor_mcp()["status"], "waiting")
            self.module._retry_registration(0)
            self.module._retry_registration(0)
            self.native.start_private_backend.assert_not_called()
            self.module._retry_registration(0)
        self.assertEqual(self.module._startup["status"], "starting")
        self.unreal.unregister_slate_post_tick_callback.assert_called_once_with(1)
        self.module.publish_host.assert_called_once()
        self.bootstrap.register_mcp_toolsets.assert_called_once()

    def test_native_rejection_preserves_editor_and_reports_cause(self):
        self.native.start_private_backend.return_value=json.dumps({'success':False,'error':'BACKEND_START_FAILED'})
        with self.assertRaisesRegex(RuntimeError,'BACKEND_START_FAILED'):
            self.module.start_editor_mcp()
        self.assertIsNone(self.module._startup)

    def test_current_service_heartbeat_skips_external_recovery(self):
        """/** @return 当前协议健康心跳直接续接且保持实际服务进程 */"""
        self.module.start_editor_mcp()
        state=self.module._startup
        opener=MagicMock()
        with patch.object(self.module,'build_opener',return_value=opener), patch.object(self.module,'write_host') as publish, patch.object(self.module.json,'load',return_value={'service':'BBB-MCP','protocol':7,'indexed':{self.module.project_key(state['registration']['project_file']):str(os.getpid())+':1'}}), patch.object(self.module.subprocess,'run') as recover, patch.object(self.module.time,'sleep',side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                self.module._heartbeat(state)
        self.assertEqual(state['status'],'registered')
        publish.assert_called_once_with(state['registration'])
        recover.assert_not_called()

    def test_manual_start_recovers_an_offline_service(self):
        """/** @return 手动启动后离线服务通过正式入口恢复 */"""
        self.module.start_editor_mcp()
        state=self.module._startup
        opener=Mock()
        opener.open.side_effect=OSError('offline')
        with patch.object(self.module,'build_opener',return_value=opener), patch.object(self.module,'write_host'), patch.object(self.module.subprocess,'run',return_value=types.SimpleNamespace(returncode=0)) as recover, patch.object(self.module.time,'sleep',side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                self.module._heartbeat(state)
        self.assertEqual(state['status'],'registered')
        self.assertIn('--ensure',recover.call_args.args[0])
        self.assertIn(state['registration']['project_file'],recover.call_args.args[0])

    def test_reconnecting_state_is_logged_once_per_change(self):
        self.module.start_editor_mcp()
        self.module._startup.update(status='reconnecting',error='SERVICE_START_FAILED')
        self.module._report_state(0)
        self.module._report_state(0)
        self.unreal.log_warning.assert_called_once()


if __name__=='__main__':
    unittest.main()
