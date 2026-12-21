import copy
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
import uuid
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import zipfile

from sessiondesk.importer import Library, UserError, confined, image_size, polygon
from sessiondesk.server import Application, make_server
from sessiondesk.store import Store
from tests.fixtures import make_library
from tools.release_gate import REQUIRED, evaluate


class WorkspaceCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="sessiondesk-synthetic-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.lib = make_library(self.root / "source")
        self.store = Store(self.root / "user data Ω")
        self.wid = self.store.create("Synthetic table", "Greek", "2014")["id"]
        self.graph, self.blobs = Library(self.lib).load("DEMO")
        self.aid = self.graph["id"]

    def imported(self):
        self.store.import_graph(self.wid, self.graph, self.blobs)
        return self.graph["maps"][0]


class CoreTests(WorkspaceCase):
    def test_import_generic_ids_geometry_and_chapter_reference_resolution(self):
        self.assertEqual(len(self.graph["maps"]), 4)
        self.assertEqual(len(self.graph["pictures"]), 1)
        first, second, no_regions, uncertain = self.graph["maps"]
        self.assertNotEqual(first["regions"][0]["id"], second["regions"][0]["id"])
        self.assertNotEqual(first["regions"][0]["entry"], second["regions"][0]["entry"])
        self.assertEqual(no_regions["regions"], [])
        self.assertFalse(uncertain["regions"][0]["points"])
        self.assertFalse(first["regions"][1]["verified"])
        self.assertEqual(first["regions"][1]["role"], "unknown")
        self.assertTrue(all(not m["player_safe"] for m in self.graph["maps"]))
        entry = self.graph["entries"][1]
        self.assertEqual(entry["locator"]["chapter"], 0)
        self.assertEqual(entry["locator"]["entry"], "platform-A")

    def test_import_is_idempotent_and_preserves_manual_work(self):
        self.imported()
        entry = self.graph["entries"][1]["id"]
        self.store.prepare(self.wid,self.aid,entry,{"notes":"Original manual note", "translation":"Ελληνικά", "status":"approved"})
        self.assertTrue(self.store.import_graph(self.wid,self.graph,self.blobs)["unchanged"])
        self.assertEqual(self.store.adventure(self.wid,self.aid)["preparation"][entry]["notes"],"Original manual note")
        changed = copy.deepcopy(self.graph)
        changed["fingerprint"] = "different"
        with self.assertRaises(UserError):
            self.store.import_graph(self.wid,changed,self.blobs)

    def test_source_removed_after_import_assets_remain_self_contained(self):
        media = self.imported()
        (self.lib / "img" / "original" / "map.png").unlink()
        path, mime = self.store.asset(self.wid,media["asset"])
        self.assertEqual(mime,"image/png")
        self.assertEqual(image_size(path.read_bytes())[0],(900,600))

    def test_workspaces_cannot_read_or_modify_each_other(self):
        self.imported()
        other = self.store.create("Separate table")["id"]
        self.assertEqual(self.store.overview(other)["adventures"],[])
        with self.assertRaises(UserError): self.store.adventure(other,self.aid)
        with self.assertRaises(UserError): self.store.asset(other,self.graph["maps"][0]["asset"])
        with self.assertRaises(UserError): self.store.prepare(other,self.aid,self.graph["entries"][1]["id"],{})

    def test_missing_boundaries_require_drawing_and_reveal_is_additive(self):
        media = self.imported()
        with self.assertRaises(UserError):
            uncertain=self.graph['maps'][3]
            self.store.session_action(self.wid,self.aid,{"action":"reveal_region","media":uncertain["id"],"region":uncertain["regions"][0]["id"]})
        r = media["regions"][0]
        self.store.session_action(self.wid,self.aid,{"action":"fog","media":media["id"],"mode":"reveal","points":[[30,40]],"radius":20})
        state = self.store.session_action(self.wid,self.aid,{"action":"reveal_region","media":media["id"],"region":r["id"]})
        self.assertEqual(len(state["fog"][media["id"]]),2)
        self.assertIn("points",state["fog"][media["id"]][0])

    def test_player_safe_serialization_and_revoking_media(self):
        media = self.imported()
        with self.assertRaises(UserError): self.store.session_action(self.wid,self.aid,{"action":"present","media":media["id"]})
        self.store.review_map(self.wid,self.aid,media["id"],{"player_safe":True})
        self.store.session_action(self.wid,self.aid,{"action":"present","media":media["id"]})
        player = self.store.session(self.wid,self.aid,True)
        self.assertEqual(len(player["tabs"]),1)
        self.assertNotIn("regions",player["tabs"][0])
        self.assertNotIn("DM_ONLY",json.dumps(player))
        self.store.review_map(self.wid,self.aid,media["id"],{"player_safe":False})
        self.assertEqual(self.store.session(self.wid,self.aid,True)["tabs"],[])

    def test_players_may_switch_and_close_tabs_but_cannot_change_fog(self):
        self.imported()
        for m in self.graph["maps"][:2]:
            self.store.review_map(self.wid,self.aid,m["id"],{"player_safe":True})
            self.store.session_action(self.wid,self.aid,{"action":"present","media":m["id"]})
        mid = self.graph["maps"][0]["id"]
        state = self.store.session_action(self.wid,self.aid,{"action":"activate","media":mid},True)
        self.assertEqual(state["active"],mid)
        with self.assertRaises(UserError): self.store.session_action(self.wid,self.aid,{"action":"show_map","media":mid},True)
        self.store.session_action(self.wid,self.aid,{"action":"close_all"},True)
        self.assertEqual(self.store.session(self.wid,self.aid)["tabs"],[])

    def test_tokens_permissions_fog_and_portable_restore(self):
        mid = self.imported()['id']

        def act(action, player=False, **fields):
            return self.store.session_action(self.wid, self.aid, dict(action=action, media=mid, **fields), player)

        def visible():
            return self.store.session(self.wid, self.aid, player=True)['tokens'].get(mid, [])

        hero = act('token_add', kind='party', name='Scout', x=100, y=100)['tokens'][mid][0]['id']
        foe = act('token_add', kind='foe', name='Rival', x=200, y=200)['tokens'][mid][1]['id']
        with self.assertRaises(UserError):
            act('token_move', True, token=hero, x=110, y=100)
        act('present', with_fog=True)
        self.assertEqual([t['id'] for t in visible()], [hero])
        act('token_move', True, token=hero, x=110, y=100)
        self.assertEqual(visible()[0]['x'], 110)
        for action, fields in [('token_move', dict(token=foe, x=210, y=200)),
                               ('token_remove', dict(token=hero)),
                               ('token_add', dict(kind='foe', name='Extra', x=5, y=5))]:
            with self.assertRaises(UserError):
                act(action, True, **fields)
        act('fog', mode='reveal', points=[[180,200],[220,200]], radius=5)
        act('close')
        act('present', with_fog=True)
        self.assertEqual([t['id'] for t in visible()], [hero, foe])
        act('fog', mode='hide', points=[[200,200]], radius=5)
        self.assertEqual(len(visible()), 1)
        act('reveal_region', region=self.graph['maps'][0]['regions'][0]['id'])
        self.assertEqual(len(visible()), 2)
        act('present', with_fog=True, start_covered=True)
        self.assertEqual(len(visible()), 1)
        act('token_add', True, kind='party', name='Extra', x=5, y=5)
        self.assertEqual([t['name'] for t in visible()], ['Scout', 'Extra'])
        other = Store(self.root / 'restored')
        restored = other.restore(self.store.backup(self.wid))['id']
        self.assertEqual(other.session(restored,self.aid)['tokens'], self.store.session(self.wid,self.aid)['tokens'])

    def test_localized_entry_recovers_its_original_source_heading(self):
        from unittest.mock import patch
        app = Application(self.store)
        path = self.lib / 'data/adventure/adventure-demo.json'
        data = json.loads(path.read_text(encoding='utf-8'))
        data['data'][0]['entries'][1]['name'] = 'Arrival platform'
        path.write_text(json.dumps(data), encoding='utf-8')
        graph = copy.deepcopy(self.graph)
        for entry in graph['entries']:
            entry['name'] = 'Localized heading'
        with patch.object(app, 'reference_file', return_value=(path, 'application/json')):
            app.apply_reference_book(self.wid, graph, 'el')
        by_key = {entry['key']: entry for entry in graph['entries'] if entry['chapter']==0}
        self.assertEqual(by_key['platform-A']['reference_heading'], 'Arrival platform')
        self.assertEqual(by_key['lens']['reference_occurrence'], 1)
        self.assertEqual(by_key['lens']['name'], 'Localized heading')
        with patch.object(app, 'reference_file', return_value=(path, 'application/json')):
            app.apply_reference_book(self.wid, graph, 'en')
        self.assertEqual(by_key['lens']['name'], 'Arrival platform')
        self.assertEqual(graph['book'][0]['entries'][1]['name'], 'Arrival platform')
        self.assertFalse(graph.get('book_language_fallback'))

    def test_book_language_preference_is_persistent_and_dm_only(self):
        app = Application(self.store)
        path = '/api/preferences/book-language'
        with self.assertRaises(PermissionError):
            app.api(path, {'language':'en'}, player=True, method='POST')
        with self.assertRaises(UserError):
            app.api(path, {'language':'other'}, player=False, method='POST')
        app.api(path, {'language':'en'}, player=False, method='POST')
        reopened = Application(self.store)
        self.assertEqual(reopened.api('/api/bootstrap', {}, player=False, method='POST')['book_language'], 'en')
        with self.assertRaises(UserError):
            reopened.api('/api/remote/status', {}, player=False, method='POST')

    def test_source_order_roundtrips_and_removes_missing_tabs(self):
        self.imported()
        book=copy.deepcopy(self.graph)
        book["id"]=str(uuid.uuid4())
        self.store.import_graph(self.wid,book,self.blobs)
        self.assertEqual(self.store.move_source(self.wid,book["id"],self.aid,False)["source_order"],[book["id"],self.aid])
        other=Store(self.root/"restored order")
        restored=other.restore(self.store.backup(self.wid))["id"]
        self.assertEqual(other.overview(restored)["meta"]["source_order"],[book["id"],self.aid])
        other.remove_adventure(restored,book["id"])
        self.assertEqual(other.overview(restored)["meta"]["source_order"],[self.aid])
        with self.assertRaises(UserError):
            other.move_source(restored,book["id"],self.aid,False)

    def test_campaign_library_roundtrip_preserves_source_state_and_prunes_removed_members(self):
        media = self.imported()
        entry = self.graph['entries'][1]['id']
        self.store.prepare(self.wid, self.aid, entry, {'notes': 'Original private note'})
        self.store.pin(self.wid, self.aid, 'entry', entry, True)
        state = self.store.session_action(self.wid, self.aid, {
            'action': 'fog', 'media': media['id'], 'mode': 'reveal', 'points': [[30, 40]], 'radius': 20})
        sources = []
        for _ in range(2):
            graph = {**self.graph, 'id': str(uuid.uuid4())}
            self.store.import_graph(self.wid, graph, self.blobs)
            sources.append(graph['id'])
        secondary, archived = sources
        config = {'title': 'Campaign Shelf', 'encounters': [self.aid, secondary], 'archive': [archived],
                  'journal_chapters': [0]}
        self.assertEqual(self.store.set_campaign_library(self.wid, config)['campaign_library'], config)
        self.assertEqual(self.store.session(self.wid, self.aid), state)
        self.assertEqual(self.store.overview(self.wid)['meta']['campaign_library'], config)
        self.assertEqual(len(self.store.overview(self.wid)['adventures']), 3)

        other = Store(self.root / 'restored campaign shelf')
        restored = other.restore(self.store.backup(self.wid))['id']
        self.assertEqual(other.overview(restored)['meta']['campaign_library'], config)
        self.assertEqual(other.adventure(restored, self.aid), self.store.adventure(self.wid, self.aid))
        self.assertEqual(other.session(restored, self.aid), state)
        other.remove_adventure(restored, self.aid)
        self.assertEqual(other.overview(restored)['meta']['campaign_library'],
                         {'title': 'Campaign Shelf', 'encounters': [secondary], 'archive': [archived]})
        other.remove_adventure(restored, secondary)
        self.assertNotIn('campaign_library', other.overview(restored)['meta'])
        self.assertEqual([item['id'] for item in other.overview(restored)['adventures']], [archived])

    def test_campaign_library_rejects_unknown_members_wrong_scope_and_malformed_chapter_indices(self):
        self.imported()
        config = {'title': 'Campaign Shelf', 'encounters': [self.aid], 'archive': []}
        for change in ({'title': ' '}, {'encounters': []}, {'encounters': ['prepared']},
                       {'archive': [self.aid]}, {'encounters': [str(uuid.uuid4())]},
                       {'journal_chapters': [True]}, {'journal_chapters': [-1]},
                       {'journal_chapters': [len(self.graph['book'])]}, {'journal_chapters': [0, 0]}):
            with self.subTest(change=change), self.assertRaises(UserError):
                self.store.set_campaign_library(self.wid, {**config, **change})
        self.assertNotIn('campaign_library', self.store.overview(self.wid)['meta'])
        oneshot = self.store.create('Original standalone session', session_mode='oneshot')['id']
        self.store.import_graph(oneshot, self.graph, self.blobs)
        with self.assertRaises(UserError):
            self.store.set_campaign_library(oneshot, config)

        self.store.set_campaign_library(self.wid, config)
        backup = io.BytesIO(self.store.backup(self.wid))
        altered = io.BytesIO()
        with zipfile.ZipFile(backup) as source, zipfile.ZipFile(altered, 'w') as target:
            for name in source.namelist():
                data = source.read(name)
                if name == 'workspace.json':
                    snapshot = json.loads(data)
                    snapshot['documents']['meta']['campaign_library']['archive'] = [str(uuid.uuid4())]
                    data = json.dumps(snapshot).encode()
                target.writestr(name, data)
        count = len(self.store.listing())
        with self.assertRaises(UserError):
            self.store.restore(altered.getvalue())
        self.assertEqual(len(self.store.listing()), count)
        self.assertEqual(self.store.overview(self.wid)['meta']['campaign_library'], config)

    def test_backup_restores_into_different_root_with_images_and_state(self):
        media = self.imported()
        self.store.prepare(self.wid,self.aid,self.graph["entries"][1]["id"],{"translation":"Καλημέρα", "notes":"private"})
        self.store.session_action(self.wid,self.aid,{"action":"note","media":media["id"],"text":"shared"})
        backup = self.store.backup(self.wid)
        other = Store(self.root / "another computer")
        new = other.restore(backup)["id"]
        self.assertNotEqual(new,self.wid)
        self.assertEqual(other.adventure(new,self.aid)["preparation"],self.store.adventure(self.wid,self.aid)["preparation"])
        self.assertEqual(other.session(new,self.aid)["notes"][media["id"]],"shared")
        self.assertTrue(other.asset(new,media["asset"])[0].is_file())

    def test_backup_rejects_path_injection_and_corruption_before_creating_workspace(self):
        self.imported()
        original = self.store.backup(self.wid)
        for corrupt in (False,True):
            out = io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(original)) as src, zipfile.ZipFile(out,"w") as dst:
                for name in src.namelist():
                    data = src.read(name)
                    dst.writestr(name,b"corrupt" if corrupt and name.startswith("assets/") else data)
                if not corrupt: dst.writestr("../escape.txt","no")
            with self.assertRaises(UserError): self.store.restore(out.getvalue())
            self.assertEqual(len(self.store.listing()),1)

    def test_future_schema_fails_without_resetting_or_migrating_data(self):
        path = self.store.folder(self.wid) / "workspace.sqlite3"
        conn = sqlite3.connect(path)
        conn.execute("PRAGMA user_version=999")
        conn.close()
        before = path.read_bytes()
        with self.assertRaises(UserError): self.store.overview(self.wid)
        self.assertEqual(path.read_bytes(),before)

    def test_paths_polygons_and_cancelled_import_are_bounded(self):
        for path in ("../outside.png","C:/outside.png","/etc/passwd"):
            with self.assertRaises(UserError): confined(self.lib,path)
        with self.assertRaises(UserError): polygon([[0,0],[1,1],[2,2]],900,600)
        with self.assertRaises(UserError): Library(self.lib).load("DEMO",lambda:True)
        self.assertEqual(self.store.overview(self.wid)["adventures"],[])

    def test_missing_and_external_assets_report_errors_without_downloading(self):
        path = self.lib / "data/adventure/adventure-demo.json"
        source = json.loads(path.read_text())
        source["data"][0]["entries"] += [
            {"type":"image","href":{"type":"external","url":"https://example.invalid/private"}},
            {"type":"image","href":{"type":"internal","path":"../outside.png"}}]
        path.write_text(json.dumps(source))
        graph,_ = Library(self.lib).load("DEMO")
        self.assertEqual(len(graph["warnings"]),2)

    def test_alpha_gate_requires_matching_version_tree_and_evidence(self):
        self.assertTrue(evaluate({},"0.1.0-dev.1","synthetic-digest","product-v0.1.0-dev.1"))
        record = {"alpha_ready":True,"version":"0.1.0-alpha.1","product_digest":"synthetic-digest",
                  "checks":{k:{"passed":True,"evidence":"Synthetic conformance record"} for k in REQUIRED}}
        self.assertEqual(evaluate(record,"0.1.0-alpha.1","synthetic-digest","product-v0.1.0-alpha.1"),[])
        self.assertTrue(evaluate(record,"0.1.0-alpha.1","changed-tree","product-v0.1.0-alpha.1"))

    def test_backup_rejects_invalid_ui_identity(self):
        self.imported()
        original = self.store.backup(self.wid)
        out = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(original)) as src, zipfile.ZipFile(out,"w") as dst:
            for name in src.namelist():
                data = src.read(name)
                if name == "workspace.json":
                    payload = json.loads(data)
                    payload["documents"]["adventure:"+self.aid]["maps"][0]["id"] = '"<invalid-id>'
                    data = json.dumps(payload).encode()
                dst.writestr(name,data)
        with self.assertRaises(UserError): self.store.restore(out.getvalue())
        self.assertEqual(len(self.store.listing()),1)


