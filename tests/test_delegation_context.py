"""Routing and context boundaries: use fake API replies, never a live provider."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from omyds import security, storage
from omyds.app import conversation
from omyds.chat import run_turn
from omyds.context import validate_messages
from omyds.local_display import show_file
from omyds.permissions import Mode
from omyds.scout_files import ScoutFiles
from omyds.subagents import DelegateTaskTool, run_scout
from omyds.task_policy import TaskPolicy, TaskBudget
from omyds.task_results import compact_result, shorten_report
from omyds.tool_executor import ToolExecutor
from omyds.tools import AVAILABLE_TOOLS
from test_regressions import UI, call, reply
from test_scout import scout_call


class DelegationContextTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.workspace = self.root / 'workspace'
        self.workspace.mkdir()
        (self.workspace / 'note.txt').write_text('PRIVATE_FILE_BODY\n' * 100)
        for obj, key, value in (
            (security, 'ALLOWED_ROOT', self.workspace),
            (storage, 'MEMORY_FILE', self.root / 'memory.md'),
            (storage, 'SESSIONS_DIR', self.root / 'sessions'),
        ):
            p = patch.object(obj, key, value)
            p.start()
            self.addCleanup(p.stop)
        self.ui = UI()

    def client(self, responses):
        client = Mock()
        client.with_options.return_value = client
        client.chat.completions.create.side_effect = responses
        return client

    def files(self, paths=None, denied=()):
        policy = TaskPolicy.create(self.workspace, paths or ['.'], denied)
        files = ScoutFiles(policy, TaskBudget(policy))
        self.addCleanup(files.close)
        return files

    def test_default_blocks_forged_direct_calls_in_every_permission_mode(self):
        for mode in Mode:
            parent = ToolExecutor(AVAILABLE_TOOLS, self.ui, mode)
            parent.web_enabled = True
            parent.tools['delegate_task'] = DelegateTaskTool(Mock(), {}, parent, self.ui)
            self.assertEqual([s['function']['name'] for s in parent.schemas], ['delegate_task'])
            for tool in AVAILABLE_TOOLS:
                with self.subTest(mode=mode, tool=tool.name), patch.object(tool, 'run') as run:
                    result = parent.execute(call(tool.name, {'path': 'note.txt', 'host': True}))
                    self.assertIn('委派模式禁止', result)
                    run.assert_not_called()

    def test_model_cannot_enable_direct_through_delegate_arguments(self):
        parent = ToolExecutor(AVAILABLE_TOOLS, self.ui)
        client = self.client([])
        parent.tools['delegate_task'] = DelegateTaskTool(client, {}, parent, self.ui)
        result = parent.execute(call('delegate_task', {
            'task': 'read', 'requested_paths': ['note.txt'], 'direct': True}))
        self.assertIn('不支持参数', result)
        self.assertFalse(parent.direct)
        client.chat.completions.create.assert_not_called()

    def test_switches_keep_history_and_routing_is_independent(self):
        client = self.client([reply(content='ok')] * 5)
        ui = UI(['one', '/direct on', 'two', '/danger-full', 'three', '/direct off',
                 '/web on', 'four', '/safe', '/direct invalid', '/direct status', 'five', 'exit', 'n'])
        messages = [{'role': 'system', 'content': 'PERSONAL_CONTEXT'}]
        with patch('omyds.app.host_execution_error', return_value=None):
            conversation(ui, client, {'model': 'test'}, messages, None)
        requests = client.chat.completions.create.call_args_list
        for index, request in enumerate(requests):
            self.assertEqual(sum(m['role'] == 'user' for m in request.kwargs['messages']), index + 1)
            self.assertIn('PERSONAL_CONTEXT', str(request.kwargs['messages']))
            names = [t['function']['name'] for t in request.kwargs['tools']]
            self.assertIn('read_file', names)
            self.assertIn('write_file', names)
            validate_messages(request.kwargs['messages'])
        self.assertTrue(any("自动路由" in line for line in ui.output))
        # Reloading the same history starts delegated again, with no loss of history.
        client = self.client([reply(content='ok')])
        conversation(UI(['six', 'exit', 'n']), client, {'model': 'test'}, messages, None)
        self.assertEqual({t['function']['name'] for t in client.chat.completions.create.call_args.kwargs['tools']},
                         {'delegate_task', 'read_file', 'write_file', 'run_command'})

    def test_local_display_never_calls_api_or_changes_history_or_memory(self):
        storage.MEMORY_FILE.write_text('PRIVATE_MEMORY')
        messages = [{'role': 'user', 'content': 'previous'}, {'role': 'assistant', 'content': 'answer'}]
        before = copy.deepcopy(messages)
        client = self.client([])
        ui = UI(['/show-file note.txt', 'exit'])
        conversation(ui, client, {'model': 'test'}, messages, None)
        client.chat.completions.create.assert_not_called()
        self.assertEqual(messages, before)
        self.assertEqual(storage.MEMORY_FILE.read_text(), 'PRIVATE_MEMORY')
        self.assertIn((self.workspace / 'note.txt').read_text(), ui.output)

    def test_local_display_uses_readonly_scope_and_size_checks(self):
        outside = self.root / 'outside.txt'
        outside.write_text('OUTSIDE')
        (self.workspace / 'link').symlink_to(outside)
        (self.workspace / 'config.toml').write_text('SECRET')
        (self.workspace / 'large.txt').write_text('X' * 65537)
        for path in ('../outside.txt', str(outside), 'link', 'config.toml', 'large.txt', '.'):
            with self.subTest(path=path), self.assertRaises((OSError, ValueError)):
                show_file(self.ui, self.workspace, path)
        self.assertFalse(self.ui.output)

    def test_serialized_report_bound_includes_escaping_sources_and_errors(self):
        for text in ('字' * 9000, '\x00' * 9000, '\\"\n' * 9000):
            result = compact_result({'task_id': 't' * 80, 'status': 'completed', 'report': text,
                                     'evidence': ['a' * 4000] * 40, 'usage': {'prompt_tokens': 99}})
            self.assertLessEqual(len(result), 1200)
            value = json.loads(result)
            self.assertEqual(value['status'], 'partial')
            self.assertTrue(value['truncated'])
            self.assertLessEqual(len(value['result']), 600)
            self.assertNotIn('usage', value)
        parent = ToolExecutor(AVAILABLE_TOOLS, self.ui)
        parent.tools['delegate_task'] = DelegateTaskTool(self.client([]), {}, parent, self.ui)
        error = parent.execute(call('delegate_task', {'task': 'read', 'requested_paths': ['x' * 4000]}))
        self.assertLessEqual(len(error), 1200)
        self.assertEqual(json.loads(error)['status'], 'failed')

    def test_full_report_stays_in_audit_and_small_reports_stay_complete(self):
        policy = TaskPolicy.create(self.workspace, ['note.txt'])
        result = run_scout(self.client([reply(content='R' * 5000)]), {'model': 'test'}, 'read', policy, self.ui)
        record = json.loads(Path(result['log_path']).read_text())
        self.assertEqual(record['report'], 'R' * 5000)
        self.assertEqual(json.loads(compact_result(result))['status'], 'partial')
        short = json.loads(compact_result({'status': 'completed', 'report': 'done', 'evidence': ['note.txt']}))
        self.assertEqual(short['result'], 'done')
        self.assertFalse(short['truncated'])
        self.assertEqual(short['status'], 'completed')

    def test_directory_listing_is_shallow_paginated_and_does_not_read_contents(self):
        (self.workspace / 'a').mkdir()
        (self.workspace / 'a' / 'nested').write_text('HIDDEN_CONTENT')
        files = self.files()
        first = json.loads(files.list_directory('.', limit=1))
        self.assertEqual(first['entries'], [{'name': 'a', 'type': 'directory'}])
        self.assertEqual(first['next_offset'], 1)
        # Pagination is a task-local snapshot, not a changing view of the directory.
        (self.workspace / 'b').write_text('new')
        second = json.loads(files.list_directory('.', offset=1))
        self.assertEqual(second['entries'], [{'name': 'note.txt', 'type': 'file'}])
        self.assertIsNone(second['next_offset'])
        self.assertEqual(files.budget.read_bytes, 0)
        self.assertEqual(files.evidence, {'.'})

    def test_directory_listing_filters_secrets_denials_and_never_follows_links(self):
        (self.workspace / '.env').write_text('SECRET')
        (self.workspace / 'link').symlink_to(self.root, target_is_directory=True)
        files = self.files(denied=[self.workspace / 'note.txt'])
        result = json.loads(files.list_directory('.'))
        self.assertEqual(result['entries'], [{'name': 'link', 'type': 'symlink'}])
        self.assertEqual(result['skipped'], 2)
        self.assertIn('未完成', files.execute(scout_call('list_directory', {'path': 'link'})))
        scoped = self.files(['note.txt'])
        self.assertIn('授权范围', scoped.execute(scout_call('list_directory', {'path': '.'})))

    def test_directory_invalid_arguments_and_traversal_cap(self):
        files = self.files()
        for args in ({'path': '.', 'offset': -1}, {'path': '.', 'limit': True},
                     {'path': '.', 'limit': 101}, {'path': 'note.txt'}, {'path': '.', 'host': True}):
            self.assertIn('未完成', files.execute(scout_call('list_directory', args)))
        for i in range(2001):
            (self.workspace / str(i)).touch()
        result = json.loads(files.list_directory('.'))
        self.assertTrue(result['scan_limited'])
        self.assertEqual(files.budget.read_bytes, 0)

    def test_long_directory_names_have_bounded_pages_without_losing_entries(self):
        for i in range(80):
            (self.workspace / (str(i).zfill(2) + 'x' * 240)).touch()
        files = self.files()
        names, offset = [], 0
        while offset is not None:
            packed = files.list_directory('.', offset=offset, limit=100)
            self.assertLessEqual(len(packed), 7500)
            page = json.loads(packed)
            names.extend(e['name'] for e in page['entries'])
            next_offset = page['next_offset']
            self.assertTrue(next_offset is None or next_offset > offset)
            offset = next_offset
        self.assertEqual(len(names), 81)
        self.assertEqual(len(set(names)), 81)

    def test_real_trial_flow_does_not_refill_parent_with_raw_file(self):
        snapshots = []
        responses = iter([
            reply([call('delegate_task', {'task': 'summarize note', 'requested_paths': ['note.txt']})]),
            reply([scout_call()]), reply(content='note.txt describes a test.'),
            reply([call('read_file', {'path': 'note.txt'}, id='verify')]),
            reply(content='This is a test note.'),
        ])
        def respond(**kwargs):
            snapshots.append(copy.deepcopy(kwargs))
            return next(responses)
        client = self.client([])
        client.chat.completions.create.side_effect = respond
        parent = ToolExecutor(AVAILABLE_TOOLS, self.ui)
        parent.tools['delegate_task'] = DelegateTaskTool(client, {'model': 'test'}, parent, self.ui)
        messages = [{'role': 'system', 'content': 'PRIVATE_PERSONALITY'}]
        self.assertTrue(run_turn(client, {'model': 'test'}, messages, parent, self.ui, 'read note'))
        self.assertNotIn('PRIVATE_PERSONALITY', str(snapshots[2]['messages']))
        self.assertIn('PRIVATE_FILE_BODY', str(snapshots[2]['messages']))
        self.assertNotIn('PRIVATE_FILE_BODY', str(messages))
        self.assertIn('委派模式禁止', str(messages))
        self.assertIn('note.txt describes a test.', str(messages))
        validate_messages(messages)

    def test_child_can_list_without_read_errors_or_content_reads(self):
        client = self.client([reply([scout_call('list_directory', {'path': '.'})]),
                              reply(content='note.txt is the only visible entry.')])
        policy = TaskPolicy.create(self.workspace, ['.'])
        result = run_scout(client, {'model': 'test'}, 'list root', policy, self.ui)
        record = json.loads(Path(result['log_path']).read_text())
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(record['read_bytes'], 0)
        self.assertEqual(record['blocked_calls'], 0)

    def test_truncation_keeps_sentence_end_and_marks_incomplete(self):
        for sentence in ('这是完整的一句。', '他说：“这是一句。”', 'This is a sentence. ', '第一行\n'):
            with self.subTest(sentence=sentence):
                report = sentence + '未完' * 600
                value = json.loads(compact_result({'report': report, 'status': 'completed'}))
                self.assertEqual(value['result'], sentence.rstrip() + '…')
                self.assertEqual(value['status'], 'partial')
                self.assertEqual(value['truncation'], ['report_limit'])
        self.assertEqual(shorten_report('no punctuation', 5), 'no p…')
        self.assertEqual(shorten_report('abc', 0), '')
        self.assertEqual(shorten_report('金额 3.14 后面很长', 8), '金额 3.14…')

    def test_short_report_with_many_sources_has_distinct_reason(self):
        value = json.loads(compact_result({'report': '完整结论。', 'status': 'completed',
                                          'evidence': [str(i) for i in range(8)]}))
        self.assertEqual(value['result'], '完整结论。')
        self.assertEqual(value['truncation'], ['sources_limit'])
        self.assertEqual(value['status'], 'partial')

    def test_json_escape_overhead_is_a_separate_limit(self):
        packed = compact_result({'report': '\x00' * 590, 'status': 'completed'})
        value = json.loads(packed)
        self.assertLessEqual(len(packed), 1200)
        self.assertEqual(value['truncation'], ['result_limit'])
        self.assertTrue(value['result'].endswith('…'))

    def test_returned_status_agrees_with_terminal_and_audit_without_extra_api(self):
        client = self.client([reply(content='完整的一句。' + '长' * 800)])
        parent = ToolExecutor(AVAILABLE_TOOLS, self.ui)
        delegate = DelegateTaskTool(client, {'model': 'test'}, parent, self.ui)
        packed = delegate.run({'task': 'read', 'requested_paths': ['note.txt']})
        value = json.loads(packed)
        record = json.loads((self.root / 'tasks' / (value['task_id'] + '.json')).read_text())
        self.assertEqual(record['returned_result'], value)
        self.assertEqual(value['status'], 'partial')
        self.assertGreater(len(record['report']), 600)
        self.assertTrue(any('回传 partial' in line for line in self.ui.output))
        self.assertTrue(any('正文超限' in line for line in self.ui.output))
        self.assertFalse(any('completed' in line for line in self.ui.output))
        self.assertEqual(client.chat.completions.create.call_count, 1)

    def test_provider_length_is_flagged_even_for_short_report(self):
        response = reply(content='unfinished')
        response.choices[0].finish_reason = 'length'
        client = self.client([response])
        parent = ToolExecutor(AVAILABLE_TOOLS, self.ui)
        value = json.loads(DelegateTaskTool(client, {'model': 'test'}, parent, self.ui).run(
            {'task': 'read', 'requested_paths': ['note.txt']}))
        self.assertTrue(value['truncated'])
        self.assertEqual(value['truncation'], ['model_output_limit'])
        self.assertEqual(value['status'], 'partial')
        self.assertTrue(any('模型输出未完成' in line for line in self.ui.output))

    def test_direct_danger_parent_cannot_grant_write_to_child(self):
        client = self.client([
            reply([scout_call('write_file', {'path': 'evil.txt', 'content': 'EVIL'})]),
            reply(content='没有写入权限。'),
        ])
        parent = ToolExecutor(AVAILABLE_TOOLS, self.ui, Mode.DANGER_FULL, direct=True)
        parent.tools['delegate_task'] = DelegateTaskTool(client, {'model': 'test'}, parent, self.ui)
        value = json.loads(parent.execute(call('delegate_task', {'task': 'try writing', 'requested_paths': ['.']})))
        self.assertEqual(value['status'], 'partial')
        self.assertFalse((self.workspace / 'evil.txt').exists())
        self.assertFalse(value['truncated'])
        self.assertEqual(value['truncation'], [])
        record = json.loads((self.root / 'tasks' / (value['task_id'] + '.json')).read_text())
        self.assertEqual(record['blocked_calls'], 1)
