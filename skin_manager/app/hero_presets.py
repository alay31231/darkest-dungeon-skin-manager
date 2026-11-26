"""Remember Mod-role selections independently of the official roster."""
from __future__ import annotations

from copy import deepcopy
from typing import Mapping
import uuid

from .hero_rules import is_official_hero

KEY = 'mod_heroes'


def mod_choices(config):
    return {
        'active_packs': {str(hero): value for hero, value in config.get('active_packs', {}).items() if not is_official_hero(hero)},
        'selections': {str(hero): deepcopy(value) for hero, value in config.get('selections', {}).items() if not is_official_hero(hero)},
    }


def settings(config):
    raw = config.get(KEY)
    if raw is None:
        return {'enabled': True, 'selected_preset': 'default',
                'presets': {'default': {'name': '当前Mod角色组合', **mod_choices(config)}}}
    if not isinstance(raw, Mapping) or not isinstance(raw.get('enabled', True), bool):
        raise ValueError('Mod角色模式配置无效，请检查配置文件。')
    result = deepcopy(dict(raw))
    result.setdefault('enabled', True)
    presets = result.get('presets')
    if not isinstance(presets, Mapping) or not presets or len(presets) > 30:
        raise ValueError('Mod角色预设需要保留 1 至 30 套。')
    for key, preset in presets.items():
        if not isinstance(key, str) or not isinstance(preset, Mapping):
            raise ValueError('Mod角色预设格式无效。')
        if not isinstance(preset.get('name'), str) or not preset['name'].strip() or len(preset['name']) > 80:
            raise ValueError('预设名称需要为 1 至 80 个字符。')
        for field in ['active_packs', 'selections']:
            if not isinstance(preset.get(field, {}), Mapping):
                raise ValueError('Mod角色预设的角色选择无效。')
            if any(is_official_hero(hero) for hero in preset.get(field, {})):
                raise ValueError('Mod角色预设不能覆盖原版职业的皮肤选择。')
        if any(not isinstance(value, str) for value in preset.get('active_packs', {}).values()):
            raise ValueError('Mod角色预设的骨骼包选择无效。')
        if any(not isinstance(value, (list, tuple)) or any(not isinstance(item, str) for item in value)
               for value in preset.get('selections', {}).values()):
            raise ValueError('Mod角色预设的皮肤选择无效。')
    if result.get('selected_preset') not in presets:
        raise ValueError('找不到当前Mod角色预设，请重新选择预设。')
    result['presets'] = {key: dict(value) for key, value in presets.items()}
    return result


def enabled(config):
    return settings(config)['enabled']


def sync_choices(config):
    """Update a selected preset after normal hero/skin selection operations."""
    if KEY not in config:
        return config  # Existing installs remain byte-compatible until initialized.
    result = deepcopy(config)
    state = settings(result)
    choices = mod_choices(result)
    if not state['enabled'] and any(choices.values()):
        # Selecting a Mod-role card/CLI hero explicitly turns the mode back on,
        # restoring the remembered set before applying the new choice.
        preset = state['presets'][state['selected_preset']]
        for field in ['active_packs', 'selections']:
            restored = deepcopy(preset.get(field, {}))
            restored.update(result.get(field, {}))
            result[field] = restored
        state['enabled'] = True
        choices = mod_choices(result)
    if state['enabled']:
        state['presets'][state['selected_preset']].update(choices)
    result[KEY] = state
    return result


def _remember(config, state):
    if state['enabled']:
        state['presets'][state['selected_preset']].update(mod_choices(config))


def _apply(config, state):
    result = deepcopy(config)
    for field in ['active_packs', 'selections']:
        result[field] = {hero: deepcopy(value) for hero, value in config.get(field, {}).items() if is_official_hero(hero)}
        if state['enabled']:
            result[field].update(deepcopy(state['presets'][state['selected_preset']].get(field, {})))
    result[KEY] = state
    return result


def set_enabled(config, value):
    if not isinstance(value, bool):
        raise ValueError('enabled 必须是布尔值。')
    state = settings(config)
    _remember(config, state)
    state['enabled'] = value
    return _apply(config, state)


def select(config, preset_id):
    state = settings(config)
    if preset_id not in state['presets']:
        raise ValueError('这个预设已不存在，请重新选择。')
    _remember(config, state)
    state['selected_preset'] = preset_id
    return _apply(config, state)


def save(config, name):
    name = str(name).strip()
    if not name or len(name) > 80:
        raise ValueError('预设名称需要为 1 至 80 个字符。')
    state = settings(config)
    _remember(config, state)
    existing = next((key for key, preset in state['presets'].items() if preset['name'] == name), None)
    if existing is None and len(state['presets']) >= 30:
        raise ValueError('最多保存 30 套预设，请先使用已有名称更新。')
    key = existing or uuid.uuid4().hex[:12]
    choices = deepcopy(state['presets'][state['selected_preset']])
    choices['name'] = name
    state['presets'][key] = choices
    state['selected_preset'] = key
    result = deepcopy(config)
    result[KEY] = state
    return result


def without_source(config, source_id):
    if KEY not in config:
        return config
    result = deepcopy(config)
    state = settings(result)
    for preset in state['presets'].values():
        preset['active_packs'] = {hero: value for hero, value in preset.get('active_packs', {}).items()
                                  if not value.startswith(source_id + ':')}
        preset['selections'] = {hero: [value for value in values if not value.startswith(source_id + ':')]
                                 for hero, values in preset.get('selections', {}).items()}
        preset['selections'] = {hero: values for hero, values in preset['selections'].items() if values}
    result[KEY] = state
    return result


def summary(config):
    state = settings(config)
    selected = state['presets'][state['selected_preset']]
    return {'enabled': state['enabled'], 'selected_preset': state['selected_preset'],
            'remembered_active_packs': deepcopy(selected.get('active_packs', {})),
            'presets': [{'id': key, 'name': item['name'],
                         'hero_count': len(set(item.get('active_packs', {})) | set(item.get('selections', {})))}
                        for key, item in state['presets'].items()]}
