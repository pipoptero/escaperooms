"""Local browser regressions. All external traffic is blocked; Firebase is simulated.

Run: python -B -m unittest discover -s tests/browser -v
Set VAULT_TEST_BROWSER=webkit for the second engine.
Requires: pip install playwright; python -m playwright install chromium webkit
"""
import copy
import json
import os
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
import unittest
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[2]


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def handle(self):
        try:
            super().handle()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            pass  # Closing a test page cancels its in-flight image requests.


class PendingModalTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.review_count = len(json.loads((ROOT / 'published_reviews.json').read_text(encoding='utf-8'))['reviews'])
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), partial(QuietHandler, directory=str(ROOT)))
        cls.thread = Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f'http://127.0.0.1:{cls.server.server_port}'
        cls.playwright = sync_playwright().start()
        cls.browser_name = os.getenv('VAULT_TEST_BROWSER', 'chromium')
        cls.browser = getattr(cls.playwright, cls.browser_name).launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.db = {
            'users': {'a': {'roomStates': {
                'parasomnia_bajo_segunda': {'nombre': 'Parasomnia Bajo Segunda', 'pending': True, 'done': False, 'updatedAt': 100},
                'parasomnia_bajo_2': {'nombre': 'Parasomnia Bajo 2ª', 'done': True, 'pending': False, 'updatedAt': 200}
            }}, 'b': {'roomStates': {}}},
            'userGroups': {uid: {'g1': {'name': 'Grupo Uno'}, 'g2': {'name': 'Grupo Dos'}} for uid in ['a', 'b']},
            'groupMembers': {gid: {uid: {'role': 'member', 'status': 'active'} for uid in ['a', 'b']} for gid in ['g1', 'g2']},
            'groupRooms': {}, 'groupPendingRooms': {}, 'userRoutes': {'a': {}, 'b': {}}, 'groupRoutes': {},
            'publicProfileControls': {}, 'publicProfileOwners': {}, 'publicProfiles': {}
        }
        self.patches = []
        self.puts = []
        self.deletes = []
        self.deny = False
        self.deny_group_membership_patch = False
        self.legacy_group_index_rules = False
        self.deny_put_prefixes = set()
        self.fail_patch_once = False
        self.fail_delete_once_prefixes = set()
        self.context = self.browser.new_context(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True, service_workers='block')
        self.context.route('**/*', self.route)

    def tearDown(self):
        self.context.close()

    def route(self, route):
        request = route.request
        url = urlparse(request.url)
        if url.hostname == 'test.invalid':
            path = url.path.removesuffix('.json').strip('/')
            if request.method == 'PATCH':
                patch = json.loads(request.post_data)
                foreign_group_index = any(key.startswith('userGroups/') and not key.startswith('userGroups/a/') for key in patch)
                group_membership = any(key.startswith('groupMembers/') for key in patch)
                if self.deny or (self.legacy_group_index_rules and foreign_group_index) or (self.deny_group_membership_patch and group_membership):
                    return route.fulfill(status=403, content_type='application/json', body='{"error":"Permission denied"}', headers={'Access-Control-Allow-Origin': '*'})
                if self.fail_patch_once:
                    self.fail_patch_once = False
                    return route.fulfill(status=503, content_type='application/json', body='{"error":"Temporary failure"}', headers={'Access-Control-Allow-Origin': '*'})
                self.patches.append(patch)
                for key, value in patch.items():
                    parts = key.split('/')
                    node = self.db
                    for part in parts[:-1]:
                        node = node.setdefault(part, {})
                    if value is None:
                        node.pop(parts[-1], None)
                    else:
                        node[parts[-1]] = value
                value = patch
            elif request.method == 'PUT':
                value = json.loads(request.post_data)
                if self.deny or (self.deny_group_membership_patch and path.startswith('groupMembers/')) or any(path.startswith(prefix) for prefix in self.deny_put_prefixes):
                    return route.fulfill(status=403, content_type='application/json', body='{"error":"Permission denied"}', headers={'Access-Control-Allow-Origin': '*'})
                self.puts.append((path, value))
                parts = list(filter(None, path.split('/')))
                node = self.db
                for part in parts[:-1]:
                    node = node.setdefault(part, {})
                node[parts[-1]] = value
            elif request.method == 'DELETE':
                failed_prefix = next((prefix for prefix in self.fail_delete_once_prefixes if path.startswith(prefix)), None)
                if failed_prefix:
                    self.fail_delete_once_prefixes.remove(failed_prefix)
                    return route.fulfill(status=503, content_type='application/json', body='{"error":"Temporary failure"}', headers={'Access-Control-Allow-Origin': '*'})
                self.deletes.append(path)
                parts = list(filter(None, path.split('/')))
                node = self.db
                for part in parts[:-1]:
                    node = node.setdefault(part, {})
                node.pop(parts[-1], None)
                value = None
            elif request.method == 'GET':
                value = self.db
                for part in filter(None, path.split('/')):
                    value = value.get(part, {})
                if path.startswith('publicProfiles/') and not url.query:
                    username = path.split('/')[1]
                    owner = self.db.get('publicProfileOwners', {}).get(username, {})
                    control = self.db.get('publicProfileControls', {}).get(owner.get('ownerUid'), {})
                    view = self.db.get('publicProfiles', {}).get(username, {}).get('view')
                    allowed = bool(view and owner.get('state') == 'active' and control.get('published') is True
                                   and control.get('currentUsername') == username
                                   and view.get('visibility') == control.get('visibility'))
                    value = view if allowed else None
            else:
                value = {}
            return route.fulfill(content_type='application/json', body=json.dumps(value), headers={
                'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Methods': 'GET,PUT,PATCH,DELETE,OPTIONS', 'Access-Control-Allow-Headers': 'Content-Type'
            })
        if url.path == '/firebase-config.js':
            return route.fulfill(content_type='application/javascript', body="window.THE_VAULT_FIREBASE_CONFIG={databaseURL:'https://test.invalid',apiKey:'',authDomain:'',projectId:'',appId:''};")
        if url.hostname == '127.0.0.1':
            return route.continue_()
        route.abort()

    def page_for(self, uid='a'):
        page = self.context.new_page()
        page.goto(self.url, wait_until='load')
        page.evaluate("""async uid => {
            loadLiveDataAfterInitialRender = async () => {};
            AUTH_USER = {uid}; AUTH_TOKEN = 'browser-test-token'; USER_ID = uid; USER_PROFILE = {};
            CATALOGO = (await (await fetch('catalog.json')).json()).catalogo;
            CATALOG_LOADED = true;
            await ensureStaticEnhancementsLoaded();
            await loadRoomAliases(); await loadUserRoomStates(true); await loadUserGroups(true); await loadSavedRoutes(true); await loadPublicProfileControl();
            renderAuthStatus(); switchTab('catalogo');
        }""", uid)
        return page

    @staticmethod
    def enter_saved_route_name(page, name):
        field = page.locator('#saved-route-name')
        field.click()
        field.press('ControlOrMeta+A')
        field.press_sequentially(name)
        expect(field).to_have_value(name)

    def visible_input_point(self, page, box):
        # The Windows WebKit port can expose CSS pixels at the OS display scale.
        # Native input uses the configured viewport coordinate space.
        if self.browser_name != 'webkit':
            return (box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
        dimensions = page.evaluate('({width:innerWidth,height:innerHeight})')
        viewport = page.viewport_size
        return ((box['x'] + box['width'] / 2) * viewport['width'] / dimensions['width'],
                (box['y'] + box['height'] / 2) * viewport['height'] / dimensions['height'])

    def test_group_choice_shared_with_second_member_and_personal_scope_separate(self):
        first, second = self.page_for(), self.page_for('b')
        first.locator('#tab-cat').click()
        first.locator('#mobile-filter-toggle-cat').click()
        expect(first.locator('#search-cat')).to_be_visible()
        first.locator('#search-cat').fill('Olimpo')
        first.locator('#grid-catalogo').get_by_role('button', name='Pendiente…', exact=True).click()
        first.locator('.pending-destination', has_text='Grupo Dos').click()
        first.wait_for_function("!document.getElementById('pending-choice').open")
        self.assertIn('olimpo', self.db['groupPendingRooms']['g2'])
        self.assertNotIn('olimpo', self.db['users']['a']['roomStates'])
        self.assertNotIn('g1', self.db['groupPendingRooms'])
        second.evaluate("async () => { switchTab('pendientes'); await refreshRoomLists(); }")
        self.assertTrue(second.evaluate("personalPendingRooms().some(r => r.id === 'olimpo')"))
        self.assertEqual(second.evaluate("groupPendingEntriesForRoom(CATALOGO.find(r => r.id === 'olimpo'))[0].name"), 'Grupo Dos')
        first.evaluate("openPendingChoice('catalogo','katrina')")
        first.locator('.pending-destination', has_text='Solo para mí').click()
        first.wait_for_function("!document.getElementById('pending-choice').open")
        second.evaluate("refreshRoomLists()")
        self.assertFalse(second.evaluate("personalPendingRooms().some(r => r.id === 'katrina')"))

    def test_legacy_case_and_failed_write_do_not_mutate_local_state(self):
        page = self.page_for()
        self.assertFalse(page.evaluate("personalPendingRooms().some(r => /Parasomnia/.test(r.nombre))"))
        self.assertEqual(page.evaluate("progressPersonalDoneRooms().filter(r => /Parasomnia/.test(r.nombre)).length"), 1)
        before = copy.deepcopy(self.db)
        self.deny = True
        page.evaluate("openPendingChoice('catalogo','olimpo')")
        page.locator('.pending-destination', has_text='Grupo Uno').click()
        page.wait_for_function("document.getElementById('pending-choice-error').textContent.length > 0")
        self.assertEqual(self.db, before)
        self.assertFalse(page.evaluate("!!GROUP_PENDING_ROOMS.g1?.olimpo"))
        self.assertTrue(page.locator('#pending-choice').evaluate('(el) => el.open'))

    def test_group_completion_cleans_aliases_atomically_and_keeps_other_group(self):
        self.db['groupPendingRooms'] = {
            'g1': {'parasomnia_bajo_segunda': {'roomName': 'Parasomnia Bajo Segunda'}},
            'g2': {'parasomnia_bajo_segunda': {'roomName': 'Parasomnia Bajo Segunda'}}
        }
        page = self.page_for()
        page.evaluate("markGroupPendingAsDone('g1','bajo_segunda')")
        self.assertIn('bajo_segunda', self.db['groupRooms']['g1'])
        self.assertEqual(self.db['groupPendingRooms']['g1'], {})
        self.assertIn('parasomnia_bajo_segunda', self.db['groupPendingRooms']['g2'])
        self.assertEqual(len(self.patches), 1)

    def test_personal_edit_consolidates_legacy_keys_without_touching_another_user(self):
        page = self.page_for()
        other = copy.deepcopy(self.db['users']['b'])
        page.evaluate("saveUserRoomState(CATALOGO.find(r => r.id === 'bajo-segunda'), {done: true, pending: false, completedMinutes: 75})")
        records = self.db['users']['a']['roomStates']
        self.assertEqual(list(records), ['bajo_segunda'])
        self.assertEqual(records['bajo_segunda']['completedMinutes'], 75)
        self.assertEqual(self.db['users']['b'], other)
        self.assertEqual(len(self.patches), 1)

    def test_stale_pending_removal_preserves_a_group_completion_from_another_member(self):
        self.db['groupPendingRooms'] = {'g1': {'olimpo': {'roomName': 'Olimpo'}}}
        page = self.page_for()
        # Another member completes the room after this page has loaded its pending list.
        self.db['groupRooms'] = {'g1': {'olimpo': {'roomName': 'Olimpo', 'updatedAt': 999}}}
        self.db['groupPendingRooms']['g1'] = {}
        page.evaluate("applyPendingChoice('catalogo','olimpo','g1')")
        self.assertEqual(self.db['groupRooms']['g1']['olimpo']['updatedAt'], 999)
        self.assertEqual(self.db['groupPendingRooms']['g1'], {})

    def test_accepting_invite_updates_member_index_and_token_atomically(self):
        self.db['groups'] = {'g3': {'name': 'Grupo Tres', 'ownerUid': 'owner'}}
        self.db['groupMembers']['g3'] = {'owner': {'role': 'owner', 'status': 'active'}}
        self.db['groupInvites'] = {'token': {
            'groupId': 'g3', 'groupName': 'Grupo Tres', 'createdBy': 'owner',
            'status': 'pending', 'expiresAt': 9_999_999_999_999
        }}
        page = self.page_for()
        page.evaluate("acceptGroupInvite('token')")
        page.wait_for_function("GROUP_MEMBERS.g3?.a?.status === 'active'")
        self.assertEqual(self.db['groupMembers']['g3']['a']['role'], 'member')
        self.assertEqual(self.db['groupMembers']['g3']['a']['inviteId'], 'token')
        self.assertEqual(self.db['userGroups']['a']['g3']['status'], 'active')
        self.assertEqual(self.db['groupInvites']['token']['status'], 'accepted')
        self.assertEqual(len(self.patches), 1)

    def test_creating_group_prepares_owner_and_index_before_metadata(self):
        page = self.page_for()
        page.evaluate("SETTINGS_TAB = 'profile'; openProfile('', false)")
        page.locator('#new-group-name').fill('Grupo Seguro')
        page.evaluate("createEscapistGroup()")
        page.wait_for_function("Object.values(USER_GROUPS).some(group => group.name === 'Grupo Seguro')")
        group_id = next(key for key, value in self.db['groups'].items() if value['name'] == 'Grupo Seguro')
        self.assertEqual(self.db['groupMembers'][group_id]['a']['role'], 'owner')
        self.assertEqual(self.db['userGroups']['a'][group_id]['role'], 'owner')
        creation_paths = [path for path, _ in self.puts if group_id in path]
        self.assertEqual(creation_paths, [
            f'groupMembers/{group_id}/a', f'userGroups/a/{group_id}', f'groups/{group_id}'
        ])

    def test_failed_group_creation_leaves_no_incomplete_nodes(self):
        self.deny_group_membership_patch = True
        page = self.page_for()
        page.evaluate("SETTINGS_TAB = 'profile'; openProfile('', false)")
        page.locator('#new-group-name').fill('Grupo Fallido')
        page.evaluate("createEscapistGroup()")
        page.wait_for_function("document.getElementById('profile-status')?.textContent.includes('No se pudo crear')")
        self.assertIn('Recarga la aplicación', page.locator('#profile-status').text_content())
        self.assertFalse(any(value.get('name') == 'Grupo Fallido' for value in self.db.get('groups', {}).values()))
        self.assertFalse(any('Grupo Fallido' in json.dumps(patch) for patch in self.patches))

    def test_group_creation_cleans_failures_after_each_preparatory_step(self):
        page = self.page_for()
        page.evaluate("SETTINGS_TAB = 'profile'; openProfile('', false)")
        for denied_prefix, name in [('userGroups/', 'Fallo Indice'), ('groups/', 'Fallo Metadata')]:
            put_count = len(self.puts)
            self.deny_put_prefixes = {denied_prefix}
            if denied_prefix == 'groups/':
                self.fail_delete_once_prefixes = {'userGroups/'}
            page.locator('#new-group-name').fill(name)
            page.evaluate("createEscapistGroup()")
            page.wait_for_function("name => document.getElementById('profile-status')?.textContent.includes('No se pudo crear') && !Object.values(USER_GROUPS).some(group => group.name === name)", arg=name)
            self.deny_put_prefixes.clear()
            new_paths = [path for path, _ in self.puts[put_count:] if path.startswith('groupMembers/')]
            self.assertEqual(len(new_paths), 1)
            group_id = new_paths[0].split('/')[1]
            self.assertFalse(any(value.get('name') == name for value in self.db.get('groups', {}).values()))
            self.assertFalse(self.db.get('groupMembers', {}).get(group_id))
            self.assertNotIn(group_id, self.db.get('userGroups', {}).get('a', {}))

    def test_v47_deletes_group_routes_before_metadata_and_auxiliary_data(self):
        self.db['groups'] = {'owned': {'name': 'Propio', 'ownerUid': 'a'}}
        self.db['userGroups']['a']['owned'] = {'name': 'Propio', 'role': 'owner', 'status': 'active'}
        self.db['userGroups']['b']['owned'] = {'name': 'Propio', 'role': 'member', 'status': 'active'}
        self.db['groupMembers']['owned'] = {
            'a': {'role': 'owner', 'status': 'active'},
            'b': {'role': 'member', 'status': 'active'}
        }
        self.db['groupRooms']['owned'] = {'olimpo': {'roomName': 'Olimpo'}}
        self.db['groupPendingRooms']['owned'] = {'katrina': {'roomName': 'Katrina'}}
        self.db['groupRoutes']['owned'] = {'r1': {'name': 'Ruta', 'scope': 'group', 'groupId': 'owned', 'ownerUid': 'a', 'roomIds': ['olimpo']}}
        page = self.page_for()
        self.fail_patch_once = True
        page.on('dialog', lambda dialog: dialog.accept())
        page.evaluate("deleteEscapistGroup('owned')")
        page.wait_for_function("!USER_GROUPS.owned")
        self.assertNotIn('owned', self.db['groups'])
        self.assertFalse(self.db['groupMembers'].get('owned'))
        self.assertFalse(self.db['groupRooms'].get('owned'))
        self.assertFalse(self.db['groupPendingRooms'].get('owned'))
        self.assertFalse(self.db['groupRoutes'].get('owned'))
        self.assertNotIn('owned', self.db['userGroups']['a'])
        self.assertNotIn('owned', self.db['userGroups']['b'])
        self.assertIn('groups/owned', self.deletes)
        self.assertEqual(len(self.patches), 2)
        self.assertEqual(self.patches[0], {'groupRoutes/owned/r1': None})

    def test_v47_restores_group_routes_if_metadata_deletion_fails(self):
        route = {'name': 'Ruta', 'description': '', 'scope': 'group', 'groupId': 'owned', 'ownerUid': 'a', 'roomIds': ['olimpo'], 'createdAt': 100, 'updatedAt': 100, 'status': 'active', 'schemaVersion': 1}
        self.db['groups'] = {'owned': {'name': 'Propio', 'ownerUid': 'a'}}
        self.db['userGroups']['a']['owned'] = {'name': 'Propio', 'role': 'owner', 'status': 'active'}
        self.db['groupMembers']['owned'] = {'a': {'role': 'owner', 'status': 'active'}}
        self.db['groupRoutes']['owned'] = {'r1': copy.deepcopy(route)}
        self.fail_delete_once_prefixes = {'groups/'}
        page = self.page_for()
        page.on('dialog', lambda dialog: dialog.accept())
        page.evaluate("deleteEscapistGroup('owned')")
        page.wait_for_function("document.getElementById('profile-status')?.textContent.includes('No se pudo eliminar')")
        self.assertIn('owned', self.db['groups'])
        self.assertEqual(self.db['groupRoutes']['owned']['r1'], route)
        self.assertEqual(self.patches[0], {'groupRoutes/owned/r1': None})
        self.assertEqual(self.patches[1], {'groupRoutes/owned/r1': route})

    def test_group_deletion_falls_back_safely_with_current_production_rules(self):
        self.legacy_group_index_rules = True
        self.db['groups'] = {'owned': {'name': 'Propio', 'ownerUid': 'a'}}
        self.db['userGroups']['a']['owned'] = {'name': 'Propio', 'role': 'owner', 'status': 'active'}
        self.db['userGroups']['b']['owned'] = {'name': 'Propio', 'role': 'member', 'status': 'active'}
        self.db['groupMembers']['owned'] = {
            'a': {'role': 'owner', 'status': 'active'},
            'b': {'role': 'member', 'status': 'active'}
        }
        page = self.page_for()
        page.on('dialog', lambda dialog: dialog.accept())
        page.evaluate("deleteEscapistGroup('owned')")
        page.wait_for_function("!USER_GROUPS.owned")
        self.assertNotIn('owned', self.db['groups'])
        self.assertFalse(self.db['groupMembers'].get('owned'))
        self.assertNotIn('owned', self.db['userGroups']['a'])
        self.assertIn('owned', self.db['userGroups']['b'])
        self.assertIn('groups/owned', self.deletes)
        self.assertEqual(len(self.patches), 1)

    def test_desktop_close_works_with_mouse_and_focus_returns(self):
        self.context.close()
        self.context = self.browser.new_context(viewport={'width': 1280, 'height': 800}, service_workers='block')
        self.context.route('**/*', self.route)
        page = self.page_for()
        page.locator('#search-cat').focus()
        page.evaluate("openDetail('catalogo','olimpo')")
        page.evaluate("() => {const x=document.querySelector('.detail-content');x.insertAdjacentHTML('beforeend','<p>Texto</p>'.repeat(300));x.scrollTop=x.scrollHeight;}")
        button = page.locator('.detail-close')
        self.assertTrue(button.evaluate('(el) => {const r=el.getBoundingClientRect();return document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)===el;}'))
        box = button.bounding_box()
        page.mouse.click(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
        expect(page.locator('#detail-modal')).to_have_attribute('aria-hidden', 'true')
        self.assertTrue(page.locator('#search-cat').evaluate('(el) => document.activeElement === el'))

    def test_close_remains_clickable_after_scroll_resize_and_reopen(self):
        page = self.page_for()
        for width, height in [(390, 844), (844, 390), (390, 430), (1280, 800)]:
            with self.subTest(viewport=f'{width}x{height}'):
                page.set_viewport_size({'width': width, 'height': height})
                page.evaluate("openDetail('catalogo','olimpo')")
                scroll_top = page.evaluate("""() => {
                    document.getElementById('detail-content').insertAdjacentHTML('beforeend', '<p>Texto largo</p>'.repeat(300));
                    const containers = [document.querySelector('.detail-dialog'), document.querySelector('.detail-content')];
                    const scroll = containers.find(el => el.scrollHeight > el.clientHeight + 1);
                    if (!scroll) return 0;
                    scroll.scrollTop = scroll.scrollHeight;
                    return scroll.scrollTop;
                }""")
                self.assertGreater(scroll_top, 0)
                button = page.locator('.detail-close')
                self.assertTrue(button.is_visible())
                box = button.bounding_box()
                self.assertGreaterEqual(box['x'], 0)
                self.assertGreaterEqual(box['y'], 0)
                self.assertLessEqual(box['y'] + box['height'], height + 1)
                hit = button.evaluate('(el) => {const r=el.getBoundingClientRect(); return document.elementFromPoint(r.x+r.width/2,r.y+r.height/2) === el;}')
                self.assertTrue(hit, f'Close obscured at {width}x{height}')
                # Use a real touch at the visible viewport position in mobile emulation.
                # Assert hit testing first; do not force a click through an overlay.
                page.touchscreen.tap(*self.visible_input_point(page, box))
                expect(page.locator('#detail-modal')).to_have_attribute('aria-hidden', 'true')
        page.set_viewport_size({'width': 390, 'height': 844})
        page.evaluate("openDetail('catalogo','katrina')")
        self.assertEqual(page.locator('.detail-dialog').evaluate('(el) => el.scrollTop'), 0)
        page.evaluate("openPendingChoice('catalogo','olimpo')")
        page.keyboard.press('Escape')
        expect(page.locator('#detail-modal')).to_have_attribute('aria-hidden', 'false')
        page.keyboard.press('Escape')
        expect(page.locator('#detail-modal')).to_have_attribute('aria-hidden', 'true')

    def test_home_has_static_content_without_javascript(self):
        catalog = json.loads((ROOT / 'catalog.json').read_text(encoding='utf-8'))
        self.assertEqual(catalog['meta']['count'], len(catalog['catalogo']))
        self.context.close()
        self.context = self.browser.new_context(viewport={'width': 390, 'height': 844}, java_script_enabled=False, service_workers='block')
        self.context.route('**/*', self.route)
        page = self.context.new_page()
        page.goto(self.url, wait_until='load')
        expect(page.get_by_text('Encuentra tu próximo escape.')).to_be_visible()
        self.assertEqual(page.locator('#vault-stat-catalog').text_content(), str(catalog['meta']['count']))
        self.assertEqual(page.locator('#vault-stat-reviews').text_content(), str(self.review_count))
        expect(page.get_by_text('Modo de consulta disponible')).to_be_hidden()

    def test_sherlock_rating_sources(self):
        page = self.page_for()
        rows = page.evaluate("""() => ['sherlock-holmes', 'sherlock-holmes-831511'].map(id => {
          const room = CATALOGO.find(r => r.id === id);
          const rating = globalRatingForRoom(room);
          return [room.empresa, rating.sources.map(s => [s.id, s.votes]).sort(), rating.awardCount];
        })""")
        self.assertEqual(rows, [
            ['Maximum Escape', [['ocioterror', 0], ['todoescaperooms', 20]], 0],
            ['Secretorum', [['todoescaperooms', 34]], 1],
        ])

    def test_isolated_favorites_catalog_filters_and_navigation(self):
        page = self.page_for()
        page.set_viewport_size({"width": 1440, "height": 900})
        page.evaluate("""() => {
            FAVS = new Set(['cain']);
            document.getElementById('search-cat').value = 'Caín';
            renderCatalogo();
        }""")
        hearts = page.locator('#grid-catalogo .fav-btn')
        expect(hearts).to_have_count(3)
        keys = hearts.evaluate_all("els => els.map(el => el.dataset.slug)")
        self.assertEqual(len(set(keys)), 3)
        self.assertNotIn('cain', keys)
        hearts.first.press('Enter')
        expect(page.locator('#grid-catalogo .fav-btn.active')).to_have_count(1)
        self.assertTrue(page.evaluate("FAVS.has('cain')"))
        expect(page.locator('#detail-modal')).not_to_be_visible()
        page.locator('#search-cat').fill('Radios Novikov')
        page.locator('#filter-open-cat').select_option('booking')
        page.locator('#filter-duration-cat').select_option('120')
        page.locator('#filter-jugadores-cat').select_option(index=7)
        cards = page.locator('#grid-catalogo .room-card')
        expect(cards).to_have_count(0)
        page.locator('#filter-jugadores-cat').select_option(index=6)
        expect(cards).to_have_count(1)
        cards.first.press('Enter')
        expect(page.locator('#detail-modal')).to_be_visible()
        for _ in range(10):
            page.keyboard.press('Tab')
            self.assertTrue(page.evaluate("!!document.activeElement.closest('#detail-modal')"))
        page.go_back()
        expect(page.locator('#detail-modal')).not_to_be_visible()
        expect(cards.first).to_be_visible()
        page.go_forward()
        expect(page.locator('#detail-modal')).to_be_visible()
        page.keyboard.press('Escape')
        page.wait_for_function("!location.hash")
        link = page.evaluate("catalogSearchUrl()")
        self.assertNotIn('cain', link)
        other = self.context.new_page()
        other.goto(link)
        expect(other.locator('#search-cat')).to_have_value('Radios Novikov')
        expect(other.locator('#filter-open-cat')).to_have_value('booking')
        expect(other.locator('#grid-catalogo .room-card')).to_have_count(1)
        page.evaluate("clearFilters('cat')")
        page.locator('#catalog-more-top button').click()
        expect(cards.nth(36)).to_be_focused()

    def test_ranking_retry_and_review_lookup(self):
        page = self.context.new_page()
        page.route('**/external_ratings.json', lambda route: route.fulfill(status=503))
        page.goto(self.url)
        page.locator('#tab-rank').click()
        retry = page.get_by_role('button', name='Reintentar', exact=True)
        expect(retry).to_be_visible()
        self.assertFalse(page.evaluate('STATIC_ENHANCEMENTS_LOADED'))
        self.assertEqual(page.locator('#ranking-table tbody tr').count(), 0)
        page.unroute('**/external_ratings.json')
        retry.click()
        page.wait_for_function('STATIC_ENHANCEMENTS_LOADED')
        expect(retry).not_to_be_visible()
        self.assertEqual(page.locator('#ranking-table tbody tr').count(), page.evaluate('rankingRooms().length'))
        self.assertTrue(page.evaluate("""() => {
          const reviews = reviewRooms().map(room => [room, reviewIdentityKeys(room)]);
          return CATALOGO.every(room => {
            const keys = new Set(reviewIdentityKeys(room));
            const first = reviews.find(([,ids]) => ids.some(id => keys.has(id)));
            return theVaultReviewRoomFor(room) === (first ? first[0] : null);
          });
        }"""))

    def test_rank_single_render_and_keyboard_return(self):
        page = self.page_for()
        page.set_viewport_size({"width": 390, "height": 844})
        page.evaluate("""() => {
          const render = renderRanking;
          window.rankRenders = 0;
          renderRanking = () => { window.rankRenders++; render(); };
        }""")
        page.locator('#tab-rank').click()
        rows = page.locator('#ranking-table tbody tr')
        self.assertEqual(rows.count(), page.evaluate('rankingRooms().length'))
        self.assertEqual(page.evaluate('rankRenders'), 1)
        page.locator('#rank-terror-only').click()
        self.assertEqual(rows.count(), page.evaluate('rankingRooms().length'))
        last = rows.last
        target = last.get_attribute('onclick')
        last.press('Enter')
        expect(page.locator('#detail-modal')).to_be_visible()
        page.go_back()
        expect(page.locator('#detail-modal')).not_to_be_visible()
        self.assertEqual(last.get_attribute('onclick'), target)
        expect(last).to_be_focused()
        self.assertEqual(page.evaluate('rankTerrorFilter'), 'only')
        page.go_forward()
        expect(page.locator('#detail-modal')).to_be_visible()
        page.keyboard.press('Escape')
        page.wait_for_function("!location.hash")
        expect(last).to_be_focused()
        self.assertEqual(page.evaluate('ACTIVE_TAB'), 'ranking')

    def test_official_cover_identity_and_priority(self):
        page = self.page_for()
        covers = json.loads((ROOT / 'scripts/official_covers.json').read_text(encoding='utf8'))['covers']
        for width in (390, 1440):
            page.set_viewport_size({'width': width, 'height': 900})
            errors = page.evaluate("""covers => Object.entries(covers).filter(([id, item]) => {
              const room = CATALOGO.find(r => r.id === id);
              if (!room || findDeepLinkTarget('room', slugify(id))?.key !== id) return true;
              const own = {...room, imagen: 'images/brand/social-card.png'};
              const card = catalogImageHtml(room);
              const detail = detailImageHtml(room, 'catalogo');
              return !card.includes(room.imagen || item.path) || !detail.includes(room.imagen || item.path)
                || !catalogImageHtml(own).includes(own.imagen)
                || !detailImageHtml(own, 'catalogo').includes(own.imagen)
                || (!room.imagen && !card.includes('loading="lazy"'));
            }).map(([id]) => id)""", covers)
            self.assertEqual(errors, [])

    def test_mobile_catalog_booking_links_and_rank_thumbnails(self):
        page = self.page_for()
        page.set_viewport_size({"width": 390, "height": 844})
        if not page.locator('#search-cat').is_visible():
            page.locator('#mobile-filter-toggle-cat').click()
        for query, link in [
            ('Space Base Extermination', 'https://spacebase-extermination.es/reservar/'),
            ('Tú también Soñarás', 'https://maytokingdom.es/juegos/tu-tambien-sonaras/#reservas'),
            ('Una Aventura de Leyenda', 'https://maytokingdom.es/juegos/una-aventura-de-leyenda/#reservas'),
            ('Horror Asylum', 'https://horrorasylum.es/'),
        ]:
            page.locator('#search-cat').fill(query)
            page.locator('#grid-catalogo .room-card').first.press('Enter')
            expect(page.locator(f'#detail-content a[href="{link}"]')).to_have_count(1)
            expect(page.locator('#detail-content a[href*="maps/dir"]')).to_have_count(1)
            page.keyboard.press('Escape')
            page.wait_for_function("!location.hash")
        page.locator('#tab-rank').click()
        thumb = page.locator('#ranking-table .rank-mobile-thumb img').nth(80)
        thumb.scroll_into_view_if_needed()
        page.wait_for_function("document.querySelectorAll('#ranking-table .rank-mobile-thumb img')[80]?.naturalWidth > 0")

    def test_catalog_navigation_relevance_and_recommendation_reset(self):
        page = self.page_for()
        page.set_viewport_size({"width": 1440, "height": 900})
        search = page.locator('#search-cat')
        cards = page.locator('#grid-catalogo .room-card')
        expect(cards).to_have_count(36)
        page.locator('#catalog-more-top button').click()
        expect(cards).to_have_count(72)
        search.fill('Virus')
        page.locator('#sort-cat-name').click()
        expect(cards.first).to_contain_text('Can Farigola')
        page.locator('#sort-cat-relevance').click()
        expect(cards.first).to_contain_text('Escapeleku', ignore_case=True)
        fav = cards.first.locator('button.fav-btn')
        self.assertIn('Virus', fav.get_attribute('aria-label'))
        self.assertGreaterEqual(fav.bounding_box()['width'], 40)
        page.locator('#tab-vault').click()
        page.go_back()
        expect(search).to_be_visible()
        expect(search).to_have_value('Virus')
        page.go_forward()
        expect(page.locator('#panel-thevault')).to_be_visible()
        page.locator('#assistant-toggle').click()
        page.locator('#assistant-place').fill('Barcelona')
        players = page.locator('#assistant-players')
        players.fill('4')
        page.locator('#assistant-status').select_option('all')
        page.locator('[onclick="recommendRooms()"]').click()
        results = page.locator('#assistant-results')
        expect(results.locator('[onclick]').first).to_be_visible()
        players.fill('99')
        expect(results.locator('[onclick]')).to_have_count(0)
        expect(results).to_contain_text('Han cambiado')

    def test_removed_catalog_card_favicon_error_preserves_search_and_fallback(self):
        page = self.page_for()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.locator('#mobile-filter-toggle-cat').click()
        page.locator('#search-cat').fill('La Sucursal')
        expect(page.locator('#grid-catalogo .room-card')).to_have_count(1)
        page.evaluate("""() => {
            const wrapper = document.createElement('div');
            wrapper.innerHTML = faviconHtml('https://example.test', 'card-logo');
            const favicon = wrapper.firstElementChild;
            const image = favicon.querySelector('img');
            image.removeAttribute('src');
            document.querySelector('#grid-catalogo .room-card').append(favicon);
            window.__lateFavicon = image;
        }""")
        page.locator('#search-cat').fill('La Iglesia del Pacto Nuevo')
        expect(page.locator('#grid-catalogo .room-card')).to_have_count(1)
        self.assertFalse(page.evaluate('window.__lateFavicon.isConnected'))
        page.evaluate("window.__lateFavicon.onerror(new Event('error'))")
        self.assertIn('La Iglesia del Pacto Nuevo', page.locator('#grid-catalogo .room-card').inner_text())
        fallback = page.evaluate("""() => {
            const wrapper = document.createElement('div');
            wrapper.innerHTML = faviconHtml('https://example.test', 'card-logo');
            const favicon = wrapper.firstElementChild;
            const image = favicon.querySelector('img');
            image.removeAttribute('src');
            document.querySelector('#grid-catalogo .room-card').append(favicon);
            image.onerror(new Event('error'));
            return [image.style.display, image.nextElementSibling.style.display];
        }""")
        self.assertEqual(fallback, ['none', 'block'])
        self.assertEqual(errors, [])

    def test_reviews_filters_missing_metadata_and_empty_state(self):
        page = self.context.new_page()
        page.goto(f'{self.url}/reviews/', wait_until='load')
        expect(page.locator('[data-review-card]').first).to_be_visible()
        page.locator('#review-search').fill('texto que no existe en ninguna review')
        expect(page.locator('#review-empty')).to_be_visible()
        self.assertEqual(page.locator('[data-review-card]:visible').count(), 0)
        page.locator('#review-search').fill('Jurásico')
        self.assertEqual(page.locator('[data-review-card]:visible').count(), 1)

    def test_profile_cta_uses_login_or_profile_for_current_auth_state(self):
        page = self.context.new_page()
        page.goto(self.url, wait_until='load')
        self.assertEqual(page.evaluate("""() => {
            let called = ''; AUTH_USER = null; signInGoogle = () => called = 'login';
            openEscapistProfileCta(); return called;
        }"""), 'login')
        self.assertEqual(page.evaluate("""() => {
            let called = ''; AUTH_USER = {uid: 'test'}; openProfile = () => called = 'profile';
            openEscapistProfileCta(); return called;
        }"""), 'profile')

    def test_public_profile_settings_publish_hide_and_withdraw_a_sanitized_firebase_projection(self):
        page = self.page_for()
        private_uid = 'private-fixture-uid-should-never-render'
        private_email = 'private-fixture@example.test'
        page.evaluate("""([uid,email]) => {
            AUTH_USER = {uid,email}; AUTH_TOKEN = 'browser-test-token'; USER_ID = uid; PUBLIC_PROFILE_CONTROL = null;
            USER_PROFILE = {publicName:'Isaac',equippedAvatar:'avatar_vault',equippedFrame:'gold',equippedTitle:'Escapista legendario'};
            USER_ROOM_STATES = {olimpo:{id:'olimpo',nombre:'Olimpo',done:true,pending:false,updatedAt:100}};
            GROUP_ROOMS = {g1:{katrina:{roomName:'Katrina'},enterprises:{roomName:'Abduction Enterprises'}}};
            openProfile('',false);
        }""", [private_uid, private_email])
        expect(page.locator('#public-profile-demo-settings .public-profile-demo-badge')).to_be_visible()
        self.assertFalse(page.locator('#public-profile-published').is_checked())
        page.locator('#public-profile-username').fill('ISAAC')
        page.locator('#public-profile-published').check(force=True)
        page.locator('#public-show-avatar').check()
        page.locator('#public-show-stats').check()
        page.locator('#public-show-achievements').check()
        page.locator('#public-show-groups').check()
        page.get_by_role('button', name='Guardar perfil público').click()
        page.wait_for_function("document.getElementById('public-profile-demo-status')?.textContent.trim().length > 0")
        expect(page.locator('#public-profile-demo-status')).to_contain_text('Perfil publicado')
        page.wait_for_function("PUBLIC_PROFILE_CONTROL?.published === true")
        view = self.db['publicProfiles']['isaac']['view']
        serialized = json.dumps(view)
        self.assertNotIn(private_uid, serialized)
        self.assertNotIn(private_email, serialized)
        self.assertEqual(self.db['publicProfileControls'][private_uid]['currentUsername'], 'isaac')
        self.assertEqual(view['stats']['personalEscapes'], 1)
        self.assertEqual(view['groupCount'], 2)
        self.assertNotIn('groupRooms', serialized)
        self.assertNotIn('groupPendingRooms', serialized)
        page.locator('#public-show-achievements').uncheck()
        page.get_by_role('button', name='Guardar perfil público').click()
        page.wait_for_function("!PUBLIC_PROFILE_CONTROL.visibility.showAchievements")
        self.assertNotIn('achievements', self.db['publicProfiles']['isaac']['view'])
        page.locator('#public-profile-published').uncheck(force=True)
        page.get_by_role('button', name='Guardar perfil público').click()
        page.wait_for_function("PUBLIC_PROFILE_CONTROL?.published === false")
        self.assertNotIn('view', self.db['publicProfiles'].get('isaac', {}))

    def test_detail_separates_global_index_and_vault_score(self):
        page = self.page_for()
        page.evaluate("openDetail('hechos','jurasico')")
        comparison = page.locator('.detail-score-comparison')
        expect(comparison.get_by_text('Índice / nota global')).to_be_visible()
        expect(comparison.get_by_text('The Vault Score')).to_be_visible()
        self.assertIn('fuente', comparison.text_content())

    def test_route_planner_personal_and_group_pending_stay_separate(self):
        page = self.page_for()
        page.evaluate("openRoutePlanner('g2')")
        page.wait_for_selector('#route-scope')
        self.assertEqual(page.locator('#route-scope').input_value(), 'g2')
        self.assertEqual(page.locator('#route-scope option').count(), 3)
        expect(page.locator('#route-priority option[value="pending"]')).to_have_count(1)
        expect(page.locator('#route-priority option[value="unplayed"]')).to_have_text('Sin registrar como hecha en el grupo')
        self.assertEqual(page.locator('#route-players').input_value(), '2')
        page.locator('#route-zone-level').select_option('city')
        page.locator('#route-zone-value').select_option(label='Madrid')
        page.locator('#route-count').select_option('1')
        page.get_by_role('button', name='Generar rutas').click()
        expect(page.locator('.route-room-card').first).to_be_visible()
        planner_text = page.locator('#route-planner-content').inner_text()
        self.assertIn('No consta como hecha por el grupo', planner_text)
        self.assertNotIn('Nadie del grupo', planner_text)
        self.assertNotRegex(planner_text, r'\b\d+ de \d+.*hech')
        personal_before = copy.deepcopy(self.db['users']['a']['roomStates'])
        page.locator('.route-room-card').first.get_by_role('button', name='Marcar pendiente').click()
        page.wait_for_function("Object.keys(GROUP_PENDING_ROOMS.g2 || {}).length > 0")
        self.assertEqual(self.db['users']['a']['roomStates'], personal_before)
        self.assertTrue(self.db['groupPendingRooms']['g2'])

    def test_route_planner_without_groups_uses_personal_scope(self):
        self.db['userGroups']['a'] = {}
        page = self.page_for()
        page.evaluate("openRoutePlanner()")
        page.wait_for_selector('#route-scope')
        self.assertEqual(page.locator('#route-scope option').count(), 1)
        self.assertEqual(page.locator('#route-scope').input_value(), '')
        page.locator('#route-zone-value').select_option(label='Madrid')
        page.locator('#route-count').select_option('1')
        page.get_by_role('button', name='Generar rutas').click()
        expect(page.locator('.route-room-card').first).to_be_visible()
        page.evaluate("""() => {
            USER_GROUPS = {g1: {name: 'Grupo único', status: 'active'}};
            const config = {...ROUTE_PLANNER_STATE, scope: 'g1'};
            document.getElementById('route-planner-content').innerHTML = routePlannerFormHtml(config);
        }""")
        self.assertEqual(page.locator('#route-scope option').count(), 2)

    def test_route_planner_mobile_sizes_close_focus_and_no_overflow(self):
        page = self.page_for()
        for width, height in ((375, 812), (390, 844), (430, 900), (768, 1024), (1280, 800)):
            with self.subTest(viewport=f'{width}x{height}'):
                page.set_viewport_size({'width': width, 'height': height})
                page.evaluate("openRoutePlanner('g1')")
                page.wait_for_selector('#route-scope')
                page.locator('#route-zone-value').select_option(label='Madrid')
                page.locator('#route-count').select_option('5')
                page.get_by_role('button', name='Generar rutas').click()
                expect(page.locator('.route-proposal').first).to_be_visible()
                dimensions = page.locator('#route-planner-modal .route-planner-dialog').evaluate("el => ({scrollWidth:el.scrollWidth,clientWidth:el.clientWidth})")
                self.assertLessEqual(dimensions['scrollWidth'], dimensions['clientWidth'] + 1)
                close = page.locator('#route-planner-modal .profile-close')
                self.assertTrue(close.is_visible())
                if width == 390:
                    close.focus()
                    page.keyboard.press('Shift+Tab')
                    self.assertTrue(page.evaluate("document.querySelector('.route-planner-dialog').contains(document.activeElement)"))
                page.keyboard.press('Escape')
                expect(page.locator('#route-planner-modal')).to_have_attribute('aria-hidden', 'true')

    def test_save_personal_route_from_planner_and_derive_progress(self):
        page = self.page_for()
        page.evaluate("SETTINGS_TAB='profile';const m=document.getElementById('profile-modal');m.classList.add('open');m.setAttribute('aria-hidden','false');renderProfile()")
        expect(page.locator('.profile-section', has_text='Mis rutas')).to_contain_text('Todavía no tienes rutas guardadas')
        page.evaluate("closeProfile()")
        page.evaluate("openRoutePlanner()")
        page.locator('#route-zone-value').select_option(label='Madrid')
        page.locator('#route-count').select_option('3')
        page.get_by_role('button', name='Generar rutas').click()
        page.locator('.route-proposal').first.get_by_role('button', name='Guardar ruta').click()
        expect(page.locator('#saved-route-modal')).to_have_attribute('aria-hidden', 'false')
        self.enter_saved_route_name(page, 'Vitoria 2027')
        page.locator('#saved-route-date').fill('2027-04-10')
        page.locator('#saved-route-modal').get_by_role('button', name='Guardar ruta', exact=True).click()
        # WebKit can pause requestAnimationFrame while replacing the save modal;
        # use interval polling for this asynchronous persistence assertion.
        page.wait_for_function("Object.values(USER_ROUTES).some(route => route.name === 'Vitoria 2027')", polling=100, timeout=60_000)
        route = next(iter(self.db['userRoutes']['a'].values()))
        self.assertEqual(route['scope'], 'personal')
        self.assertEqual(len(route['roomIds']), 3)
        self.assertFalse(any('done' in key.lower() or 'pending' in key.lower() for key in route))
        first_id = route['roomIds'][0]
        page.evaluate("id => { const room=savedRouteCatalogRoom(id); USER_ROOM_STATES[scopeRoomKey(room)]={done:true,pending:false}; renderProfile(); }", first_id)
        page.evaluate("SETTINGS_TAB='profile'; const m=document.getElementById('profile-modal');m.classList.add('open');m.setAttribute('aria-hidden','false');renderProfile()")
        card = page.locator('.saved-route-card', has_text='Vitoria 2027')
        expect(card).to_contain_text('1 / 3 completadas')

    def test_group_route_owner_can_create_and_member_can_only_read(self):
        self.db['groups'] = {'g1': {'name': 'Grupo Uno', 'ownerUid': 'a'}}
        self.db['groupMembers']['g1']['a']['role'] = 'owner'
        self.db['userGroups']['a']['g1'].update({'role': 'owner', 'status': 'active'})
        owner = self.page_for('a')
        owner.evaluate("openRoutePlanner('g1')")
        owner.locator('#route-zone-value').select_option(label='Madrid')
        owner.locator('#route-count').select_option('2')
        owner.get_by_role('button', name='Generar rutas').click()
        owner.locator('.route-proposal').first.get_by_role('button', name='Guardar ruta').click()
        self.enter_saved_route_name(owner, 'Ruta Grupo Uno')
        owner.locator('#saved-route-modal').get_by_role('button', name='Guardar ruta', exact=True).click()
        owner.wait_for_function("!!Object.values(GROUP_ROUTES.g1 || {}).length")
        route_id = next(iter(self.db['groupRoutes']['g1']))
        self.assertEqual(self.db['groupRoutes']['g1'][route_id]['ownerUid'], 'a')
        member = self.page_for('b')
        # Force the same foreground refresh used by the app. WebKit can finish
        # the fixture bootstrap before the routed write is visible to its next
        # queued GET when two pages share one mocked Firebase context.
        member.evaluate("loadSavedRoutes(true)")
        member.wait_for_function("Object.values(GROUP_ROUTES.g1 || {}).some(route => route.name === 'Ruta Grupo Uno')")
        member.evaluate("SETTINGS_TAB='profile';const m=document.getElementById('profile-modal');m.classList.add('open');m.setAttribute('aria-hidden','false');renderProfile()")
        card = member.locator('.saved-route-card', has_text='Ruta Grupo Uno')
        expect(card).to_be_visible()
        card.get_by_role('button', name='Ver ruta').click()
        expect(member.locator('#saved-route-edit-name')).to_be_disabled()
        expect(member.get_by_role('button', name='Guardar cambios')).to_have_count(0)

    def test_edit_reorder_add_remove_and_delete_saved_route(self):
        self.db['userRoutes']['a']['r1'] = {
            'name': 'Ruta editable', 'description': '', 'scope': 'personal', 'ownerUid': 'a',
            'roomIds': ['olimpo', 'katrina'], 'createdAt': 100, 'updatedAt': 100, 'status': 'active', 'schemaVersion': 1
        }
        page = self.page_for()
        page.evaluate("openSavedRoute('r1','personal','')")
        page.locator('.saved-route-detail-room').nth(1).get_by_role('button', name='Subir Katrina').click()
        page.wait_for_function("USER_ROUTES.r1.roomIds[0] === 'katrina'")
        self.assertEqual(self.db['userRoutes']['a']['r1']['roomIds'][0], 'katrina')
        added_id = 'pesadillas-827641'
        options = page.locator('#saved-route-room-options option').evaluate_all(
            "opts => opts.map(o => o.value).filter(v => v.includes('Pesadillas') && v.endsWith(' · pesadillas-827641'))")
        self.assertEqual(len(options), 1)
        self.assertIn('Orihuela', options[0])
        page.locator('#saved-route-add-room').fill(options[0])
        page.get_by_role('button', name='Añadir sala').click()
        page.wait_for_function("id => USER_ROUTES.r1.roomIds.includes(id)", arg=added_id)
        self.assertEqual(self.db['userRoutes']['a']['r1']['roomIds'], ['katrina', 'olimpo', added_id])
        page.locator('.saved-route-detail-room').filter(has_text='Olimpo').get_by_role('button', name='Quitar Olimpo').click()
        page.wait_for_function("!USER_ROUTES.r1.roomIds.includes('olimpo')")
        page.locator('#saved-route-edit-name').fill('Ruta editada')
        page.get_by_role('button', name='Guardar cambios').click()
        page.wait_for_function("USER_ROUTES.r1.name === 'Ruta editada'")
        page.on('dialog', lambda dialog: dialog.accept())
        page.get_by_role('button', name='Eliminar ruta').click()
        page.wait_for_function("!USER_ROUTES.r1")
        self.assertNotIn('r1', self.db['userRoutes']['a'])

    def test_official_route_is_immutable_and_can_be_registered(self):
        page = self.page_for()
        official_id = page.evaluate("PROGRESS_ROUTES.find(route => officialRouteResolved(route).complete)?.id || ''")
        self.assertTrue(official_id, 'Se necesita al menos una ruta oficial completamente resoluble')
        page.evaluate("id => openOfficialRoute(id)", official_id)
        expect(page.locator('#saved-route-modal')).to_have_attribute('aria-hidden', 'false')
        expect(page.get_by_role('button', name='Guardar cambios')).to_have_count(0)
        page.get_by_role('button', name='Registrar esta ruta').click()
        page.locator('#saved-route-name').fill('Mi ruta oficial')
        page.locator('#saved-route-modal').get_by_role('button', name='Guardar ruta', exact=True).click()
        page.wait_for_function("Object.values(USER_ROUTES).some(route => route.name === 'Mi ruta oficial')")
        route = next(value for value in self.db['userRoutes']['a'].values() if value['name'] == 'Mi ruta oficial')
        self.assertEqual(route['officialRouteId'], official_id)

    def test_ambiguous_official_routes_stay_visible_but_cannot_be_registered(self):
        page = self.page_for()
        self.assertEqual(page.evaluate("PROGRESS_ROUTES.filter(route => officialRouteResolved(route).complete).length"), 8)
        expected = {
            'movie-route': ('Room Angie 2', ['room-angie', 'roomangie-2']),
            'panic-tour': ('IN', ['in', 'in-barcelona'])
        }
        for route_id in ('movie-route', 'panic-tour'):
            with self.subTest(route=route_id):
                self.assertTrue(page.evaluate("id => !!PROGRESS_ROUTES.find(item=>item.id===id)?.registrationBlocked", route_id))
                self.assertFalse(page.evaluate("id => officialRouteResolved(PROGRESS_ROUTES.find(item=>item.id===id)).complete", route_id))
                candidates = page.evaluate("""id => { const route=PROGRESS_ROUTES.find(item=>item.id===id); const entry=officialRouteResolved(route).entries.find(item=>item.matchCount>1); return entry ? CATALOGO.filter(room=>routeRoomMatches(room,entry.requirement)).map(room=>String(room.id)).sort() : null; }""", route_id)
                if candidates is not None:
                    self.assertEqual(candidates, expected[route_id][1])
                page.evaluate("id => openOfficialRoute(id)", route_id)
                expect(page.locator('#saved-route-modal')).to_have_attribute('aria-hidden', 'false')
                warning = page.locator('#saved-route-modal .review-empty').first.text_content()
                self.assertTrue('no tienen una ficha canónica inequívoca' in warning or expected[route_id][0] in warning, warning)
                expect(page.get_by_role('button', name='Registrar esta ruta')).to_have_count(0)
                page.keyboard.press('Escape')

    def test_missing_catalog_room_and_saved_route_mobile_accessibility(self):
        self.db['userRoutes']['a']['missing'] = {
            'name': 'Ruta con sala cerrada', 'description': '', 'scope': 'personal', 'ownerUid': 'a',
            'roomIds': ['olimpo', 'sala-retirada-del-catalogo'], 'createdAt': 100, 'updatedAt': 100, 'status': 'active', 'schemaVersion': 1
        }
        page = self.page_for()
        self.assertEqual(page.evaluate("savedRouteCatalogRoom('abduction_enterprises')?.id"), 'enterprises')
        self.assertEqual(page.evaluate("normalizeSavedRouteIdsForWrite(['abduction_enterprises','enterprises'])"), ['enterprises'])
        self.assertEqual(page.evaluate("normalizeSavedRouteIdsForWrite(['olimpo'])"), ['olimpo'])
        self.assertTrue(page.evaluate("() => { try { normalizeSavedRouteIdsForWrite(['sala-inexistente']); return false; } catch (_) { return true; } }"))
        self.assertEqual(page.evaluate("normalizeSavedRouteIdsForWrite(['sala-retirada-del-catalogo'], true)"), ['sala-retirada-del-catalogo'])
        self.assertTrue(page.evaluate("""() => { const rooms=CATALOGO.filter(room=>routePlannerReliableLocation(room)).slice(0,2); return !!savedRouteMapHtml({scope:'personal',roomIds:rooms.map(room=>String(room.id))}); }"""))
        page.evaluate("""() => {
          window.routeProbe = {pins: [], lines: 0};
          ensureLeafletAssets = async () => true;
          window.L = {
            map: () => ({fitBounds(){}, remove(){}, invalidateSize(){}}),
            tileLayer: () => ({addTo(){}}),
            marker: pair => ({addTo: () => ({bindPopup: label => routeProbe.pins.push({pair,label})})}),
            latLngBounds: () => ({pad(){}}),
            polyline: () => { routeProbe.lines++; return {addTo(){}}; }
          };
        }""")
        for width, height in ((375, 812), (390, 844), (430, 900), (768, 1024), (1280, 800)):
            with self.subTest(viewport=f'{width}x{height}'):
                page.set_viewport_size({'width': width, 'height': height})
                pin_count = page.evaluate("routeProbe.pins.length") + 1
                page.evaluate("openSavedRoute('missing','personal','')")
                expect(page.get_by_text('Sala no disponible en el catálogo')).to_be_visible()
                expect(page.locator('#saved-route-map')).to_be_visible()
                expect(page.locator('#saved-route-modal .route-planner-label').filter(
                    has_text='Sin ubicación confirmada: 2. Sala sin identificar')).to_be_visible()
                page.wait_for_function("n => routeProbe.pins.length >= n", arg=pin_count)
                self.assertEqual(page.evaluate("routeProbe.pins.length"), pin_count)
                self.assertEqual(page.evaluate("routeProbe.lines"), 0)
                self.assertEqual(page.evaluate("routeProbe.pins.at(-1).label"), '1. Olimpo')
                self.assertTrue(page.evaluate("""() => {
                    const coord = routePlannerReliableLocation(savedRouteCatalogRoom('olimpo'));
                    const pair = routeProbe.pins.at(-1).pair;
                    return pair[0] === coord.lat && pair[1] === coord.lon;
                }"""))
                self.assertNotIn('km en línea recta', page.locator('#saved-route-modal').inner_text())
                dimensions = page.locator('#saved-route-modal .route-planner-dialog').evaluate("el => ({scrollWidth:el.scrollWidth,clientWidth:el.clientWidth})")
                self.assertLessEqual(dimensions['scrollWidth'], dimensions['clientWidth'] + 1)
                close = page.locator('#saved-route-modal .profile-close')
                close.focus(); page.keyboard.press('Shift+Tab')
                self.assertTrue(page.evaluate("document.querySelector('#saved-route-modal .route-planner-dialog').contains(document.activeElement)"))
                page.keyboard.press('Escape')
                expect(page.locator('#saved-route-modal')).to_have_attribute('aria-hidden', 'true')

    def test_home_reviews_and_controls_have_no_horizontal_overflow(self):
        page = self.context.new_page()
        for path in ('/', '/reviews/'):
            page.goto(f'{self.url}{path}', wait_until='load')
            for width, height in ((375, 812), (390, 844), (430, 900), (768, 1024), (1280, 800)):
                with self.subTest(path=path, viewport=f'{width}x{height}'):
                    page.set_viewport_size({'width': width, 'height': height})
                    dimensions = page.evaluate('({scrollWidth: document.documentElement.scrollWidth, clientWidth: document.documentElement.clientWidth})')
                    # Windows WebKit exposes CSS pixels at the OS display scale while
                    # scrollWidth uses the configured Playwright viewport coordinates.
                    available_width = width if self.browser_name == 'webkit' else dimensions['clientWidth']
                    self.assertLessEqual(dimensions['scrollWidth'], available_width + 1)

    def test_canonical_review_registry_count_abduction_cover_and_share(self):
        page = self.context.new_page()
        page.goto(self.url, wait_until='load')
        page.wait_for_function("count => STATIC_PUBLISHED_REVIEWS_LOADED && Object.keys(STATIC_PUBLISHED_REVIEWS).length === count", arg=self.review_count)
        result = page.evaluate("""() => {
          const room = reviewRooms().find(item => item.id === 'enterprises');
          return {
            registry: Object.keys(STATIC_PUBLISHED_REVIEWS).length,
            runtime: reviewRooms().length,
            count: publicReviewCount(),
            name: room?.nombre,
            cover: latestReviewThumbPath(room),
            coverFallback: canonicalReviewCoverPath(room),
            share: getReviewShareUrl(room),
            slugs: reviewRooms().map(getReviewShareUrl)
          };
        }""")
        self.assertEqual((result['registry'], result['runtime'], result['count']), (self.review_count,) * 3)
        self.assertEqual(result['name'], 'Abduction Enterprises')
        self.assertIn('abduction-enterprises.webp', result['cover'])
        self.assertIn('enterprises.jpg', result['coverFallback'])
        self.assertEqual(result['share'], f'{self.url}/reviews/abduction-enterprises/')
        self.assertEqual(len(result['slugs']), len(set(result['slugs'])))
        page.goto(f'{self.url}/reviews/', wait_until='load')
        self.assertEqual(page.locator('[data-review-card]').count(), self.review_count)
        expect(page.locator('[data-review-card]', has_text='Abduction Enterprises')).to_be_visible()
        page.goto(f'{self.url}/reviews/abduction-enterprises/', wait_until='load')
        expect(page.locator('h1')).to_have_text('Abduction Enterprises')
        self.assertEqual(page.locator('link[rel="canonical"]').get_attribute('href'), 'https://thevaultescape.com/reviews/abduction-enterprises/')

    def test_authenticated_home_has_no_duplicate_shortcut_nav_and_merges_real_activity(self):
        page = self.page_for()
        page.evaluate("""() => {
          USER_ROOM_STATES.olيمpo = undefined;
          USER_ROOM_STATES.katrina = {id:'katrina',nombre:'Katrina',pending:true,done:false,updatedAt:10};
          ACTIVE_TAB='thevault'; renderVaultGuide();
        }""".replace('olيمpo', 'olimpo'))
        self.assertEqual(page.locator('.vault-home-actions').count(), 0)
        activity = page.locator('.vault-home-section', has_text='Actividad reciente')
        expect(activity).to_contain_text('Abduction Enterprises')
        expect(activity).to_contain_text('Review publicada')
        page.set_viewport_size({'width': 768, 'height': 1024})
        dimensions = page.evaluate('({scrollWidth: document.documentElement.scrollWidth, clientWidth: document.documentElement.clientWidth})')
        available_width = 768 if self.browser_name == 'webkit' else dimensions['clientWidth']
        self.assertLessEqual(dimensions['scrollWidth'], available_width + 1)

    def test_done_played_at_today_custom_unknown_and_legacy(self):
        page = self.page_for()
        self.assertTrue(page.evaluate("isValidPlayedAt('2024-02-29')"))
        self.assertFalse(page.evaluate("isValidPlayedAt('2024-02-31')"))
        self.assertFalse(page.evaluate("isValidPlayedAt('2023-02-29')"))
        page.evaluate("openPlayedAtChoice('catalogo','olimpo',false)")
        page.get_by_role('button', name='Hoy').click()
        page.wait_for_function("USER_ROOM_STATES.olিমpo?.done === true".replace('olিমpo', 'olimpo'))
        today = page.evaluate('localTodayIso()')
        self.assertEqual(self.db['users']['a']['roomStates']['olimpo']['playedAt'], today)
        page.evaluate("openPlayedAtChoice('catalogo','olimpo',true)")
        page.locator('#played-at-date').fill('2024-05-17')
        page.get_by_role('button', name='Guardar fecha elegida').click()
        page.wait_for_function("USER_ROOM_STATES.olিমpo?.playedAt === '2024-05-17'".replace('olিমpo', 'olimpo'))
        self.assertEqual(self.db['users']['a']['roomStates']['olimpo']['playedAt'], '2024-05-17')
        page.evaluate("openPlayedAtChoice('catalogo','olimpo',true)")
        page.get_by_role('button', name='No recuerdo').click()
        page.wait_for_function("USER_ROOM_STATES.olիմpo?.done && !USER_ROOM_STATES.olիմpo?.playedAt".replace('olիմpo', 'olimpo'))
        self.assertNotIn('playedAt', self.db['users']['a']['roomStates']['olimpo'])
        legacy = self.db['users']['a']['roomStates'].get('bajo_segunda') or self.db['users']['a']['roomStates']['parasomnia_bajo_2']
        self.assertNotIn('playedAt', legacy)

    def test_auth_timeout_exits_connecting_state(self):
        page = self.context.new_page()
        page.goto(f'{self.url}/?authdebug=1', wait_until='load')
        result = page.evaluate("""async () => {
          setAuthFlowState('connecting');
          try { await withAuthTimeout(new Promise(() => {}), 20, 'test-timeout'); } catch (error) { setAuthFailureState(error); }
          return {state: AUTH_FLOW_STATE, error: AUTH_FLOW_ERROR, hasRecoveryCopy: renderAuthStatus.toString().includes('TIMEOUT') && renderAuthStatus.toString().includes('Reintentar')};
        }""")
        self.assertEqual(result['state'], 'timeout')
        self.assertEqual(result['error'], 'auth/timeout')
        self.assertTrue(result['hasRecoveryCopy'])

    def test_auth_debug_context_methods_popup_redirect_events_and_redaction(self):
        normal = self.context.new_page()
        normal.goto(self.url, wait_until='load')
        self.assertEqual(normal.locator('#auth-debug-panel').count(), 0)
        normal.close()

        popup_without_debug = self.context.new_page()
        popup_without_debug.goto(f'{self.url}/?authmethod=popup', wait_until='load')
        popup_override_ignored = popup_without_debug.evaluate("""() => ({
          debug: AUTH_DEBUG_ENABLED,
          requested: AUTH_DEBUG_REQUESTED_METHOD,
          standalone: authMethodForContext({embedded:false, standalone:true, requested:'popup'})
        })""")
        self.assertEqual(popup_override_ignored, {'debug': False, 'requested': '', 'standalone': 'popup'})
        popup_without_debug.close()

        redirect_without_debug = self.context.new_page()
        redirect_without_debug.goto(f'{self.url}/?authmethod=redirect', wait_until='load')
        redirect_override_ignored = redirect_without_debug.evaluate("""() => ({
          debug: AUTH_DEBUG_ENABLED,
          requested: AUTH_DEBUG_REQUESTED_METHOD,
          browser: authMethodForContext({embedded:false, standalone:false, requested:'redirect'})
        })""")
        self.assertEqual(redirect_override_ignored, {'debug': False, 'requested': '', 'browser': 'popup'})
        redirect_without_debug.close()

        page = self.context.new_page()
        page.goto(f'{self.url}/?authdebug=1&authmethod=popup', wait_until='load')
        expect(page.locator('#auth-debug-panel')).to_be_visible()
        methods = page.evaluate("""() => ({
          desktop:authMethodForContext({embedded:false,standalone:false,requested:''}),
          mobileBrowser:authMethodForContext({embedded:false,standalone:false,requested:''}),
          standaloneDefault:authMethodForContext({embedded:false,standalone:true,requested:''}),
          standaloneCrossOrigin:authMethodForContext({embedded:false,standalone:true,sameOriginHelper:false}),
          standaloneSameOrigin:authMethodForContext({embedded:false,standalone:true,sameOriginHelper:true}),
          embedded:authMethodForContext({embedded:true,standalone:true,sameOriginHelper:true}),
          candidateSameOrigin:usesSameOriginAuthHelper('thevaultescape.com','https://thevaultescape.com'),
          legacyCrossOrigin:usesSameOriginAuthHelper('scapesrooms.firebaseapp.com','https://thevaultescape.com')
        })""")
        self.assertEqual(methods, {
            'desktop': 'popup', 'mobileBrowser': 'popup', 'standaloneDefault': 'popup',
            'standaloneCrossOrigin': 'popup', 'standaloneSameOrigin': 'redirect',
            'embedded': 'blocked-embedded-browser', 'candidateSameOrigin': True,
            'legacyCrossOrigin': False
        })

        init_result = page.evaluate("""async () => {
          window.__authCallbacks=[];
          const authObject={
            currentUser:null,
            setPersistence:async () => {},
            getRedirectResult:async () => null,
            onAuthStateChanged:callback => {
              window.__authCallbacks.push(callback);
              setTimeout(() => callback(null), 0);
              return () => { window.__authCallbacks=window.__authCallbacks.filter(item => item !== callback); };
            }
          };
          const authFactory=() => authObject;
          authFactory.Auth={Persistence:{LOCAL:'local'}};
          authFactory.GoogleAuthProvider=function(){};
          window.firebase={apps:[],initializeApp:()=>({}),auth:authFactory};
          firebaseAuthConfigured=()=>true;
          FIREBASE_APP=null; FIREBASE_AUTH=null; GOOGLE_PROVIDER=null; AUTH_REDIRECT_CHECKED=false;
          await initFirebaseAuth();
          return authDebugSnapshot();
        }""")
        self.assertEqual(init_result['persistence'], 'LOCAL')
        self.assertEqual(init_result['redirectResult'], 'null')
        self.assertTrue(any(event['phase'] == 'getRedirectResult' and event['status'] == 'null' for event in init_result['events']))
        self.assertTrue(any(event['phase'] == 'onAuthStateChanged' and event['status'] == 'fired' and event['detail'] == 'null' for event in init_result['events']))

        legacy_redirect = page.evaluate("""async () => {
          const user={uid:'legacy-transition-user',getIdToken:async()=> 'legacy-transition-token'};
          FIREBASE_AUTH.currentUser=user;
          FIREBASE_AUTH.getRedirectResult=async()=>({user});
          FIREBASE_AUTH.onAuthStateChanged=callback => { setTimeout(()=>callback(user),0); return () => {}; };
          AUTH_REDIRECT_CHECKED=false;
          await initFirebaseAuth();
          return {state:AUTH_FLOW_STATE,events:[...AUTH_DEBUG_EVENTS]};
        }""")
        self.assertEqual(legacy_redirect['state'], 'authenticated')
        self.assertTrue(any(event['phase'] == 'getRedirectResult' and event['status'] == 'success' for event in legacy_redirect['events']))

        current_redirect = page.evaluate("""async () => {
          const user={uid:'redirect-private-user',getIdToken:async()=> 'redirect-private-token'};
          FIREBASE_AUTH.currentUser=user;
          FIREBASE_AUTH.getRedirectResult=async()=>({user});
          FIREBASE_AUTH.onAuthStateChanged=callback=>{setTimeout(()=>callback(user),0);return ()=>{};};
          AUTH_REDIRECT_CHECKED=false;
          sessionStorage.setItem('vault-auth-redirect-pending','1');
          await initFirebaseAuth();
          return authDebugSnapshot();
        }""")
        self.assertEqual(current_redirect['authFlowState'], 'authenticated')
        self.assertEqual(current_redirect['redirectResult'], 'success')
        self.assertFalse(current_redirect['redirectPending'])
        self.assertNotIn('redirect-private-user', json.dumps(current_redirect))
        self.assertNotIn('redirect-private-token', json.dumps(current_redirect))

        redirect_error = page.evaluate("""async () => {
          FIREBASE_AUTH.currentUser=null;
          FIREBASE_AUTH.getRedirectResult=async()=>{throw Object.assign(new Error('unsafe person@example.com'),{code:'auth/unauthorized-domain'});};
          FIREBASE_AUTH.onAuthStateChanged=callback=>{setTimeout(()=>callback(null),0);return ()=>{};};
          AUTH_REDIRECT_CHECKED=false;
          sessionStorage.setItem('vault-auth-redirect-pending','1');
          await initFirebaseAuth();
          return authDebugSnapshot();
        }""")
        self.assertEqual(redirect_error['authFlowState'], 'error')
        self.assertEqual(redirect_error['authError'], 'auth/unauthorized-domain')
        self.assertEqual(redirect_error['redirectResult'], 'error:auth/unauthorized-domain')
        self.assertFalse(redirect_error['redirectPending'])
        self.assertNotIn('person@example.com', json.dumps(redirect_error))

        no_result = page.evaluate("""async () => {
          FIREBASE_AUTH.getRedirectResult=async()=>null;
          AUTH_REDIRECT_CHECKED=false;
          sessionStorage.setItem('vault-auth-redirect-pending','1');
          await initFirebaseAuth();
          return authDebugSnapshot();
        }""")
        self.assertEqual(no_result['authFlowState'], 'error')
        self.assertEqual(no_result['authError'], 'auth/redirect-no-result')
        self.assertFalse(no_result['redirectPending'])

        existing_session = page.evaluate("""async () => {
          const user={uid:'existing-private-user',getIdToken:async()=> 'existing-private-token'};
          FIREBASE_AUTH.currentUser=user;
          FIREBASE_AUTH.getRedirectResult=async()=>null;
          FIREBASE_AUTH.onAuthStateChanged=callback=>{setTimeout(()=>callback(user),0);return ()=>{};};
          AUTH_REDIRECT_CHECKED=false;
          sessionStorage.setItem('vault-auth-redirect-pending','1');
          await initFirebaseAuth();
          return authDebugSnapshot();
        }""")
        self.assertEqual(existing_session['authFlowState'], 'authenticated')
        self.assertFalse(existing_session['redirectPending'])
        self.assertNotIn('existing-private-user', json.dumps(existing_session))
        self.assertNotIn('existing-private-token', json.dumps(existing_session))

        popup_result = page.evaluate("""async () => {
          let popup=0, redirect=0;
          const user={uid:'private-uid-that-must-never-appear-123456789',getIdToken:async()=> 'private-token'};
          FIREBASE_AUTH={
            currentUser:user,
            signInWithPopup:async()=>{
              popup++;
              window.__authCallbacks.forEach(callback => callback(user));
              return {user};
            },
            signInWithRedirect:async()=>{redirect++;}
          };
          GOOGLE_PROVIDER={};
          firebaseAuthConfigured=()=>true;
          loadAdminRole=async()=>{};
          migrateAnonymousDataToAccount=async()=>{};
          refreshSignedSession=async()=>{};
          await signInGoogle();
          await new Promise(resolve => setTimeout(resolve, 0));
          return {popup,redirect,state:AUTH_FLOW_STATE,diagnostic:JSON.stringify(authDebugSnapshot()),events:AUTH_DEBUG_EVENTS};
        }""")
        self.assertEqual((popup_result['popup'], popup_result['redirect'], popup_result['state']), (1, 0, 'authenticated'))
        self.assertTrue(any(event['phase'] == 'popup' and event['status'] == 'requested' for event in popup_result['events']))
        self.assertTrue(any(event['phase'] == 'popup' and event['status'] == 'opened' for event in popup_result['events']))
        self.assertTrue(any(event['phase'] == 'popup' and event['status'] == 'credential-returned' for event in popup_result['events']))
        self.assertTrue(any(event['phase'] == 'onAuthStateChanged' and event['detail'] == 'user' for event in popup_result['events']))
        self.assertTrue(any(event['phase'] == 'auth-flow' and event['status'] == 'authenticated' for event in popup_result['events']))
        self.assertNotIn('private-uid-that-must-never-appear', popup_result['diagnostic'])
        self.assertNotIn('private-token', popup_result['diagnostic'])

        redacted = page.evaluate("sanitizeAuthDebugText('person@example.com token=secret 1234567890123456789012345678')")
        self.assertNotIn('person@example.com', redacted)
        self.assertNotIn('secret', redacted)
        self.assertNotIn('1234567890123456789012345678', redacted)

        failure_states = page.evaluate("""async () => {
          const run = async code => {
            FIREBASE_AUTH={
              currentUser:null,
              signInWithPopup:async()=>{throw Object.assign(new Error(`unsafe person@example.com token=secret-value ${code}`),{code});},
              signInWithRedirect:async()=>{throw new Error('redirect must not run');}
            };
            await signInGoogle();
            return {state:AUTH_FLOW_STATE,error:AUTH_FLOW_ERROR,events:[...AUTH_DEBUG_EVENTS]};
          };
          const cancelled=await run('auth/popup-closed-by-user');
          const failed=await run('auth/internal-error');
          return {cancelled,failed};
        }""")
        self.assertEqual(failure_states['cancelled']['state'], 'error')
        self.assertEqual(failure_states['cancelled']['error'], 'auth/popup-closed-by-user')
        self.assertTrue(any(event['phase'] == 'popup' and event['status'] == 'cancelled' for event in failure_states['cancelled']['events']))
        self.assertEqual(failure_states['failed']['state'], 'error')
        self.assertEqual(failure_states['failed']['error'], 'auth/internal-error')
        self.assertTrue(any(event['phase'] == 'popup' and event['status'] == 'error' and event['detail'] == 'auth/internal-error' for event in failure_states['failed']['events']))

        copied = page.evaluate("""async () => {
          AUTH_FLOW_ERROR='unsafe person@example.com token=secret-value eyJhbGciOiJSUzI1NiJ9.abcdefghijklmnopqrstuvwxyz0123456789.abcdefghijklmnopqrstuvwxyz0123456789';
          copyTextToClipboard=async text => { window.__copiedAuthDiagnostic=text; return true; };
          await copyAuthDiagnostic();
          return window.__copiedAuthDiagnostic;
        }""")
        self.assertNotIn('person@example.com', copied)
        self.assertNotIn('secret-value', copied)
        self.assertNotIn('eyJhbGciOiJSUzI1NiJ9', copied)
        self.assertNotIn('private-uid-that-must-never-appear', copied)
        self.assertNotIn('private-token', copied)

        timeout = page.evaluate("""async () => {
          setAuthFlowState('connecting');
          try { await withAuthTimeout(new Promise(() => {}), 20, 'signInWithPopup'); }
          catch (error) { setAuthFailureState(error); }
          return authDebugSnapshot();
        }""")
        self.assertEqual(timeout['authFlowState'], 'timeout')
        self.assertEqual(timeout['authError'], 'auth/timeout')
        self.assertTrue(timeout['timeout'])
        self.assertEqual(timeout['pendingPhase'], 'signInWithPopup')

        legacy_override_page = self.context.new_page()
        legacy_override_page.goto(f'{self.url}/?authdebug=1&authmethod=redirect', wait_until='load')
        legacy_override_result = legacy_override_page.evaluate("""async () => {
          let popup=0, redirect=0;
          const user={uid:'popup-only-user',getIdToken:async()=> 'popup-only-token'};
          FIREBASE_AUTH={
            currentUser:user,
            signInWithPopup:async()=>{popup++;return {user};},
            signInWithRedirect:async()=>{redirect++;}
          };
          GOOGLE_PROVIDER={}; firebaseAuthConfigured=()=>true;
          loadAdminRole=async()=>{}; migrateAnonymousDataToAccount=async()=>{}; refreshSignedSession=async()=>{};
          await signInGoogle();
          return {popup,redirect,state:AUTH_FLOW_STATE,events:AUTH_DEBUG_EVENTS};
        }""")
        self.assertEqual((legacy_override_result['popup'], legacy_override_result['redirect'], legacy_override_result['state']), (1, 0, 'authenticated'))
        self.assertFalse(any(event['phase'] == 'signInWithRedirect' for event in legacy_override_result['events']))

    def test_stage_b_standalone_redirect_marker_errors_and_navigation_guard(self):
        page = self.context.new_page()
        page.goto(self.url, wait_until='load')
        outcome = page.evaluate("""async () => {
          const calls=[];
          const auth={
            currentUser:null,
            setPersistence:async mode=>{calls.push(`persistence:${mode}`);},
            getRedirectResult:async()=>null,
            onAuthStateChanged:callback=>{setTimeout(()=>callback(null),0);return ()=>{};},
            signInWithPopup:async()=>{calls.push('popup');throw new Error('popup must not run');},
            signInWithRedirect:async()=>{calls.push('redirect');}
          };
          const authFactory=()=>auth;
          authFactory.Auth={Persistence:{LOCAL:'local'}};
          authFactory.GoogleAuthProvider=function(){};
          window.firebase={apps:[],initializeApp:()=>({}),auth:authFactory};
          firebaseAuthConfigured=()=>true;
          FIREBASE_APP=null; FIREBASE_AUTH=null; GOOGLE_PROVIDER=null; AUTH_REDIRECT_CHECKED=false;
          await initFirebaseAuth();
          isStandaloneApp=()=>true;
          usesSameOriginAuthHelper=()=>true;
          const realRedirectGuard=armRedirectNavigationGuard;
          armRedirectNavigationGuard=()=>{calls.push('guard');};
          await signInGoogle();
          const started={calls:[...calls],state:AUTH_FLOW_STATE,pending:sessionStorage.getItem('vault-auth-redirect-pending'),result:AUTH_REDIRECT_RESULT_STATUS,
            popupTimeout:AUTH_DEBUG_EVENTS.some(event=>event.phase==='signInWithPopup' && event.status==='timeout')};
          auth.signInWithRedirect=async()=>{throw Object.assign(new Error('unsafe person@example.com'),{code:'auth/unauthorized-domain'});};
          await signInGoogle();
          const rejected={state:AUTH_FLOW_STATE,error:AUTH_FLOW_ERROR,pending:sessionStorage.getItem('vault-auth-redirect-pending'),result:AUTH_REDIRECT_RESULT_STATUS};
          sessionStorage.setItem('vault-auth-redirect-pending','1');
          setAuthFlowState('redirecting');
          realRedirectGuard(10);
          await new Promise(resolve=>setTimeout(resolve,40));
          const navigationTimeout={state:AUTH_FLOW_STATE,error:AUTH_FLOW_ERROR,pending:sessionStorage.getItem('vault-auth-redirect-pending')};
          return {started,rejected,navigationTimeout,diagnostic:JSON.stringify(authDebugSnapshot())};
        }""")
        self.assertEqual(outcome['started']['calls'], ['persistence:local', 'redirect', 'guard'])
        self.assertEqual(outcome['started']['state'], 'redirecting')
        self.assertEqual(outcome['started']['pending'], '1')
        self.assertEqual(outcome['started']['result'], 'pending')
        self.assertFalse(outcome['started']['popupTimeout'])
        self.assertEqual(outcome['rejected']['state'], 'error')
        self.assertEqual(outcome['rejected']['error'], 'auth/unauthorized-domain')
        self.assertIsNone(outcome['rejected']['pending'])
        self.assertEqual(outcome['rejected']['result'], 'error:auth/unauthorized-domain')
        self.assertEqual(outcome['navigationTimeout']['state'], 'error')
        self.assertEqual(outcome['navigationTimeout']['error'], 'auth/redirect-navigation-timeout')
        self.assertIsNone(outcome['navigationTimeout']['pending'])
        self.assertNotIn('person@example.com', outcome['diagnostic'])

    def test_stage_b_candidate_origin_and_diagnostic_without_remote_auth(self):
        context = self.browser.new_context(service_workers='block')
        def local_candidate(route):
            path = urlparse(route.request.url).path
            if path == '/':
                return route.fulfill(content_type='text/html', body=(ROOT / 'index.html').read_text(encoding='utf-8'))
            if path == '/firebase-config.js':
                return route.fulfill(content_type='application/javascript', body=(
                    "window.THE_VAULT_FIREBASE_CONFIG={databaseURL:'https://test.invalid',"
                    "apiKey:'test-key',authDomain:'thevaultescape.com',projectId:'scapesrooms',appId:'test-app'};"
                ))
            if path == '/service-worker.js':
                return route.fulfill(content_type='application/javascript', body=(ROOT / 'service-worker.js').read_text(encoding='utf-8'))
            route.abort()
        context.route('**/*', local_candidate)
        try:
            page = context.new_page()
            page.goto('https://thevaultescape.com/', wait_until='domcontentloaded')
            diagnostic = page.evaluate("""async () => {
              isStandaloneApp=()=>true;
              AUTH_DEBUG_ENABLED=true;
              await probeAuthDebugEnvironment();
              return authDebugSnapshot();
            }""")
            self.assertEqual(diagnostic['authDomain'], 'thevaultescape.com')
            self.assertEqual(diagnostic['projectId'], 'scapesrooms')
            self.assertEqual(diagnostic['redirectHelper'], 'https://thevaultescape.com/__/auth/handler')
            self.assertEqual(diagnostic['helperOrigin'], 'https://thevaultescape.com')
            self.assertEqual(diagnostic['appOrigin'], 'https://thevaultescape.com')
            self.assertTrue(diagnostic['sameOriginHelper'])
            self.assertEqual(diagnostic['selectedMethod'], 'redirect')
            self.assertEqual(diagnostic['serviceWorkerVersion'], 'the-vault-v69')
            self.assertEqual(diagnostic['persistence'], 'not-initialized')
            for field in ('href', 'displayModeStandalone', 'navigatorStandalone', 'authFlowState',
                          'redirectPending', 'redirectResult', 'authError'):
                self.assertIn(field, diagnostic)
        finally:
            context.close()

    def test_standalone_popup_recovery_retry_external_browser_and_hidden_debug_gesture(self):
        page = self.context.new_page()
        page.goto(self.url, wait_until='load')
        expect(page.locator('#pwa-version')).to_have_text('PWA v69')
        for _ in range(5):
            page.locator('#pwa-version').click()
        self.assertEqual(page.locator('#auth-debug-panel').count(), 0)

        page.evaluate("isStandaloneApp=()=>true")
        for _ in range(5):
            page.locator('#pwa-version').click()
        expect(page.locator('#auth-debug-panel')).to_be_visible()
        panel_widths = page.evaluate("""() => {
          const panel = document.getElementById('auth-debug-panel');
          return {scroll:panel.scrollWidth,client:panel.clientWidth};
        }""")
        self.assertLessEqual(panel_widths['scroll'], panel_widths['client'] + 1)
        gesture = page.evaluate("""() => ({
          enabled:AUTH_DEBUG_ENABLED,
          event:AUTH_DEBUG_EVENTS.find(item => item.phase === 'diagnostic' && item.detail === 'standalone-version-5-taps')
        })""")
        self.assertTrue(gesture['enabled'])
        self.assertIsNotNone(gesture['event'])

        recovery = page.evaluate("""async () => {
          let popup=0, redirect=0;
          const user={uid:'retry-user',getIdToken:async()=> 'retry-token'};
          window.firebase=window.firebase || {};
          window.firebase.auth=window.firebase.auth || (()=>{});
          FIREBASE_AUTH={
            currentUser:null,
            signInWithPopup:async()=>{
              popup++;
              if (popup === 1) throw Object.assign(new Error('blocked'),{code:'auth/popup-blocked'});
              FIREBASE_AUTH.currentUser=user;
              return {user};
            },
            signInWithRedirect:async()=>{redirect++;}
          };
          GOOGLE_PROVIDER={}; firebaseAuthConfigured=()=>true;
          loadAdminRole=async()=>{}; migrateAnonymousDataToAccount=async()=>{}; refreshSignedSession=async()=>{};
          await signInGoogle();
          const first={
            state:AUTH_FLOW_STATE,error:AUTH_FLOW_ERROR,
            message:document.getElementById('auth-name').textContent,
            retry:document.getElementById('auth-login').textContent,
            browserHref:document.getElementById('auth-browser').href,
            browserVisible:getComputedStyle(document.getElementById('auth-browser')).display !== 'none'
          };
          await signInGoogle();
          return {first,finalState:AUTH_FLOW_STATE,popup,redirect};
        }""")
        self.assertEqual(recovery['first']['state'], 'error')
        self.assertEqual(recovery['first']['error'], 'auth/popup-blocked')
        self.assertEqual(recovery['first']['message'], 'No hemos podido completar el acceso con Google.')
        self.assertEqual(recovery['first']['retry'], 'Reintentar')
        self.assertEqual(recovery['first']['browserHref'], 'https://thevaultescape.com/')
        self.assertTrue(recovery['first']['browserVisible'])
        self.assertEqual((recovery['finalState'], recovery['popup'], recovery['redirect']), ('authenticated', 2, 0))


if __name__ == '__main__':
    unittest.main()
