import json
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch
from prompt_toolkit.application.current import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from omyds.menu import choose, action_menu
from omyds.permissions import Mode
from omyds.subagents import run_web_agent
from omyds.web_policy import WebPolicy
from omyds.tool_executor import ToolExecutor
from omyds.tools import AVAILABLE_TOOLS
from omyds.tools.run_command import command_argv
from test_regressions import UI, reply, call
from test_scout import scout_call


class DailyControlsTests(unittest.TestCase):
    def test_menu_key_down_enter_selects_second_option(self):
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            pipe.send_bytes(b'\x1b[B\r')
            self.assertEqual(choose('权限', [('a', 'A'), ('b', 'B')]), 'b')

    def test_menu_workspace_accepts_spaces_and_cancel(self):
        executor = ToolExecutor([], UI())
        with patch('omyds.menu.choose', return_value='path'):
            self.assertEqual(action_menu('/menu-workspace', executor, '/tmp', lambda _: '/tmp/a b'),
                             '/set-project-root-in /tmp/a b')
            self.assertEqual(action_menu('/menu-workspace', executor, '/tmp', lambda _: ''), '')

    def test_danger_offline_cannot_launch_host_command(self):
        with self.assertRaisesRegex(PermissionError, '网络关闭'):
            command_argv('pwd', '/tmp', host=True, network=False)
        executor = ToolExecutor(AVAILABLE_TOOLS, UI(), Mode.DANGER_FULL)
        executor.auto_actions = True
        with patch.object(executor.tools['run_command'], 'run') as run:
            executor.execute(call('run_command', {'command': 'pwd'}))
            run.assert_called_once_with({'command': 'pwd'}, network=False)

    def test_interactive_shell_confirms_in_ask_or_after_external_data(self):
        for mode in Mode:
            for external in (False, True):
                with self.subTest(mode=mode, external=external):
                    ui = UI(approval=False)
                    executor = ToolExecutor(AVAILABLE_TOOLS, ui, mode)
                    executor.auto_actions = True
                    executor.web_enabled = True
                    executor.external_data = external
                    with patch.object(executor.tools['run_command'], 'run') as run:
                        executor.execute(call('run_command', {'command': 'pwd'}))
                    guarded = mode == Mode.ASK or external
                    self.assertEqual(len(ui.confirmations), int(guarded))
                    self.assertEqual(run.called, not guarded)
                    if not guarded and mode == Mode.DANGER_FULL:
                        run.assert_called_once_with({'command': 'pwd'}, host=True, network=True)

    def test_mouse_click_mode_is_opt_in_and_reversible(self):
        from omyds.ui import TerminalUI
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            ui = TerminalUI()
            for keystrokes, enabled in ((b'hello', False), (b'\x1bORone', True), (b'\x1bORtwo', False)):
                pipe.send_bytes(keystrokes + b'\r')
                self.assertIn(ui.prompt("\n >> "), ('hello', 'one', 'two'))
                self.assertEqual(ui.click_toolbar, enabled)
                self.assertEqual(ui.session.mouse_support(), enabled)

    def test_last_web_step_returns_evidence_when_model_keeps_paginating(self):
        url = 'https://example.com/page'
        call_page = scout_call('fetch_webpage', {'url': url})
        client = Mock()
        client.with_options.return_value = client
        client.chat.completions.create.side_effect = [reply([call_page]), reply([call_page])]
        policy = replace(WebPolicy.create([url]), max_steps=2)
        with patch('omyds.subagents.save_task'), patch('omyds.web_tools.fetch_page',
                return_value=(url, 'text/plain', 'utf-8', b'Example evidence')) as fetch:
            result = run_web_agent(client, {'model':'test'}, 'summarize', policy, UI())
        returned = json.loads(result['return_json'])
        self.assertEqual(returned['status'], 'partial')
        self.assertEqual(returned['failure'], 'budget')
        self.assertIn('Example evidence', returned['result'])
        self.assertEqual(returned['sources'], [url])
        self.assertNotIn('tools', client.chat.completions.create.call_args.kwargs)
        fetch.assert_called_once()
