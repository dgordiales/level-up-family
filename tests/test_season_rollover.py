"""Run the shipped rollover script against isolated HA-style helper states."""
import ast
from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

import jinja2
import yaml

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / 'config/packages/level_up_family/lf_season.yaml'


class Stopped(Exception):
    pass


class States:
    def __init__(self, values, domain=''):
        self.values, self.domain = values, domain

    def __call__(self, entity):
        return self.values.get(entity, 'unknown')

    def __getattr__(self, name):
        if not self.domain:
            return States(self.values, name)
        key = self.domain + '.' + name
        return SimpleNamespace(state=self.values[key]) if key in self.values else None


class Rollover:
    """Small interpreter for the HA actions used here; no database or HA access."""
    def __init__(self, today='2026-11-30T00:15:00'):
        self.now = datetime.fromisoformat(today)
        self.players = [dict(id='player1', entity_prefix='player1', active=True,
                             week_entity='input_text.luf_player1_active_week'),
                        dict(id='player2', entity_prefix='player2', active=True,
                             week_entity='input_text.luf_player2_active_week')]
        self.values = {
            'input_boolean.luf_maintenance': 'off',
            'input_text.luf_season_transition': 'unknown',
            'input_datetime.luf_season_start': '2026-11-02',
            'input_number.luf_season_number': '1.0',
            'input_text.luf_current_season': 'Season 1: The Origin',
            'sensor.luf_family': '2',
            'input_number.luf_player1_points_total': '2775',
            'input_number.luf_player2_points_total': '3054',
        }
        for p in self.players:
            prefix = p['entity_prefix']
            self.values['input_text.luf_' + prefix + '_last_applied_week'] = '2026-W48'
            self.values[p['week_entity']] = '2026-W49'
            self.values['script.luf_' + prefix + '_cerrar_semana'] = 'off'
        self.theme = dict(season_number=1, season_name='The Origin')
        self.calls = []
        self.fail_on = None
        self.delay_theme = False
        self.env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        def from_json(value, default=None):
            try:
                return json.loads(value)
            except (ValueError, TypeError):
                return default
        def strptime(value, fmt, default=None):
            try:
                return datetime.strptime(value, fmt)
            except (ValueError, TypeError):
                return default
        self.env.filters.update(from_json=from_json, to_json=json.dumps)
        self.env.globals.update(
            states=States(self.values), now=lambda: self.now, timedelta=timedelta,
            strptime=strptime,
            is_state=lambda e, value: self.values.get(e) == value,
            has_value=lambda e: self.values.get(e, 'unknown') not in ('unknown', 'unavailable'),
            state_attr=lambda e, key: self.players if (e, key) == ('sensor.luf_family', 'players')
            else self.theme.get(key) if e == 'sensor.luf_theme' else None)
        self.script = yaml.safe_load(PACKAGE.read_text(encoding='utf-8'))['script']['luf_advance_season']

    def render(self, value, context, native=False):
        if not isinstance(value, str):
            return value
        text = self.env.from_string(value).render(**context).strip()
        if native:
            try:
                return ast.literal_eval(text)
            except (ValueError, SyntaxError):
                pass
        return text

    def condition(self, item, context):
        if item['condition'] == 'state':
            return self.values.get(item['entity_id']) == item['state']
        return self.render(item['value_template'], context) == 'True'

    def sequence(self, steps, context):
        for step in steps:
            if 'condition' in step:
                if not self.condition(step, context):
                    raise Stopped()
            elif 'variables' in step:
                for key, value in step['variables'].items():
                    context[key] = self.render(value, context, native=True)
            elif 'if' in step:
                if all(self.condition(c, context) for c in step['if']):
                    self.sequence(step['then'], context)
            elif 'wait_template' in step:
                if self.render(step['wait_template'], context) != 'True':
                    raise Stopped()
            elif 'action' in step:
                service = step['action']
                entity = step['target']['entity_id']
                key = 'date' if service == 'input_datetime.set_datetime' else 'value'
                value = self.render(step['data'][key], context)
                if entity == self.fail_on or (self.fail_on == 'clear_journal'
                        and entity == 'input_text.luf_season_transition' and not value):
                    raise RuntimeError('Injected service failure')
                self.calls.append((service, entity, value))
                if service == 'input_number.set_value':
                    self.values[entity] = str(float(value))
                    if not self.delay_theme:
                        self.theme.update(season_number=int(float(value)),
                                          season_name='Season title ' + str(int(float(value))))
                elif service in ('input_text.set_value', 'input_datetime.set_datetime'):
                    self.values[entity] = value
                else:
                    raise AssertionError('Unexpected side effect: ' + service)
            else:
                raise AssertionError('Unimplemented HA action: ' + repr(step))

    def run(self):
        try:
            self.sequence(self.script['sequence'], {})
        except Stopped:
            pass


