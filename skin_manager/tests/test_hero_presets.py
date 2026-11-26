import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from skin_manager import hero_presets
from skin_manager import skin_manager as core
from skin_manager.web_gui import SkinManagerHandler, SkinManagerService


def make_role(root, name, hero):
    source = root / 'mods' / name
    skin = source / 'heroes' / hero / (hero + '_A')
    (skin / 'anim').mkdir(parents=True)
    (skin / 'anim/skin.png').write_bytes(b'texture')
    (skin / (hero + '_portrait_roster.png')).write_bytes(b'portrait')
    (source / 'heroes' / hero / (hero + '.info.darkest')).write_text('class body')
    (source / 'project.xml').write_text(core._project_xml_for_title(name))
    return source


def request(service, path, method='GET', payload=None, headers=None, token='test-token'):
    """Exercise the actual HTTP handler without requiring a listening socket."""
    handler = object.__new__(SkinManagerHandler)
    handler.server = SimpleNamespace(service=service, token='test-token')
    handler.path, handler.command = path, method
    handler.request_version, handler.requestline = 'HTTP/1.1', method + ' ' + path + ' HTTP/1.1'
    handler.client_address = ('127.0.0.1', 1)
    handler.close_connection = True
    body = json.dumps(payload or {}).encode()
    handler.headers = Message()
    if token is not None:
        handler.headers['X-Skin-Manager-Token'] = token
    for key, value in (headers or {}).items():
        handler.headers[key] = value
    handler.headers['Content-Length'] = str(len(body))
    handler.rfile, handler.wfile = io.BytesIO(body), io.BytesIO()
    getattr(handler, 'do_' + method)()
    header, _, content = handler.wfile.getvalue().partition(b'\r\n\r\n')
    lines = header.decode().split('\r\n')
    response_headers = dict(line.split(': ', 1) for line in lines[1:] if ': ' in line)
    return int(lines[0].split()[1]), response_headers, content


class PresetConfigTests(unittest.TestCase):
    def setUp(self):
        self.config = {'schema_version': 1, 'active_packs': {'crusader': 'skin:crusader', 'Nebula': 'mod:Nebula'},
                       'selections': {'vestal': ['skin:vestal:A'], 'Nebula': ['mod:Nebula:A']},
                       'content_selections': {'monster': True}, 'base_mods': ['base'],
                       'future': {'retain': ['value']}}

    def test_toggle_restores_only_mod_roles_and_retains_later_official_changes(self):
        before = deepcopy(self.config)
        off = hero_presets.set_enabled(self.config, False)
        self.assertEqual(off['active_packs'], {'crusader': 'skin:crusader'})
        self.assertEqual(off['selections'], {'vestal': ['skin:vestal:A']})
        off['active_packs']['crusader'] = 'new:crusader'
        on = hero_presets.set_enabled(off, True)
        self.assertEqual(on['active_packs'], {'crusader': 'new:crusader', 'Nebula': 'mod:Nebula'})
        self.assertEqual(on['selections']['Nebula'], ['mod:Nebula:A'])
        for key in ['content_selections', 'base_mods', 'future']:
            self.assertEqual(on[key], before[key])
        self.assertEqual(self.config, before)

    def test_presets_remain_independent_and_off_switch_keeps_current_edits(self):
        first = hero_presets.save(self.config, '第一套')
        first_id = first['mod_heroes']['selected_preset']
        second = hero_presets.save(first, '第二套')
        second = core.with_config_updates(second, active_packs={'crusader': 'skin:crusader', 'Orion': 'mod:Orion'})
        off = hero_presets.set_enabled(second, False)
        chosen = hero_presets.select(off, first_id)
        self.assertEqual(chosen['active_packs'], {'crusader': 'skin:crusader'})
        restored = hero_presets.set_enabled(chosen, True)
        self.assertIn('Nebula', restored['active_packs'])
        self.assertNotIn('Orion', restored['active_packs'])

    def test_selecting_a_mod_role_while_off_restores_preset_and_turns_mode_on(self):
        off = hero_presets.set_enabled(self.config, False)
        updated = core.with_config_updates(off, active_packs={**off['active_packs'], 'Orion': 'mod:Orion'})
        self.assertTrue(hero_presets.enabled(updated))
        self.assertEqual(set(updated['active_packs']), {'crusader', 'Nebula', 'Orion'})

    def test_removed_source_is_pruned_from_inactive_presets(self):
        off = hero_presets.set_enabled(self.config, False)
        pruned = hero_presets.without_source(off, 'mod')
        on = hero_presets.set_enabled(pruned, True)
        self.assertNotIn('Nebula', on['active_packs'])
        self.assertNotIn('Nebula', on['selections'])

    def test_rejects_invalid_flags_and_presets_that_affect_official_roles(self):
        with self.assertRaises(ValueError):
            hero_presets.set_enabled(self.config, 'false')
        invalid = hero_presets.set_enabled(self.config, False)
        invalid['mod_heroes']['presets']['default']['active_packs']['crusader'] = 'replace'
        with self.assertRaisesRegex(ValueError, '原版职业'):
            hero_presets.settings(invalid)


