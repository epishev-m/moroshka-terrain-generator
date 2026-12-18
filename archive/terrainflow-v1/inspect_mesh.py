"""Measure envelopes and likely apertures. No export of the source mesh."""
import posixpath
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from urllib.parse import unquote
import numpy as np


def stl(path):
    # STL coordinates are interpreted in millimetres.
    data = path.read_bytes()
    dtype = np.dtype([('n','<3f4'),('p','<f4',(3,3)),('attr','<u2')])
    if len(data) >= 84 and 84+50*int.from_bytes(data[80:84],'little') == len(data):
        return np.frombuffer(data, dtype, offset=84)['p'].astype(float)
    points = [list(map(float, s.split()[1:4])) for s in data.splitlines()
              if s.strip().lower().startswith(b'vertex ')]
    if not points or len(points)%3: raise ValueError('Некорректный STL')
    return np.array(points,dtype=float).reshape(-1,3,3)


def matrix(node):
    mat = np.eye(4)
    if 'transform' in node.attrib:
        mat[:,:3] = np.array(node.get('transform').split(),float).reshape(4,3)
    return mat


def three_mf(path):
    # 3MF uses row vectors. Do not unpack the archive or touch embedded G-code.
    units = {'millimeter':1, 'centimeter':10, 'meter':1000, 'inch':25.4,
             'foot':304.8,'micron':0.001}
    with ZipFile(path) as z:
        names = {p.lower().lstrip('/'):p for p in z.namelist()}
        cache = {}
        def xml(p):
            if z.getinfo(names[p]).file_size > 512*1024**2: raise ValueError('3MF XML > 512 MB')
            data = z.read(names[p])
            if b'<!DOCTYPE' in data.upper(): raise ValueError('DTD не поддерживается')
            return ET.fromstring(data)
        main = '3d/3dmodel.model'
        if '_rels/.rels' in names:
            for n in xml('_rels/.rels'):
                if n.get('Type','').lower().endswith('/3dmodel'):
                    main = unquote(n.get('Target')).lstrip('/').lower()
        def part(p):
            if p not in cache:
                node = xml(p)
                objs = {n.get('id'):n for n in node.findall('./{*}resources/{*}object')}
                cache[p] = node,objs,units[node.get('unit','millimeter')]
            return cache[p]
        def resolve(p,node,parent,stack=()):
            ref = next((v for k,v in node.attrib.items() if k.split('}')[-1]=='path'),None)
            if ref:
                q = unquote(ref).lower()
                p = posixpath.normpath(posixpath.join(posixpath.dirname(p),q)).lstrip('/')
            key = p,node.get('objectid')
            if key in stack or len(stack)>40: raise ValueError('Циклическая сборка 3MF')
            root,objs,scale = part(p)
            if scale != part(main)[2]: raise ValueError('Разные единицы в частях сборки')
            obj = objs[key[1]]
            if obj.get('type','model') not in ('model','solidsupport','support','other','surface'):
                raise ValueError('Неизвестный тип 3MF')
            t = matrix(node) @ parent
            mesh = obj.find('./{*}mesh')
            if mesh is None:
                for c in obj.findall('./{*}components/{*}component'):
                    yield from resolve(p,c,t,stack+(key,))
                return
            v = np.array([[a.get(k) for k in ('x','y','z')] for a in mesh.find('./{*}vertices')],float)
            f = np.array([[a.get(k) for k in ('v1','v2','v3')] for a in mesh.find('./{*}triangles')],int)
            if np.any(f<0): raise ValueError('Некорректный индекс 3MF')
            yield ((v @ t[:3,:3]+t[3,:3])*scale)[f]
        items = part(main)[0].findall('./{*}build/{*}item')
        if not items: raise ValueError('В 3MF не найдена геометрия build')
        for item in items:
            chunks = list(resolve(main,item,np.eye(4)))
            if not chunks: raise ValueError('В 3MF нет треугольников')
            yield np.concatenate(chunks)


def read(path, axes='x,y,z'):
    path = Path(path)
    if path.suffix.lower() not in ('.stl','.3mf'): raise ValueError('Входной файл STL или 3MF')
    axis = [a.strip().lower() for a in axes.split(',')]
    if sorted(x.removeprefix('-') for x in axis) != ['x','y','z']: raise ValueError('Проверьте --axes')
    perm = ['xyz'.index(a[-1]) for a in axis]
    signs = np.array([-1 if a.startswith('-') else 1 for a in axis])
    for tri in ([stl(path)] if path.suffix.lower()=='.stl' else three_mf(path)):
        if not tri.size or not np.isfinite(tri).all(): raise ValueError('Пустая сетка или неверные координаты')
        yield tri[:,:,perm]*signs


def bounds(t):
    return t.min((0,1)),t.max((0,1))


def loops(t, x, center_y, bottom_z):
    # Intersect the open half-space boundary with each straddling triangle.
    sub = t[(t[:,:,0].min(1) < x) & (t[:,:,0].max(1) >= x)]
    if not len(sub): return []
    nxt = np.roll(sub,-1,axis=1)
    crosses = (sub[:,:,0]<x)!=(nxt[:,:,0]<x)
    u,v = sub[crosses],nxt[crosses]
    pts = u[:,1:] + (v[:,1:]-u[:,1:])*((x-u[:,0])/(v[:,0]-u[:,0]))[:,None]
    pts -= [center_y,bottom_z]
    graph = {}
    for a,b in np.round(pts,4).reshape(-1,2,2):
        a,b = tuple(a),tuple(b)
        if a==b: continue
        graph.setdefault(a,set()).add(b)
        graph.setdefault(b,set()).add(a)
    out = []
    while graph:
        pending = [next(iter(graph))]
        group = set()
        closed = True
        while pending:
            p = pending.pop()
            if p in group: continue
            group.add(p)
            near = graph.pop(p)
            closed &= len(near)==2
            pending.extend(near-group)
        arr = np.array(list(group))
        lo,hi = arr.min(0),arr.max(0)
        if min(hi-lo)<0.25: continue
        out.append(dict(yz_center=np.round((hi+lo)/2,3).tolist(),
                        yz_size=np.round(hi-lo,3).tolist(),closed=closed))
    return sorted(out,key=lambda item:(-np.prod(item['yz_size']),item['yz_center']))


def measure(t, depths):
    lo,hi = bounds(t)
    result = {'size_mm':(hi-lo).round(4).tolist()}
    for side,sign,k in [('left',1,lo[0]),('right',-1,hi[0])]:
        result[side] = {}
        for d in depths:
            if not 0<d<(hi[0]-lo[0])/2: raise ValueError('Глубина сечения вне половины детали')
            result[side][str(d)] = loops(t,k+sign*d,(hi[1]+lo[1])/2,lo[2])
    return result
