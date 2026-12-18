import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

import floor_web as web


class WebTest(unittest.TestCase):
    def test_build_and_protect_recipe(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(web.flow, 'ROOT', Path(tmp)):
            with web.ThreadingHTTPServer(('127.0.0.1', 0), web.Handler) as server:
                threading.Thread(target=server.serve_forever, daemon=True).start()
                try:
                    self.check_requests(server.server_port)
                finally:
                    server.shutdown()

    def check_requests(self, port):
        def request(path, data=None, origin=None):
            conn = HTTPConnection('127.0.0.1', port, timeout=10)
            headers = {'Content-Type': 'application/json'}
            if origin:
                headers['Origin'] = origin
            try:
                conn.request('POST' if data else 'GET', path, json.dumps(data) if data else None, headers)
                res = conn.getresponse()
                return res.status, res.read()
            finally:
                conn.close()

        web.flow.save(web.flow.prof('sf_floor_flat_3x3_v2'),
                      dict(size_mm=[152.4,152.4,7], edge_centers_mm=[10,40,60.8,90.8,111.6,141.6],
                           relief_allowance_mm=1))
        web.flow.save(web.flow.prof('sf_floor_coupon_v1'),
                      dict(bottom_mm=1, height_mm=3, depth_half_width_mm=[[0,2],[4,2]]))
        data = dict(name='demo', shape='XX')
        with patch.object(web.flow,'ask',return_value={'prompt':'Шлюз'}) as ask:
            status, body = request('/panel/prompt',dict(prompt=''))
            self.assertEqual(status,200)
            self.assertEqual(json.loads(body),{'prompt':'Шлюз'})
            ask.assert_called_once()
        panel = dict(seed=432, depth=10, style=0)
        self.assertEqual(request('/panel/save', dict(panel,depth=98))[0], 400)
        self.assertEqual(request('/panel', panel)[0], 200)
        self.assertFalse((web.flow.ROOT/'decor').exists())
        for number in (100,101):
            status, body = request('/panel/save', panel)
            self.assertEqual(status, 200, body)
            self.assertEqual(json.loads(body)['id'], number)
        self.assertEqual(len(json.loads(request('/patterns')[1])['previews']), 2)
        ai_recipe = dict(background=3,elements=[
            dict(kind='armor',x=25,y=25,w=35,h=25,angle=30,rise=0)])
        with patch.object(web.floor_ai,'design',return_value=ai_recipe) as design:
            status, body = request('/panel/ai',dict(prompt='Броня'))
            self.assertEqual(status,200)
            candidate = json.loads(body)
            self.assertEqual(request('/panel',candidate)[0],200)
            self.assertEqual(request('/panel/save',candidate)[0],200)
            design.assert_called_once_with('Броня')
            saved_ai = next((web.flow.ROOT/'decor/custom').glob('102_*.json'))
            self.assertEqual(web.flow.load(saved_ai)['recipe'],ai_recipe)
        layers = [dict(layers=[dict(depth=2,width=10,points=[x,25])]) for x in (8,16,24,32)]
        with patch.object(web.flow,'ask',return_value=dict(concepts=layers)) as ask:
            status, body = request('/panel/concepts',dict(prompt='Люки'))
            self.assertEqual(status,200)
            cards = json.loads(body)['concepts']
            self.assertEqual(len(cards),4)
            selected = dict(concept=cards[1]['recipe'])
            self.assertEqual(request('/panel',selected)[0],200)
            self.assertEqual(request('/panel/save',selected)[0],200)
            ask.assert_called_once()
            path = next((web.flow.ROOT/'decor/custom').glob('103_*.json'))
            self.assertEqual(web.flow.load(path)['concept'],layers[1])
        self.assertEqual(request('/build', data, 'https://example.org')[0], 403)
        self.assertEqual(request('/build', dict(data, name='../demo'))[0], 400)
        status, body = request('/build', data)
        self.assertEqual(status, 200)
        result = json.loads(body)
        self.assertEqual(result['qa']['sockets'], 6)
        self.assertEqual(json.loads(request('/recipes')[1])['demo']['offsets'],[25.4])
        # Imported assets require a v2 base even when no side slots remain.
        status,body=request('/build',dict(name='edge',shape='X',decor=[[8]]))
        self.assertEqual(status,400)
        self.assertIn('v2',json.loads(body)['error'])
        for ext in ('stl', 'step', 'json'):
            self.assertEqual(request(result['url'] + ext)[0], 200)
        self.assertEqual(request('/build', dict(data, base='demo', shape='X'))[0], 400)
        painted = dict(data, base='demo', name='painted', decor=[[1,2]])
        for bad in ([[4,0]], [[True,0]], [[1]], [[0,1],[1,1]]):
            self.assertEqual(request('/build', dict(painted, decor=bad))[0], 400)
        self.assertEqual(request('/build', dict(painted, name='demo'))[0], 400)
        self.assertEqual(request('/build', painted)[0], 200)
        saved = json.loads(request('/recipes')[1])
        self.assertIsNone(saved['demo']['decor'])
        self.assertEqual(saved['painted']['decor'], [[1,2]])
        self.assertEqual(request('/build', dict(painted, base='painted'))[0], 200)
