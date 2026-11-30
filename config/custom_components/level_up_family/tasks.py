"""Append task definitions and hot-reload only their HA helpers."""
import asyncio
from copy import deepcopy
import json
import re

import yaml
from homeassistant.config import async_check_ha_config_file
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.service import async_register_admin_service

from .model import DOMAIN, atomic, save_json, yaml_text

PREFIX = 'luf_'
DEFAULT_SENSOR = 'sensor.luf_task_defaults'
CATALOG_SENSOR = 'sensor.luf_task_catalog'


def propose(defaults, registry, payload, today, occupied=()):
    """Allocate a new identity without reusing an existing slot or progress entity."""
    name = payload.get('name')
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80 or '\n' in name or '\r' in name:
        raise ValueError('Escribe un nombre de tarea de 1 a 80 caracteres en una sola línea.')
    player = next((p for p in registry['players'] if p['id'] == payload.get('player_id') and p['active']), None)
    if player is None:
        raise ValueError('Elige un jugador activo.')
    for field, maximum in [('xp', 100), ('days', 127)]:
        if type(payload.get(field)) is not int or not 0 <= payload[field] <= maximum:
            raise ValueError('Los XP deben estar entre 0 y 100 y los días entre 0 y 127.')
    if type(payload.get('once')) is not bool:
        raise ValueError('La frecuencia debe ser una opción válida.')
    request = payload.get('request_id', '')
    if not isinstance(request, str) or not re.fullmatch(r'[a-f0-9-]{32,36}', request):
        raise ValueError('Falta el identificador del alta. Recarga el formulario.')
    values = dict(name=name.strip(), player=player['id'], xp=payload['xp'],
                  days=payload['days'], once=payload['once'])
    for task in defaults['tasks']:
        if task.get('creation_id') == request:
            if any(task.get(key) != value for key, value in values.items()):
                raise ValueError('Ese intento ya se utilizó para otra tarea. Recarga el formulario.')
            return deepcopy(defaults), deepcopy(task), True
    if type(payload.get('expected_revision')) is not int or payload['expected_revision'] != defaults.get('revision', 0):
        raise ValueError('El catálogo ha cambiado en otra sesión. Descarta los cambios y vuelve a intentarlo.')
    used = {t['id'] for t in defaults['tasks']} | set(occupied)
    number = max([int(m.group(1)) for key in used if (m := re.fullmatch(r'task([0-9]+)', key))] or [0]) + 1
    while True:
        key = f'task{number:02}'
        entity = f"input_number.{PREFIX}{player['entity_prefix']}_{key}_week"
        if key not in used and entity not in used:
            break
        number += 1
    task = dict(id=key, entity=entity, **values, icon='mdi:clipboard-check-outline',
                valid_from=today, creation_id=request)
    updated = deepcopy(defaults)
    updated['tasks'].append(task)
    updated['revision'] = defaults.get('revision', 0) + 1
    return updated, task, False