class ModRoleBuildTests(unittest.TestCase):
    def test_off_mode_excludes_custom_roles_from_packs_baseline_and_content(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'skin_manager').mkdir()
            official = make_role(root, 'official', 'crusader')
            embedded = official / 'dlc/embedded/heroes/HiddenExternal'
            embedded.mkdir(parents=True)
            (embedded / 'HiddenExternal.info.darkest').write_text('embedded class')
            custom = make_role(root, 'custom', 'Nebula')
            (custom / 'effects').mkdir()
            (custom / 'effects/Nebula.effects.darkest').write_text('custom effect')
            baseline = make_role(root, 'base', 'HiddenBaseline')
            content = root / 'skin_manager/content_library/content/heroes/HiddenContent'
            content.mkdir(parents=True)
            (content / 'HiddenContent.info.darkest').write_text('content class')
            (content.parents[1] / 'project.xml').write_text(core._project_xml_for_title('content'))
            catalog = core.scan_and_write(core.detect_layout(root), root / 'skin_manager/catalog.json')
            active = {'crusader': 'mods:official:crusader', 'Nebula': 'mods:custom:Nebula'}
            options = {'active_packs': active, 'base_mods': ['base'], 'base_mod_sources': {'base': baseline},
                       'content_selections': {'content:content': True}}
            on = root / 'output-on'
            core.build_mod(catalog, {}, on, **options)
            self.assertTrue((on / 'heroes/Nebula/Nebula.info.darkest').is_file())
            off = root / 'output-off'
            manifest = core.build_mod(catalog, {}, off, include_mod_heroes=False, **options)
            self.assertTrue((off / 'heroes/crusader/crusader.info.darkest').is_file())
            for hero in ['Nebula', 'HiddenBaseline', 'HiddenContent']:
                self.assertFalse((off / 'heroes' / hero).exists())
            self.assertFalse((off / 'effects/Nebula.effects.darkest').exists())
            self.assertFalse((off / 'dlc/embedded/heroes/HiddenExternal').exists())
            self.assertFalse(manifest['include_mod_heroes'])
            self.assertEqual(manifest['active_packs'], {'crusader': 'mods:official:crusader'})


class PresetAndPreviewHandlerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / 'skin_manager').mkdir()
        self.source = make_role(self.root, 'custom', 'Nebula')
        make_role(self.root, 'official', 'crusader')
        self.config = {'schema_version': 1, 'active_packs': {'crusader': 'mods:official:crusader', 'Nebula': 'mods:custom:Nebula'},
                       'selections': {}, 'base_mods': [], 'content_selections': {}, 'future': 'preserve'}
        core.write_json_atomic(self.root / 'skin_manager/config.json', self.config)
        core.scan_and_write(core.detect_layout(self.root), self.root / 'skin_manager/catalog.json')
        self.service = SkinManagerService(self.root)

    def tearDown(self):
        self.temporary.cleanup()

    def test_api_toggle_does_not_build_and_restores_preset(self):
        with patch('skin_manager.web_gui.build_mod', side_effect=AssertionError('must not build')):
            status, _, body = request(self.service, '/api/mod-heroes/toggle', 'POST', {'enabled': False})
            self.assertEqual(status, 200)
            state = json.loads(body)['state']
            self.assertFalse(state['mod_heroes']['enabled'])
            self.assertFalse(next(h for h in state['heroes'] if h['hero'] == 'Nebula')['active'])
            status, _, _ = request(self.service, '/api/mod-heroes/toggle', 'POST', {'enabled': True})
            self.assertEqual(status, 200)
        saved = core.load_config(self.root / 'skin_manager/config.json')
        self.assertEqual(saved['active_packs'], self.config['active_packs'])
        self.assertEqual(saved['future'], 'preserve')
        self.assertFalse(self.service.output_path.exists())

    def test_preset_api_is_authenticated_and_validates_missing_sources(self):
        status, _, _ = request(self.service, '/api/mod-heroes/save-preset', 'POST', {'name': 'Saved'}, token=None)
        self.assertEqual(status, 403)
        status, _, body = request(self.service, '/api/mod-heroes/save-preset', 'POST', {'name': 'Saved'})
        self.assertEqual(status, 200)
        self.assertIn('Saved', [p['name'] for p in json.loads(body)['state']['mod_heroes']['presets']])
        before = (self.root / 'skin_manager/config.json').read_bytes()
        status, _, _ = request(self.service, '/api/mod-heroes/preset', 'POST', {'preset_id': 'unknown'})
        self.assertEqual(status, 400)
        self.assertEqual((self.root / 'skin_manager/config.json').read_bytes(), before)

    def test_off_switch_is_available_even_when_a_remembered_source_is_missing(self):
        status, _, _ = request(self.service, '/api/mod-heroes/save-preset', 'POST', {'name': 'Saved'})
        self.assertEqual(status, 200)
        catalog_path = self.root / 'skin_manager/catalog.json'
        catalog = core.load_catalog(catalog_path)
        catalog['packs'] = [p for p in catalog['packs'] if p['hero'] != 'Nebula']
        catalog['sources'] = [p for p in catalog['sources'] if p['id'] != 'mods:custom']
        core.write_json_atomic(catalog_path, catalog)
        status, _, _ = request(self.service, '/api/mod-heroes/toggle', 'POST', {'enabled': False})
        self.assertEqual(status, 200)
        status, _, _ = request(self.service, '/api/mod-heroes/toggle', 'POST', {'enabled': True})
        self.assertEqual(status, 400)
        self.assertFalse(hero_presets.enabled(core.load_config(self.root / 'skin_manager/config.json')))

    def test_previews_skip_library_scans_and_support_conditional_cache(self):
        url = '/api/preview?pack_id=mods%3Acustom%3ANebula'
        with patch('skin_manager.web_gui.scan_content_library', side_effect=AssertionError('image must not scan')):
            status, headers, body = request(self.service, url)
            self.assertEqual((status, body), (200, b'portrait'))
            self.assertIn('private', headers['Cache-Control'])
            status, _, body = request(self.service, url, headers={'If-None-Match': headers['ETag']})
            self.assertEqual((status, body), (304, b''))
            # Cached images still require authorization.
            status, _, _ = request(self.service, url, headers={'If-None-Match': headers['ETag']}, token=None)
            self.assertEqual(status, 403)
            portrait = self.source / 'heroes/Nebula/Nebula_A/Nebula_portrait_roster.png'
            portrait.write_bytes(b'changed portrait')
            status, refreshed_headers, body = request(self.service, url, headers={'If-None-Match': headers['ETag']})
            self.assertEqual((status, body), (200, b'changed portrait'))
            self.assertNotEqual(headers['ETag'], refreshed_headers['ETag'])

    def test_catalog_changes_invalidate_preview_index(self):
        url = '/api/preview?pack_id=mods%3Acustom%3ANebula'
        self.assertEqual(request(self.service, url)[0], 200)
        catalog_path = self.root / 'skin_manager/catalog.json'
        catalog = core.load_catalog(catalog_path)
        catalog['packs'] = [p for p in catalog['packs'] if p['hero'] != 'Nebula']
        catalog['sources'] = [p for p in catalog['sources'] if p['id'] != 'mods:custom']
        core.write_json_atomic(catalog_path, catalog)
        self.assertEqual(request(self.service, url)[0], 404)

    def test_deployment_and_cli_build_both_respect_the_role_mode(self):
        from skin_manager import deployment
        (self.root / '_osx/Darkest.app/Contents/Resources/data/dlc').mkdir(parents=True)
        self.service = SkinManagerService(self.root)
        config_path = self.root / 'skin_manager/config.json'
        disabled = hero_presets.set_enabled(self.config, False)
        core.write_json_atomic(config_path, disabled)
        plan = deployment.prepare(self.root)
        deployment.apply(self.root, plan['id'])
        self.assertFalse((self.service.output_path / 'heroes/Nebula').exists())
        self.assertTrue((self.service.output_path / 'heroes/crusader').is_dir())
        with redirect_stdout(io.StringIO()):
            result = core.main(['--game-root', str(self.root), 'build'])
        self.assertEqual(result, 0)
        self.assertFalse((self.service.output_path / 'heroes/Nebula').exists())
        core.write_json_atomic(config_path, hero_presets.set_enabled(disabled, True))
        plan = deployment.prepare(self.root)
        deployment.apply(self.root, plan['id'])
        self.assertTrue((self.service.output_path / 'heroes/Nebula').is_dir())


if __name__ == '__main__':
    unittest.main()