class SeasonRolloverTests(unittest.TestCase):
    def test_day_28_and_before_0015_do_not_advance(self):
        for day in ['2026-11-29T23:59:59', '2026-11-30T00:00:00', '2026-11-30T00:14:59']:
            with self.subTest(day=day):
                game = Rollover(day)
                game.run()
                self.assertEqual(game.calls, [])

    def test_first_run_and_repeat_preserve_player_data(self):
        game = Rollover()
        original = deepcopy(game.values)
        game.run()
        self.assertEqual(game.values['input_number.luf_season_number'], '2.0')
        self.assertEqual(game.values['input_datetime.luf_season_start'], '2026-11-30')
        self.assertEqual(game.values['input_text.luf_season_transition'], '')
        for key in original:
            if '_player' in key:
                self.assertEqual(game.values[key], original[key], key)
        before, calls = deepcopy(game.values), len(game.calls)
        game.run()
        self.assertEqual(game.values, before)
        self.assertEqual(len(game.calls), calls)

    def test_all_active_weekly_closes_must_be_complete_and_idle(self):
        bad_states = [
            ('input_text.luf_player2_last_applied_week', '2026-W47'),
            ('input_text.luf_player2_last_applied_week', 'unknown'),
            ('input_text.luf_player2_last_applied_week', 'oops'),
            ('input_text.luf_player2_active_week', '2026-W48'),
            ('script.luf_player2_cerrar_semana', 'on'),
        ]
        for key, value in bad_states:
            with self.subTest(key=key, value=value):
                game = Rollover()
                game.values[key] = value
                game.run()
                self.assertEqual(game.calls, [])

    def test_retired_players_do_not_block(self):
        game = Rollover()
        game.players[1]['active'] = False
        game.values['input_text.luf_player2_last_applied_week'] = '2025-W01'
        game.run()
        self.assertEqual(game.values['input_number.luf_season_number'], '2.0')

    def test_additional_players_use_registered_entity_prefix(self):
        game = Rollover()
        game.players.append(dict(id='player3', entity_prefix='legacy_three', active=True,
                                 week_entity='input_text.luf_legacy_three_active_week'))
        game.run()
        self.assertEqual(game.calls, [])
        game.values.update({
            'input_text.luf_legacy_three_active_week': '2026-W49',
            'input_text.luf_legacy_three_last_applied_week': '2026-W48',
            'script.luf_legacy_three_cerrar_semana': 'off'})
        game.run()
        self.assertEqual(game.values['input_number.luf_season_number'], '2.0')

    def test_partial_service_failure_and_restart_resume_the_same_transition(self):
        for failure in ['input_text.luf_current_season', 'input_datetime.luf_season_start', 'clear_journal']:
            with self.subTest(failure=failure):
                game = Rollover()
                game.fail_on = failure
                with self.assertRaises(RuntimeError):
                    game.run()
                pending = json.loads(game.values['input_text.luf_season_transition'])
                self.assertEqual(pending['number'], 2)
                self.assertEqual(pending['date'], '2026-11-30')
                restarted = Rollover('2026-11-30T03:00:00')
                restarted.values.update(game.values)
                restarted.run()
                self.assertEqual(restarted.values['input_number.luf_season_number'], '2.0')
                self.assertEqual(restarted.values['input_datetime.luf_season_start'], '2026-11-30')
                self.assertEqual(restarted.values['input_text.luf_season_transition'], '')

    def test_theme_timeout_keeps_journal_for_retry(self):
        game = Rollover()
        game.delay_theme = True
        game.run()
        self.assertTrue(game.values['input_text.luf_season_transition'])
        self.assertEqual(game.values['input_datetime.luf_season_start'], '2026-11-02')
        game.delay_theme = False
        game.run()
        self.assertEqual(game.values['input_datetime.luf_season_start'], '2026-11-30')

    def test_maintenance_empty_family_and_invalid_start_do_not_write(self):
        for key, value in [('input_boolean.luf_maintenance', 'on'),
                           ('input_datetime.luf_season_start', 'unknown'),
                           ('input_datetime.luf_season_start', '2026-11-03'),
                           ('input_number.luf_season_number', '0')]:
            game = Rollover()
            game.values[key] = value
            game.run()
            self.assertEqual(game.calls, [])
        game = Rollover()
        game.players.clear()
        game.run()
        self.assertEqual(game.calls, [])

    def test_year_boundary_and_season_twelve_wrap(self):
        game = Rollover('2027-01-04T00:15:00')
        game.values.update({'input_datetime.luf_season_start': '2026-12-07',
                            'input_number.luf_season_number': '12.0'})
        for p in game.players:
            game.values['input_text.luf_' + p['entity_prefix'] + '_last_applied_week'] = '2026-W53'
            game.values[p['week_entity']] = '2027-W01'
        game.run()
        self.assertEqual(game.values['input_number.luf_season_number'], '1.0')
        self.assertEqual(game.values['input_datetime.luf_season_start'], '2027-01-04')

    def test_missed_cycles_keep_calendar_alignment(self):
        game = Rollover('2026-12-28T10:00:00')
        game.run()
        self.assertEqual(game.calls, [])  # Only W48 is closed: no unverified jump.
        for p in game.players:
            game.values['input_text.luf_' + p['entity_prefix'] + '_last_applied_week'] = '2026-W52'
            game.values[p['week_entity']] = '2026-W53'
        game.run()
        self.assertEqual(game.values['input_number.luf_season_number'], '3.0')
        self.assertEqual(game.values['input_datetime.luf_season_start'], '2026-12-28')


class SeasonBackgroundTests(unittest.TestCase):
    def test_theme_renders_each_season_and_keeps_opacity_scoped_to_game_views(self):
        theme = yaml.safe_load((ROOT / 'config/themes/level_up_family.yaml').read_text(encoding='utf-8'))
        style = theme['Level Up Family']['card-mod-root']
        env = jinja2.Environment()
        for season in [2, 3, 12]:
            env.globals.update(has_value=lambda e: True,
                               states=lambda e: '/local/level_up_family/season_' + format(season, '02'))
            rendered = env.from_string(style).render()
            self.assertIn('/season_' + format(season, '02') + '/fondo_vertical.png', rendered)
            self.assertNotIn('season_01', rendered)
        self.assertIn('[style*="--level-up-family-background"]', style)
        self.assertIn('55%', style)
        for player in ['player1', 'player2']:
            panel = yaml.safe_load((ROOT / ('config/panel/level_up_family/' + player + '.yaml')).read_text(encoding='utf-8'))
            self.assertEqual(panel['views'][0]['background'], 'var(--level-up-family-background)')
            self.assertEqual(panel['views'][0]['theme'], 'Level Up Family')


if __name__ == '__main__':
    unittest.main()