class TaskManager:
    def __init__(self, family):
        self.family, self.hass = family, family.hass
        self.root, self.app = family.root, family.app
        self.pending_file = self.app / 'tasks_pending.json'
        self.defaults_file = self.app / 'task_defaults.json'
        self.package_file = self.root / 'packages/level_up_family/lf_extra_tasks.yaml'

    def prepare(self, payload, today, occupied):
        before = self.defaults_file.read_text(encoding='utf-8')
        updated, task, replay = propose(json.loads(before), self.family.registry, payload, today, occupied)
        if replay:
            return dict(task=task, replay=True, writes=[])
        extra_before = self.package_file.read_text(encoding='utf-8') if self.package_file.exists() else None
        extra = yaml.safe_load(extra_before) if extra_before else {}
        if not isinstance(extra, dict) or set(extra) - {'input_number', 'input_text'}:
            raise ValueError('El archivo de tareas adicionales tiene una estructura inesperada.')
        entity_key = task['entity'].split('.', 1)[1]
        config_key = PREFIX + 'task_config_' + task['id']
        if entity_key in extra.get('input_number', {}) or config_key in extra.get('input_text', {}):
            raise ValueError('La nueva identidad ya existe. No se sobrescribirá.')
        extra.setdefault('input_number', {})[entity_key] = dict(
            name='Level Up Family - ' + task['name'], min=0, max=127, step=1, mode='box',
            icon='mdi:checkbox-marked-circle-outline')
        extra.setdefault('input_text', {})[config_key] = dict(
            name='Level Up Family - Configuración ' + task['id'], max=255,
            icon='mdi:clipboard-edit-outline')
        writes = [
            dict(path=str(self.defaults_file.relative_to(self.root)), before=before,
                 after=json.dumps(updated, ensure_ascii=False, indent=2) + '\n'),
            dict(path=str(self.package_file.relative_to(self.root)), before=extra_before,
                 after=yaml_text(extra)),
        ]
        return dict(task=task, replay=False, writes=writes)

    def ready(self):
        if self.family.pending_file.exists() or self.hass.states.is_state('input_boolean.luf_maintenance', 'on'):
            raise ValueError('El juego está en mantenimiento. Espera a que termine.')
        # HA local time, including installations whose OS uses UTC.
        from homeassistant.util import dt as dt_util
        week = dt_util.now().strftime('%G-W%V')
        players = [p for p in self.family.registry['players'] if p['active']]
        for player in players:
            entity = f"input_text.{PREFIX}{player['entity_prefix']}_active_week"
            state = self.hass.states.get(entity)
            if state is None or state.state != week:
                raise ValueError('Hay un cierre semanal pendiente. Espera a que termine antes de crear tareas.')
        state = self.hass.states.get(CATALOG_SENSOR)
        if not players or state is None or state.state in ('unknown', 'unavailable'):
            raise ValueError('El catálogo todavía no está disponible.')

    def snapshot(self):
        # A YAML reload affects the whole helper domain, including unrelated
        # household helpers with an explicit initial value. Preserve those too.
        values = self.family.snapshot()
        values.update({s.entity_id: s.state for domain in ('input_number', 'input_text')
                       for s in self.hass.states.async_all(domain)
                       if s.state not in ('unknown', 'unavailable')})
        return values

    def read_pending(self):
        data = json.loads(self.pending_file.read_text(encoding='utf-8'))
        allowed = {str(self.defaults_file.relative_to(self.root)), str(self.package_file.relative_to(self.root))}
        if (data.get('version') != 1 or len(data.get('writes', [])) != 2
                or {w['path'] for w in data['writes']} != allowed
                or data.get('phase') not in ('apply', 'rollback', 'complete', 'rolled_back')
                or not re.fullmatch(r'input_number\.luf_[a-z0-9_]+_task[0-9]+_week', data['task']['entity'])
                or any(not re.fullmatch(r'(input_number|input_text)\.[a-z0-9_]+|(input_datetime|input_boolean)\.luf_[a-z0-9_]+', e)
                       for e in data['helpers'])):
            raise ValueError('El registro de recuperación de tareas no es válido.')
        return data

    def write_files(self, pending, after=True):
        for item in pending['writes']:
            path = (self.root / item['path']).resolve()
            if not path.is_relative_to(self.root.resolve()):
                raise ValueError('Ruta de recuperación no válida.')
            current = path.read_text(encoding='utf-8') if path.exists() else None
            if current not in [item['before'], item['after']]:
                raise ValueError('Un archivo ha cambiado fuera del alta. Conserva la copia de seguridad.')
            value = item['after'] if after else item['before']
            if value is None:
                path.unlink(missing_ok=True)
            else:
                atomic(path, value)

    async def refresh(self):
        for domain in ['input_number', 'input_text']:
            await self.hass.services.async_call(domain, 'reload', {}, blocking=True)
        await self.hass.services.async_call('homeassistant', 'update_entity',
                {'entity_id': DEFAULT_SENSOR}, blocking=True)

    async def complete(self, pending):
        phase = pending.get('phase', 'apply')
        if phase not in ('complete', 'rolled_back'):
            await self.family.maintenance(True)
            await self.hass.async_add_executor_job(self.write_files, pending, phase != 'rollback')
            if phase != 'rollback':
                error = await async_check_ha_config_file(self.hass)
                if error:
                    pending['phase'] = 'rollback'
                    await self.hass.async_add_executor_job(save_json, self.pending_file, pending)
                    await self.complete(pending)
                    raise HomeAssistantError('Home Assistant rechazó el alta; se ha restaurado la configuración: ' + str(error))
            await self.refresh()
            await self.family.restore_helpers(pending['helpers'])
            if phase != 'rollback':
                entity = pending['task']['entity']
                for _ in range(100):
                    state = self.hass.states.get(entity)
                    if state is not None and state.state != 'unavailable':
                        break
                    await asyncio.sleep(.1)
                else:
                    raise HomeAssistantError('El helper nuevo no está disponible; el alta sigue pendiente.')
                await self.hass.services.async_call('input_number', 'set_value',
                        {'entity_id': entity, 'value': 0}, blocking=True)
                await self.hass.services.async_call('homeassistant', 'update_entity',
                        {'entity_id': DEFAULT_SENSOR}, blocking=True)
                for _ in range(100):
                    state = self.hass.states.get(CATALOG_SENSOR)
                    if state and state.state not in ('unknown', 'unavailable') and any(
                            t['id'] == pending['task']['id'] and t['entity'] == entity
                            for t in state.attributes.get('tasks', [])):
                        break
                    await asyncio.sleep(.1)
                else:
                    raise HomeAssistantError('El catálogo no ha confirmado el alta; se recuperará sin duplicarla.')
            pending['phase'] = 'rolled_back' if phase == 'rollback' else 'complete'
            await self.hass.async_add_executor_job(save_json, self.pending_file, pending)
        # Completed journals never restore old progress on a later retry.
        await self.family.maintenance(pending['maintenance'])
        await self.hass.async_add_executor_job(self.pending_file.unlink)
        self.family.error = ''
        self.family.publish()
        return pending['phase'] == 'complete'

    async def recover(self):
        if self.pending_file.exists():
            async with self.family.lock:
                pending = await self.hass.async_add_executor_job(self.read_pending)
                await self.complete(pending)

    async def handle(self, call):
        try:
            async with self.family.lock:
                payload = dict(call.data)
                if self.pending_file.exists():
                    pending = await self.hass.async_add_executor_job(self.read_pending)
                    if pending['request_id'] != payload.get('request_id') or payload.get('operation', 'create') != 'create':
                        raise ValueError('Hay un alta pendiente. Espera a su recuperación antes de crear otra.')
                    values = dict(name=str(payload.get('name', '')).strip(), player=payload.get('player_id'),
                                  xp=payload.get('xp'), days=payload.get('days'), once=payload.get('once'))
                    if any(pending['task'].get(key) != value for key, value in values.items()):
                        raise ValueError('El alta pendiente tiene otros datos. Reintenta con los datos originales o reinicia HA.')
                    if not await self.complete(pending):
                        raise ValueError('El alta se ha cancelado y se ha restaurado la configuración anterior.')
                    return dict(ok=True, task_id=pending['task']['id'], recovered=True)
                self.ready()
                from homeassistant.util import dt as dt_util
                today = dt_util.now().date().isoformat()
                occupied = [s.entity_id for s in self.hass.states.async_all()]
                occupied += [s.object_id.removeprefix(PREFIX + 'task_config_')
                             for s in self.hass.states.async_all('input_text')
                             if s.object_id.startswith(PREFIX + 'task_config_')]
                plan = await self.hass.async_add_executor_job(self.prepare, payload, today, occupied)
                if payload.get('operation') == 'preview' or plan['replay']:
                    return dict(ok=True, task_id=plan['task']['id'], task=plan['task'],
                                preview=payload.get('operation') == 'preview', unchanged=plan['replay'])
                self.family.busy = True
                self.family.error = ''
                self.family.publish()
                try:
                    await self.family.quiesce()
                    helpers = self.snapshot()
                    # Recheck disk revision after the running scripts have stopped.
                    plan = await self.hass.async_add_executor_job(self.prepare, payload, today, occupied)
                    if plan['replay']:
                        await self.family.maintenance(False)
                        return dict(ok=True, task_id=plan['task']['id'], unchanged=True)
                    backup = await self.hass.async_add_executor_job(self.family.backup, helpers)
                    pending = dict(version=1, request_id=payload['request_id'], task=plan['task'],
                        writes=plan['writes'], helpers=helpers, maintenance=False, phase='apply', backup=str(backup))
                    await self.hass.async_add_executor_job(save_json, backup / 'task_files.json', plan['writes'])
                    await self.hass.async_add_executor_job(save_json, self.pending_file, pending)
                    await self.complete(pending)
                    return dict(ok=True, task_id=plan['task']['id'], task=plan['task'],
                                message='Tarea añadida. Las tareas existentes se conservan.')
                except Exception:
                    if self.pending_file.exists():
                        self.family.error = 'Hay un alta de tarea pendiente de recuperación. Reintenta el mismo alta o reinicia HA.'
                    else:
                        await self.family.maintenance(False)
                    raise
                finally:
                    self.family.busy = False
                    self.family.publish()
        except ValueError as exc:
            raise HomeAssistantError(str(exc)) from exc


def register_tasks(family, vol):
    manager = TaskManager(family)
    schema = vol.Schema({
        vol.Optional('operation', default='create'): vol.In(['create', 'preview']),
        vol.Required('request_id'): str, vol.Required('expected_revision'): int,
        vol.Required('player_id'): str, vol.Required('name'): str,
        vol.Required('xp'): int, vol.Required('days'): int, vol.Required('once'): bool})
    async_register_admin_service(family.hass, DOMAIN, 'create_task', manager.handle,
                                 schema=schema, supports_response=SupportsResponse.ONLY)
    return manager
