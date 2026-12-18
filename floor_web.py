"""Loopback-only UI for the same floor builder as tf.cmd."""
import json
import re
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock

import flow
import floor_grid
import floor_library
import floor_panel
import floor_ai

BUILD = Lock()
AI = Lock()
STATIC = {'/': ('index.html', 'text/html'), '/app.js': ('app.js', 'text/javascript'),
          '/panel.js': ('panel.js', 'text/javascript'),
          '/style.css': ('style.css', 'text/css')}
FILES = {'stl': 'tile.stl', 'step': 'tile.step', 'json': 'qa.json'}


class Handler(BaseHTTPRequestHandler):
    def reply(self, body, mime='application/json', status=200, filename=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'")
        if filename:
            self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        host = f'127.0.0.1:{self.server.server_port}'
        return self.headers.get('Host') == host and self.headers.get('Origin', 'http://' + host) == 'http://' + host

    def do_GET(self):
        if not self.allowed():
            return self.send_error(403)
        if self.path in STATIC:
            file, mime = STATIC[self.path]
            return self.reply((flow.ROOT/'web'/file).read_bytes(), mime+'; charset=utf-8')
        if self.path == '/patterns':
            try:
                previews = floor_library.previews(flow.ROOT)
            except ValueError as exc:
                previews = [dict(error=str(exc))]
            offsets=[floor_grid.GRID_SOCKET_MM]
            return self.reply(dict(parts=floor_grid.PATTERNS, previews=previews, offsets=offsets))
        if self.path == '/recipes':
            items = {}
            for path in sorted((flow.ROOT/'floors').glob('*/recipe.json')):
                try:
                    recipe = flow.load(path)
                    items[flow.ident(path.parent.name)] = dict(rows=recipe['rows'], decor=recipe.get('decor'))
                    items[path.parent.name]['top_ports']=recipe.get('top_ports',[])
                    items[path.parent.name]['offsets']=recipe['offsets_mm']
                except (KeyError, ValueError, OSError):
                    continue
            return self.reply(items)
        match = re.fullmatch(r'/files/([a-zA-Z0-9][a-zA-Z0-9_-]{0,62})/([a-f0-9]{12})/(stl|step|json)', self.path)
        if match:
            name, rev, ext = match.groups()
            path = flow.ROOT/'out'/'floors'/'grid'/name/rev/FILES[ext]
            if path.is_file():
                return self.reply(path.read_bytes(), 'application/octet-stream', filename=f'{name}.{ext}')
        self.send_error(404)

    def do_POST(self):
        if not self.allowed() or self.path not in ('/build','/panel','/panel/save','/panel/ai','/panel/prompt','/panel/concepts') or self.headers.get_content_type() != 'application/json':
            return self.send_error(403)
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= (65536 if self.path.startswith('/panel') else 1024):
                raise ValueError('Неверный размер запроса')
            data = json.loads(self.rfile.read(length))
            if not isinstance(data,dict):
                raise ValueError('Ожидается объект JSON')
            if self.path in ('/panel/ai','/panel/prompt','/panel/concepts'):
                if not AI.acquire(blocking=False):
                    raise ValueError('Уже выполняется запрос к ИИ')
                try:
                    if self.path == '/panel/concepts':
                        import floor_concepts
                        return self.reply(dict(concepts=floor_concepts.create(data['prompt'])))
                    if self.path == '/panel/prompt':
                        return self.reply(dict(prompt=floor_ai.suggest_prompt(data.get('prompt',''))))
                    return self.reply(dict(recipe=floor_ai.design(data['prompt'])))
                finally:
                    AI.release()
            if self.path.startswith('/panel'):
                with BUILD:
                    if 'concept' in data:
                        import floor_concepts
                        params = dict(concept=data['concept'])
                        triangles = floor_concepts.generate(params['concept'])
                    elif 'recipe' in data:
                        params = dict(recipe=data['recipe'])
                        triangles = floor_ai.generate(**params)
                    else:
                        params = {k:data[k] for k in ('seed','depth','style')}
                        triangles = floor_panel.generate(**params)
                    if self.path == '/panel/save':
                        return self.reply(floor_panel.save(flow.ROOT, params, triangles))
                return self.reply(triangles.astype('<f4').tobytes(), 'application/octet-stream')
            name, shape, base = data['name'], data['shape'], data.get('base')
            if not isinstance(name, str) or not isinstance(shape, str) or (base is not None and not isinstance(base, str)):
                raise ValueError('Неверные параметры')
            if not re.fullmatch(r'[X.]{1,3}(/[X.]{1,3}){0,2}', shape):
                raise ValueError('Допустима сетка до 3×3')
            with BUILD:
                if name == base:
                    saved = flow.load(flow.ROOT/'floors'/flow.ident(name)/'recipe.json')
                    rows = floor_grid.layout(None, shape)
                    if saved['rows'] != rows or floor_grid.decor_map(rows, data.get('decor')) != floor_grid.decor_map(rows, saved.get('decor')):
                        raise ValueError('Для изменения формы или декора укажите новое имя')
                    if data.get('top_ports',saved.get('top_ports',[])) != saved.get('top_ports',[]):
                        raise ValueError('Для изменения гнёзд укажите новое имя')
                    qa, dst = flow.build_floor(name)
                else:
                    qa, dst = flow.build_floor(name, shape=shape, base=base, decor=data.get('decor'),top_ports=data.get('top_ports'))
            self.reply(dict(qa=qa, url=f'/files/{name}/{dst.name}/'))
        except (ValueError, KeyError, TypeError, FileNotFoundError) as exc:
            self.reply(dict(error=str(exc)), status=400)
        except Exception:
            self.reply(dict(error='Ошибка сборки CAD. Проверьте форму и доступ к папке проекта.'), status=500)


if __name__ == '__main__':
    with ThreadingHTTPServer(('127.0.0.1', 8765), Handler) as server:
        url = 'http://127.0.0.1:8765/'
        print(url, flush=True)
        webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
