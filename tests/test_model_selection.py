"""Tests for install-time lightweight model selection, persistence, self-healing and fallback."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tide.core.clients import execution_context, execution_settings
from tide.core.model_selection import (
    eligible_catalog_models,
    list_catalog_models,
    read_auto_model,
    reset_selection_attempts,
    save_auto_model,
    select_lightweight_model,
)
from tide.core.providers import DEFAULT_CODEX_MODEL, ModelClient, ensure_provider_model
from tide.core.settings import DEFAULTS


class ModelSelectionTests(unittest.TestCase):
    def setUp(self):
        reset_selection_attempts()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(reset_selection_attempts)
        self.root = Path(self.tmp.name)

    def test_catalog_filtering_removes_hidden_plugin_and_restricted_entries(self):
        raw = [
            {'id': 'hidden-fast', 'hidden': True, 'displayName': 'Hidden'},
            {'id': 'aime_pc_llm_proxy_plugin', 'configName': None, 'modelFamily': 'generic'},
            {'id': 'quota-capped', 'configName': 'quota-capped',
             'businessMetadata': {'is_internal_usage_limit': True}},
            {'id': 'l4-only', 'configName': 'l4-only',
             'businessMetadata': {'is_l4_repo_restricted': True}},
            {'id': 'image-only', 'inputModalities': ['image']},
            {'id': 'Doubao-Seed-Code', 'configName': 'Doubao-Seed-Code',
             'modelFamily': 'seed', 'isDefault': True, 'description': '116K context window.'},
            {'id': 'deepseek-v4.1-flash', 'configName': 'deepseek-v4.1-flash',
             'modelFamily': 'deepseek', 'description': 'Fast model.',
             'businessMetadata': {'load': {'load_percent': 25}}},
        ]
        filtered = eligible_catalog_models(raw)
        self.assertEqual([item['id'] for item in filtered],
                         ['Doubao-Seed-Code', 'deepseek-v4.1-flash'])
        self.assertTrue(filtered[0]['isDefault'])
        self.assertEqual(filtered[1]['loadPercent'], 25)

    def test_llm_ranking_strict_enum_probe_fallback_and_per_provider_persistence(self):
        catalog = [
            {'id': 'flagship-default', 'displayName': 'Flagship', 'description': 'Default', 'isDefault': True},
            {'id': 'broken-flash', 'displayName': 'Broken Flash', 'description': 'Fast', 'isDefault': False},
            {'id': 'working-flash', 'displayName': 'Working Flash', 'description': 'Fast and affordable', 'isDefault': False},
        ]
        calls = []

        def runner(model, prompt, schema, seconds):
            calls.append((model, schema))
            if 'candidates' in schema.get('properties', {}):
                self.assertEqual(schema['properties']['candidates']['items']['enum'],
                                 ['flagship-default', 'broken-flash', 'working-flash'])
                return {'candidates': ['broken-flash', 'working-flash']}, model, {}
            if model == 'broken-flash':
                raise RuntimeError('No access to broken-flash')
            return {'ok': True}, model, {'output_tokens': 5, 'reasoning_output_tokens': 0}

        with patch('tide.core.model_selection.traex_executable', return_value='/bin/traex'), \
             patch('tide.core.model_selection.list_catalog_models', return_value=catalog) as list_mock:
            selected = select_lightweight_model(self.root, DEFAULTS, 'traex', runner)
            # Second call hits persisted auto-models.json with zero subprocess/model work.
            cached = select_lightweight_model(self.root, DEFAULTS, 'traex',
                                              lambda *a: self.fail('unexpected runner call'))
        self.assertEqual(list_mock.call_count, 1)
        self.assertEqual(selected['model'], 'working-flash')
        self.assertEqual(cached['model'], 'working-flash')
        self.assertEqual([c[0] for c in calls], ['flagship-default', 'broken-flash', 'working-flash'])

        # Selecting for Codex preserves the TraeX entry independently.
        save_auto_model(self.root, 'codex', {'model': 'gpt-7-mini', 'selectedAt': 1.0, 'source': 'catalog_llm'})
        self.assertEqual(read_auto_model(self.root, 'traex')['model'], 'working-flash')
        self.assertEqual(read_auto_model(self.root, 'codex')['model'], 'gpt-7-mini')

    def test_probe_skips_heavy_forced_reasoning_when_lighter_candidate_succeeds(self):
        catalog = [
            {'id': 'heavy-thinker', 'displayName': 'Thinker', 'description': '', 'isDefault': True},
            {'id': 'true-flash', 'displayName': 'Flash', 'description': '', 'isDefault': False},
        ]

        def runner(model, prompt, schema, seconds):
            if 'candidates' in schema.get('properties', {}):
                return {'candidates': ['heavy-thinker', 'true-flash']}, model, {}
            if model == 'heavy-thinker':
                return {'ok': True}, model, {'reasoning_output_tokens': 3200}
            return {'ok': True}, model, {'reasoning_output_tokens': 0}

        with patch('tide.core.model_selection.codex_executable', return_value='/bin/codex'), \
             patch('tide.core.model_selection.list_catalog_models', return_value=catalog):
            selected = select_lightweight_model(self.root, DEFAULTS, 'codex', runner)
        self.assertEqual(selected['model'], 'true-flash')

    def test_selection_failures_fall_back_to_current_codex_and_traex_methods(self):
        # 1. Catalog empty / failed -> returns None and leaves auto-models.json absent.
        with patch('tide.core.model_selection.codex_executable', return_value='/bin/codex'), \
             patch('tide.core.model_selection.list_catalog_models', return_value=[]):
            self.assertIsNone(ensure_provider_model(self.root, DEFAULTS, 'codex'))
        # 2. Selector LLM call fails -> returns None.
        catalog = [
            {'id': 'm1', 'displayName': 'M1', 'description': '', 'isDefault': True},
            {'id': 'm2', 'displayName': 'M2', 'description': '', 'isDefault': False},
        ]
        with patch('tide.core.model_selection.traex_executable', return_value='/bin/traex'), \
             patch('tide.core.model_selection.list_catalog_models', return_value=catalog):
            self.assertIsNone(select_lightweight_model(
                self.root, DEFAULTS, 'traex', lambda *a: (_ for _ in ()).throw(RuntimeError('timeout'))))
        self.assertFalse((self.root / 'auto-models.json').exists())

        # Verify Codex falls back to DEFAULT_CODEX_MODEL ('gpt-6-luna').
        codex_cfg = execution_settings(DEFAULTS, {'execution': execution_context('codex')}, self.root)
        self.assertEqual(ModelClient(codex_cfg).settings['model'], DEFAULT_CODEX_MODEL)

        # Verify TraeX falls back to top-level model in $TRAE_HOME/traecli.toml.
        trae_dir = self.root / 'trae-home'
        trae_dir.mkdir()
        (trae_dir / 'traecli.toml').write_text('model = "Fallback-Toml-Model"\n[mcp]\nmodel = "ignored"\n')
        seen_args = []

        def fake_popen(args, **kwargs):
            seen_args.append(args)
            Path(args[args.index('--output-last-message') + 1]).write_text('{"ready":true}')
            return Mock(returncode=0, stdout=io.StringIO(''), stderr=io.StringIO(''), poll=lambda: 0)

        trae_cfg = execution_settings(DEFAULTS, {'execution': execution_context('trae')}, self.root)
        with patch('tide.core.providers.traex_executable', return_value='/bin/traex'), \
             patch('tide.core.providers.trae_home', return_value=trae_dir), \
             patch('tide.core.providers.subprocess.Popen', side_effect=fake_popen):
            out, used_model, _ = ModelClient(trae_cfg)._traex('probe', {'type': 'object'})
        self.assertEqual(out, {'ready': True})
        self.assertEqual(used_model, 'Fallback-Toml-Model')
        self.assertIn('Fallback-Toml-Model', seen_args[0])

    def test_explicit_user_model_override_always_wins(self):
        save_auto_model(self.root, 'codex', {'model': 'auto-picked-mini', 'selectedAt': 1.0, 'source': 'catalog_llm'})
        explicit = {**DEFAULTS, 'provider': 'codex', 'model': 'user-chosen-model'}
        cfg = execution_settings(explicit, {'execution': execution_context('codex')}, self.root)
        with patch('tide.core.model_selection.select_lightweight_model',
                   side_effect=AssertionError('explicit model must skip auto selection')):
            self.assertIsNone(ensure_provider_model(self.root, cfg, 'codex'))
        client = ModelClient(cfg)
        self.assertEqual(client.settings['model'], 'user-chosen-model')
        self.assertFalse(client.settings.get('_autoSelectedModel'))

    def test_retired_auto_model_self_heals_once_and_falls_back_if_reselection_fails(self):
        save_auto_model(self.root, 'codex', {'model': 'retired-old-luna', 'selectedAt': 1.0, 'source': 'catalog_llm'})
        cfg = execution_settings(DEFAULTS, {'execution': execution_context('codex')}, self.root)
        attempted_models = []
        not_found_event = json.dumps({'type': 'turn.failed', 'error': {'message': 'model_not_found'}})

        def fake_popen(args, **kwargs):
            chosen = args[args.index('--model') + 1]
            attempted_models.append(chosen)
            if chosen == 'retired-old-luna':
                return Mock(returncode=1, stdout=io.StringIO(not_found_event + '\n'),
                            stderr=io.StringIO(''), poll=lambda: 1)
            Path(args[args.index('--output-last-message') + 1]).write_text('{"healed":true}')
            return Mock(returncode=0, stdout=io.StringIO(''), stderr=io.StringIO(''), poll=lambda: 0)

        with patch('tide.core.providers.codex_executable', return_value='/bin/codex'), \
             patch('tide.core.providers.ensure_provider_model',
                   side_effect=lambda d, s, p, force=False, executable=None: save_auto_model(d, p, {'model': 'gpt-7-luna', 'selectedAt': 2.0})), \
             patch('tide.core.providers.subprocess.Popen', side_effect=fake_popen):
            out, used_model, _ = ModelClient(cfg)._codex('hello', {'type': 'object'})
        self.assertEqual(out, {'healed': True})
        self.assertEqual(used_model, 'gpt-7-luna')
        self.assertEqual(attempted_models, ['retired-old-luna', 'gpt-7-luna'])
        self.assertEqual(read_auto_model(self.root, 'codex')['model'], 'gpt-7-luna')

        # If re-selection itself fails, self-healing still falls back to DEFAULT_CODEX_MODEL.
        save_auto_model(self.root, 'codex', {'model': 'retired-old-luna', 'selectedAt': 1.0, 'source': 'catalog_llm'})
        attempted_models.clear()
        with patch('tide.core.providers.codex_executable', return_value='/bin/codex'), \
             patch('tide.core.providers.ensure_provider_model', return_value=None), \
             patch('tide.core.providers.subprocess.Popen', side_effect=fake_popen):
            out, used_model, _ = ModelClient(cfg)._codex('hello', {'type': 'object'})
        self.assertEqual(out, {'healed': True})
        self.assertEqual(used_model, DEFAULT_CODEX_MODEL)
        self.assertEqual(attempted_models, ['retired-old-luna', DEFAULT_CODEX_MODEL])

    def test_lazy_first_cli_call_selects_once_and_non_app_server_stub_never_blocks(self):
        import sys
        stub = self.root / 'stub-codex'
        stub.write_text('#!' + sys.executable + '\nimport sys\n_ = sys.stdin.read()\nsys.exit(1)\n')
        stub.chmod(0o755)
        # Stub reading stdin until EOF returns [] immediately via stdin=DEVNULL help probe.
        self.assertEqual(list_catalog_models(str(stub), 'codex', timeout=2), [])

        cfg = execution_settings(DEFAULTS, {'execution': execution_context('codex')}, self.root)
        seen_models = []

        def fake_popen(args, **kwargs):
            seen_models.append(args[args.index('--model') + 1])
            Path(args[args.index('--output-last-message') + 1]).write_text('{"ok":true}')
            return Mock(returncode=0, stdout=io.StringIO(''), stderr=io.StringIO(''), poll=lambda: 0)

        with patch('tide.core.providers.codex_executable', return_value='/bin/codex'), \
             patch('tide.core.providers.ensure_provider_model',
                   side_effect=lambda d, s, p, force=False, executable=None: save_auto_model(d, p, {'model': 'gpt-7-flash', 'selectedAt': 3.0})) as ensure_mock, \
             patch('tide.core.providers.subprocess.Popen', side_effect=fake_popen):
            out1, used1, _ = ModelClient(cfg)._codex('first', {'type': 'object'})
            out2, used2, _ = ModelClient(cfg)._codex('second', {'type': 'object'})
        self.assertEqual((out1, used1), ({'ok': True}, 'gpt-7-flash'))
        self.assertEqual((out2, used2), ({'ok': True}, 'gpt-7-flash'))
        self.assertEqual(ensure_mock.call_count, 1)
        self.assertEqual(seen_models, ['gpt-7-flash', 'gpt-7-flash'])

    def test_prefers_light_reasoning_model_over_unbounded_high_reasoning_and_refreshes_stale_policy(self):
        # Legacy v1 auto-models.json without policyVersion is treated as stale and refreshed.
        (self.root / 'auto-models.json').write_text(json.dumps({
            'formatVersion': 1,
            'providers': {
                'traex': {'model': 'Seed-2.1-Turbo', 'selectedAt': 1.0, 'source': 'catalog_llm'},
            },
        }), encoding='utf-8')
        self.assertIsNone(read_auto_model(self.root, 'traex'))

        catalog = [
            {'id': 'Seed-2.1-Turbo', 'displayName': 'Seed-2.1-Turbo',
             'description': 'support reasoning.', 'isDefault': False,
             'defaultReasoningEffort': 'high', 'loadPercent': 82},
            {'id': 'deepseek-v4.1-flash', 'displayName': 'DeepSeek-V4.1-Flash',
             'description': 'support reasoning.', 'isDefault': False,
             'defaultReasoningEffort': 'max', 'supportedReasoningEfforts': ['low', 'medium', 'high', 'max'],
             'loadPercent': 92},
            {'id': 'Seed-Code', 'displayName': 'Seed-Code', 'description': 'default',
             'isDefault': True, 'defaultReasoningEffort': 'none'},
        ]
        probed = []

        def runner(model, prompt, schema, seconds):
            if 'candidates' in schema.get('properties', {}):
                # Even if selector ranks Seed-2.1-Turbo #1, deterministic light-reasoning priority promotes deepseek-v4.1-flash.
                return {'candidates': ['Seed-2.1-Turbo', 'deepseek-v4.1-flash']}, model, {}
            probed.append(model)
            return {'ok': True}, model, {'output_tokens': 20, 'reasoning_output_tokens': 0}

        with patch('tide.core.model_selection.traex_executable', return_value='/bin/traex'), \
             patch('tide.core.model_selection.list_catalog_models', return_value=catalog):
            selected = select_lightweight_model(self.root, DEFAULTS, 'traex', runner)
        self.assertEqual(selected['model'], 'deepseek-v4.1-flash')
        self.assertEqual(probed, ['deepseek-v4.1-flash'])
        self.assertGreaterEqual(selected.get('policyVersion', 0), 3)
        self.assertEqual(read_auto_model(self.root, 'traex')['model'], 'deepseek-v4.1-flash')

    def test_prefers_stable_lightweight_model_over_beta_model_and_refreshes_v2_policy(self):
        (self.root / 'auto-models.json').write_text(json.dumps({
            'formatVersion': 1,
            'providers': {
                'traex': {'model': 'gpt-6.1-sol', 'selectedAt': 2.0, 'source': 'catalog_llm', 'policyVersion': 2},
            },
        }), encoding='utf-8')
        self.assertIsNone(read_auto_model(self.root, 'traex'))

        catalog = [
            {'id': 'gpt-6.1-sol', 'displayName': 'GPT-6.1-Sol',
             'description': 'support reasoning, beta.', 'isDefault': False,
             'defaultReasoningEffort': 'medium', 'supportedReasoningEfforts': ['low', 'medium', 'high'],
             'loadPercent': 92},
            {'id': 'deepseek-v4.1-flash', 'displayName': 'DeepSeek-V4.1-Flash',
             'description': 'support reasoning.', 'isDefault': False,
             'defaultReasoningEffort': 'max', 'supportedReasoningEfforts': ['low', 'medium', 'high', 'max'],
             'loadPercent': 92},
        ]
        probed = []

        def runner(model, prompt, schema, seconds):
            if 'candidates' in schema.get('properties', {}):
                return {'candidates': ['gpt-6.1-sol', 'deepseek-v4.1-flash']}, model, {}
            probed.append(model)
            return {'ok': True}, model, {'output_tokens': 16, 'reasoning_output_tokens': 0}

        with patch('tide.core.model_selection.traex_executable', return_value='/bin/traex'), \
             patch('tide.core.model_selection.list_catalog_models', return_value=catalog):
            selected = select_lightweight_model(self.root, DEFAULTS, 'traex', runner)
        self.assertEqual(selected['model'], 'deepseek-v4.1-flash')
        self.assertEqual(probed, ['deepseek-v4.1-flash'])
        self.assertEqual(selected.get('policyVersion'), 3)

    def test_flaky_default_selector_retries_with_preferred_catalog_model(self):
        catalog = [
            {'id': 'flaky-default-code', 'displayName': 'Flaky Code', 'description': 'Code model',
             'isDefault': True, 'defaultReasoningEffort': 'none'},
            {'id': 'deepseek-v4.1-flash', 'displayName': 'DeepSeek-V4.1-Flash',
             'description': 'Fast model.', 'isDefault': False,
             'supportedReasoningEfforts': ['low', 'medium', 'high']},
        ]
        selector_calls = []

        def runner(model, prompt, schema, seconds):
            if 'candidates' in schema.get('properties', {}):
                selector_calls.append(model)
                if model == 'flaky-default-code':
                    raise RuntimeError('Invalid structured response')
                return {'candidates': ['deepseek-v4.1-flash']}, model, {}
            return {'ok': True}, model, {'output_tokens': 10, 'reasoning_output_tokens': 0}

        with patch('tide.core.model_selection.traex_executable', return_value='/bin/traex'), \
             patch('tide.core.model_selection.list_catalog_models', return_value=catalog):
            selected = select_lightweight_model(self.root, DEFAULTS, 'traex', runner)
        self.assertEqual(selector_calls, ['flaky-default-code', 'deepseek-v4.1-flash'])
        self.assertEqual(selected['model'], 'deepseek-v4.1-flash')


if __name__ == '__main__':
    unittest.main()
