"""Create extra tasks against real files while exercising reload/recovery orchestration."""
from copy import deepcopy
from datetime import datetime
import importlib
import json
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import AsyncMock, patch

import yaml
import test_family_service as fixtures


class TaskCreationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await fixtures.FamilyServiceTests.asyncSetUp(self)
        fake_dt = SimpleNamespace(now=lambda: datetime(2026, 11, 4, 12))
        self.enterContext(patch.dict(sys.modules, {'homeassistant.util': fixtures.module('homeassistant.util', dt=fake_dt)}))
        self.module = importlib.import_module(self.component.__name__ + '.tasks')
        self.enterContext(patch.object(self.module, 'async_check_ha_config_file', AsyncMock(return_value=None)))
        self.tasks = self.module.TaskManager(self.manager)
        self.manager.tasks = self.tasks
        self.defaults = json.loads(self.tasks.defaults_file.read_text(encoding='utf-8'))
        self.states.async_set('input_number.household_temperature', 21.5)
        self.states.async_set('input_text.household_note', 'Keep this unrelated helper too')
        self.original_file = self.tasks.defaults_file.read_bytes()
        self.original_helpers = self.manager.snapshot()
        self.original_db = self.db.read_bytes()
        self.dynamic = set()
        self.events = []
        previous_service = self.manager.hass.services.async_call

        async def service(domain, name, data, blocking=False):
            self.events.append((domain, name, deepcopy(data)))
            if name == 'reload' and domain in ('input_number', 'input_text'):
                # Deliberately reset existing helpers to initial values, as HA can
                # do on reload, so the test must verify absolute restoration.
                for state in list(self.states.async_all(domain)):
                    if state.entity_id in self.dynamic:
                        self.states.data.pop(state.entity_id)
                    else:
                        self.states.async_set(state.entity_id, 0 if domain == 'input_number' else '')
                extra = yaml.safe_load(self.tasks.package_file.read_text(encoding='utf-8')) if self.tasks.package_file.exists() else {}
                for key in extra.get(domain, {}):
                    entity = domain + '.' + key
                    self.dynamic.add(entity)
                    self.states.async_set(entity, 0 if domain == 'input_number' else '')
            elif (domain, name) == ('homeassistant', 'update_entity'):
                defaults = json.loads(self.tasks.defaults_file.read_text(encoding='utf-8'))
                self.states.async_set('sensor.luf_task_defaults', len(defaults['tasks']), defaults)
                self.states.async_set('sensor.luf_task_catalog', len(defaults['tasks']), {'tasks': defaults['tasks']})
            else:
                await previous_service(domain, name, data, blocking)

        self.manager.hass.services.async_call = service
        self.states.async_set('sensor.luf_task_catalog', len(self.defaults['tasks']), {'tasks': self.defaults['tasks']})

    def payload(self, **changes):
        return dict(operation='create', request_id='aaaabbbb-cccc-dddd-eeee-ffffffffffff',
                    expected_revision=0, player_id='player1', name='Leer "otra" misión <b> & jugar',
                    xp=17, days=127, once=False) | changes

    async def request(self, **changes):
        return await self.tasks.handle(SimpleNamespace(data=self.payload(**changes)))

    def assert_preserved(self):
        self.assertEqual({key: self.states.get(key).state for key in self.original_helpers}, self.original_helpers)
        self.assertEqual(self.db.read_bytes(), self.original_db)
        after = json.loads(self.tasks.defaults_file.read_text(encoding='utf-8'))
        self.assertEqual(after['tasks'][:20], self.defaults['tasks'])
        self.assertEqual(self.states.get('input_boolean.luf_maintenance').state, 'off')
        self.assertEqual(self.states.get('input_number.household_temperature').state, '21.5')
        self.assertEqual(self.states.get('input_text.household_note').state, 'Keep this unrelated helper too')

    async def test_creation_appends_own_helpers_and_preserves_all_existing_progress_and_history(self):
        result = await self.request()
        self.assertTrue(result['ok'])
        self.assertEqual(result['task_id'], 'task21')
        task = result['task']
        self.assertEqual(task['valid_from'], '2026-11-04')
        self.assertEqual(task['entity'], 'input_number.luf_player1_task21_week')
        self.assertEqual(self.states.get(task['entity']).state, '0.0')
        extra = yaml.safe_load(self.tasks.package_file.read_text(encoding='utf-8'))
        for domain in ('input_number', 'input_text'):
            self.assertEqual(len(extra[domain]), 1)
            self.assertNotIn('initial', next(iter(extra[domain].values())))
        self.assert_preserved()
        self.assertFalse(self.tasks.pending_file.exists())
        self.assertTrue(list((self.app / 'backups').glob('*/task_files.json')))
        self.assertEqual(json.loads(self.tasks.defaults_file.read_text(encoding='utf-8'))['revision'], 1)

    async def test_preview_checks_allocation_but_writes_nothing_and_does_not_reload(self):
        result = await self.request(operation='preview')
        self.assertTrue(result['preview'])
        self.assertEqual(result['task_id'], 'task21')
        self.assertEqual(self.tasks.defaults_file.read_bytes(), self.original_file)
        self.assertFalse(self.tasks.package_file.exists())
        self.assertEqual(self.events, [])
        self.assert_preserved()

    async def test_same_attempt_is_idempotent_even_after_new_task_has_progress(self):
        first = await self.request()
        self.states.async_set(first['task']['entity'], 4)
        calls = len(self.events)
        retry = await self.request()
        self.assertTrue(retry['unchanged'])
        self.assertEqual(first['task_id'], retry['task_id'])
        self.assertEqual(self.states.get(first['task']['entity']).state, '4.0')
        self.assertEqual(len(self.events), calls)
        self.assertEqual(len(json.loads(self.tasks.defaults_file.read_text(encoding='utf-8'))['tasks']), 21)

    async def test_new_attempt_adds_second_task_without_overwriting_first(self):
        first = await self.request()
        self.states.async_set(first['task']['entity'], 4)
        second = await self.request(expected_revision=1, request_id='bbbbbbbb-cccc-dddd-eeee-ffffffffffff', player_id='player2')
        self.assertEqual(second['task_id'], 'task22')
        self.assertEqual(second['task']['entity'], 'input_number.luf_player2_task22_week')
        self.assertEqual(self.states.get(first['task']['entity']).state, '4.0')
        self.assert_preserved()

    async def test_invalid_or_stale_requests_never_write_or_reload(self):
        for changes in [dict(name=' '), dict(name='a' * 81), dict(name='one\ntwo'),
                        dict(xp=-1), dict(xp=101), dict(xp=True), dict(xp=2.5),
                        dict(days=128), dict(days=True), dict(once='no'),
                        dict(player_id='absent'), dict(request_id='../invalid'),
                        dict(expected_revision=1), dict(expected_revision=True)]:
            with self.subTest(changes=changes), self.assertRaises(RuntimeError):
                await self.request(**changes)
        self.assertEqual(self.tasks.defaults_file.read_bytes(), self.original_file)
        self.assertEqual(self.events, [])

    async def test_stale_parallel_form_does_not_overwrite_and_same_uuid_cannot_change_payload(self):
        await self.request()
        for changes in [dict(name='Different'), dict(request_id='bbbbbbbb-cccc-dddd-eeee-ffffffffffff')]:
            with self.subTest(changes=changes), self.assertRaises(RuntimeError):
                await self.request(**changes)
        self.assertEqual(len(json.loads(self.tasks.defaults_file.read_text(encoding='utf-8'))['tasks']), 21)

    async def test_orphan_helpers_are_not_reused_and_migrated_prefix_is_honored(self):
        self.manager.registry['players'][0]['entity_prefix'] = 'legacy_one'
        self.states.async_set('input_text.luf_legacy_one_active_week', '2026-W45')
        self.states.async_set('input_text.luf_task_config_task21', 'retained configuration')
        self.states.async_set('input_number.luf_legacy_one_task22_week', 3)
        result = await self.request()
        self.assertEqual(result['task_id'], 'task23')
        self.assertEqual(result['task']['entity'], 'input_number.luf_legacy_one_task23_week')
        self.assertEqual(self.states.get('input_text.luf_task_config_task21').state, 'retained configuration')
        self.assertEqual(self.states.get('input_number.luf_legacy_one_task22_week').state, '3.0')

    async def test_invalid_ha_configuration_rolls_files_and_helpers_back(self):
        self.module.async_check_ha_config_file.return_value = 'bad configuration'
        with self.assertRaisesRegex(RuntimeError, 'rechazó el alta'):
            await self.request()
        self.assertEqual(self.tasks.defaults_file.read_bytes(), self.original_file)
        self.assertFalse(self.tasks.package_file.exists())
        self.assertFalse(self.tasks.pending_file.exists())
        self.assert_preserved()

    async def test_reload_failure_recovers_same_identity_after_restart_without_duplicate(self):
        refresh = self.tasks.refresh
        self.tasks.refresh = AsyncMock(side_effect=RuntimeError('reload offline'))
        with self.assertRaisesRegex(RuntimeError, 'reload offline'):
            await self.request()
        self.assertTrue(self.tasks.pending_file.exists())
        self.assertEqual(self.states.get('input_boolean.luf_maintenance').state, 'on')
        self.tasks.refresh = refresh
        await self.tasks.recover()
        self.assert_preserved()
        self.assertEqual(len(json.loads(self.tasks.defaults_file.read_text(encoding='utf-8'))['tasks']), 21)
        retry = await self.request()
        self.assertTrue(retry['unchanged'])

    async def test_completed_journal_never_restores_stale_progress(self):
        maintenance = self.manager.maintenance
        async def fail_after_completion(enabled):
            await maintenance(enabled)
            if not enabled:
                raise RuntimeError('interrupted after resuming')
        self.manager.maintenance = fail_after_completion
        with self.assertRaisesRegex(RuntimeError, 'interrupted after resuming'):
            await self.request()
        pending = self.tasks.read_pending()
        self.assertEqual(pending['phase'], 'complete')
        self.states.async_set(pending['task']['entity'], 4)
        self.states.async_set('input_number.luf_player1_points_total', 555)
        self.manager.maintenance = maintenance
        await self.tasks.recover()
        self.assertEqual(self.states.get(pending['task']['entity']).state, '4.0')
        self.assertEqual(self.states.get('input_number.luf_player1_points_total').state, '555.0')

    async def test_weekly_close_maintenance_and_retired_players_block_addition(self):
        self.states.async_set('input_text.luf_player2_active_week', '2026-W44')
        with self.assertRaisesRegex(RuntimeError, 'cierre semanal'):
            await self.request()
        self.states.async_set('input_text.luf_player2_active_week', '2026-W45')
        self.states.async_set('input_boolean.luf_maintenance', 'on')
        with self.assertRaisesRegex(RuntimeError, 'mantenimiento'):
            await self.request()
        self.states.async_set('input_boolean.luf_maintenance', 'off')
        self.manager.registry['players'][0]['active'] = False
        with self.assertRaisesRegex(RuntimeError, 'jugador activo'):
            await self.request()
        self.assertEqual(self.tasks.defaults_file.read_bytes(), self.original_file)

    async def test_pending_recovery_rejects_other_payloads_or_external_file_edits(self):
        refresh = self.tasks.refresh
        self.tasks.refresh = AsyncMock(side_effect=RuntimeError('offline'))
        with self.assertRaises(RuntimeError):
            await self.request()
        self.tasks.refresh = refresh
        with self.assertRaisesRegex(RuntimeError, 'otros datos'):
            await self.request(name='Different')
        self.tasks.defaults_file.write_text('{}', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'ha cambiado'):
            await self.tasks.recover()
        self.assertTrue(self.tasks.pending_file.exists())
        self.assertEqual(self.states.get('input_boolean.luf_maintenance').state, 'on')