class HttpTests(WorkspaceCase):
    def setUp(self):
        super().setUp()
        self.imported()
        self.app = Application(self.store)
        self.server = make_server(self.app)
        self.thread = threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.origin = f"http://127.0.0.1:{self.server.server_port}"
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self,path,body=None,token=None,origin=None):
        data = {"workspace":self.wid,"adventure":self.aid,**(body or {})}
        req = Request(self.origin + path,data=json.dumps(data).encode(),headers={
            "Content-Type":"application/json","Authorization":"Bearer " + (token or self.app.dm_token),
            "Origin":origin or self.origin})
        return json.load(urlopen(req,timeout=10))

    def test_dm_authentication_and_same_origin_are_required(self):
        for token,origin in (("wrong",self.origin),(self.app.dm_token,"https://example.invalid")):
            with self.assertRaises(HTTPError) as e: self.call("/api/bootstrap",token=token,origin=origin)
            self.assertIn(e.exception.code,(401,403))
        self.assertEqual(self.call("/api/bootstrap")["ai"],{"enabled":False,"available":False})

    def test_player_cannot_get_dm_data_or_unpresented_assets(self):
        with self.assertRaises(HTTPError) as e: self.call("/api/adventure",token=self.app.player_token)
        self.assertEqual(e.exception.code,403)
        digest = self.graph["maps"][0]["asset"]
        with self.assertRaises(HTTPError):
            urlopen(self.origin+f"/asset/{self.wid}/{digest}?token={self.app.player_token}&adventure={self.aid}")
        self.assertNotIn("DM_ONLY",json.dumps(self.call("/api/player",token=self.app.player_token)))

    def test_campaign_library_route_is_dm_only_and_clears_explicitly(self):
        route = '/api/workspace/campaign-library'
        payload = {'campaign_library': {'title': '  Campaign Shelf ', 'encounters': [self.aid], 'archive': []}}
        with self.assertRaises(HTTPError) as denied:
            self.call(route, payload, token=self.app.player_token)
        self.assertEqual(denied.exception.code, 403)
        config = self.call(route, payload)['campaign_library']
        self.assertEqual(config['title'], 'Campaign Shelf')
        with self.assertRaises(HTTPError) as invalid:
            self.call(route)
        self.assertEqual(invalid.exception.code, 400)
        self.assertEqual(self.call('/api/workspace')['meta']['campaign_library'], config)
        self.assertIsNone(self.call(route, {'campaign_library': None})['campaign_library'])
        self.assertNotIn('campaign_library', self.call('/api/workspace')['meta'])

    def test_ai_routes_cannot_be_enabled_or_submitted(self):
        for path in ("/api/ai/enable","/api/ai/jobs","/api/ai"):
            with self.assertRaises(HTTPError) as e: self.call(path,{"enabled":True})
            self.assertEqual(e.exception.code,400)
        self.assertFalse(self.call("/api/heartbeat")["ai"]["enabled"])

    def test_temporary_ink_is_not_in_backup_or_restarted_app(self):
        media = self.graph["pictures"][0]
        self.store.review_map(self.wid,self.aid,media["id"],{"player_safe":True})
        self.store.session_action(self.wid,self.aid,{"action":"present","media":media["id"]})
        self.call("/api/ink",{"media":media["id"],"action":"draw","points":[[3,4]],"color":"#69b8ff"},self.app.player_token)
        self.assertEqual(len(self.app.ink),1)
        with zipfile.ZipFile(io.BytesIO(self.store.backup(self.wid))) as archive:
            self.assertNotIn('"strokes"',archive.read("workspace.json").decode())
        self.assertEqual(Application(Store(self.store.root)).ink,{})


if __name__ == "__main__":
    unittest.main()
