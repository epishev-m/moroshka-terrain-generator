"""Local floor assets. Only the catalogue, never the source meshes, is tracked."""
import hashlib
import json
from pathlib import Path
import re
import numpy as np
from manifold3d import Manifold
import floor_surface as fs
from geometry import require
from inspect_mesh import stl

P = fs.P


def checksum(path):
    return list(hashlib.sha256(path.read_bytes()).digest())


def extract(root):
    folder = root/'decor'
    (folder/'custom').mkdir(parents=True,exist_ok=True)
    (folder/'original').mkdir(exist_ok=True)
    obj = fs.reference(root)
    entries = []
    for i in range(9):
        name = 'ABC'[i%3]+str(1+i//3)
        dest = folder/'original'/(name+'.stl')
        base = Manifold.cube((P,P,8))
        cuts = [fs.center_sockets(obj)] if i==4 else []
        if i == 4 or i in fs.SIDE_CELLS:
            cuts.extend(fs.decorative_recesses(obj,i))
        for cut in cuts:
            base -= cut
        result = (base + fs.cell(obj,i)).simplify(.0001)
        shells = [s for s in result.decompose() if s.volume()>1e-9]
        require(len(shells)==1, name+' содержит отдельные тела')
        mesh = shells[0].to_mesh()
        tri = fs.stl_triangles(fs.solid(mesh.vert_properties[mesh.tri_verts,:3].astype(float)))
        tmp = dest.with_suffix('.tmp')
        fs.write_stl(tmp,tri)
        if dest.exists():
            same = checksum(tmp)==checksum(dest)
            tmp.unlink()
            require(same,'Сохранён изменённый файл '+str(dest))
        else:
            tmp.replace(dest)
        entries.append(dict(id=4+i,name=name,sha256=hashlib.sha256(dest.read_bytes()).hexdigest()))
    catalog = dict(source_sha256=fs.fingerprint(root),original=entries)
    (folder/'catalog.json').write_text(json.dumps(catalog,indent=2)+'\n',encoding='utf8')


def assets(root):
    folder = root/'decor'
    catalog = folder/'catalog.json'
    items = {}
    meta = json.loads(catalog.read_text(encoding='utf8')) if catalog.exists() else {}
    for entry in meta.get('original',[]):
        name = entry['name']
        require(re.fullmatch('[ABC][123]',name),'Неверное имя клетки')
        path = folder/'original'/(name+'.stl')
        if path.is_file():
            items[entry['id']] = (name,path)
    for path in sorted((folder/'custom').glob('*')):
        match = re.fullmatch(r'([1-9][0-9]{2,5})_(.+)\.stl',path.name,re.I)
        if match and path.is_file():
            k = int(match[1])
            require(k not in items, f'Повторяется номер декора {k}')
            items[k] = (match[2],path)
    return meta,items


def load_asset(k,path):
    tri = stl(path)
    require(np.isfinite(tri).all(),'Неверные координаты '+path.name)
    if k>=100:
        tri -= tri.min((0,1))
        w,d,h = tri.max((0,1))
        require(max(w,d)<=P+.00001 and 0<h<=9.74801,
                path.name+' выходит за габариты клетки 50,8 × 50,8 × 9,748 мм')
        tri += [max(0,(P-w)/2),max(0,(P-d)/2),min(8,max(0,9.748-h))]
    obj = fs.solid(tri)
    if k<100:
        require(np.allclose(obj.bounding_box(),[0,0,0,P,P,9.748],atol=.0001),
                'Проверьте размеры '+path.name)
    return obj


def resolve(root,recipe,new):
    meta,items = assets(root)
    keys = {k for row in recipe['decor'] for k in row if k>=4}
    if recipe.get('top_ports'):
        keys.add(8)
    legacy = recipe.pop('surface_sha256',None)
    if legacy and not new:
        require(meta.get('source_sha256')==legacy,'Другая исходная плитка')
    hashes,models = [],{}
    for k in sorted(keys):
        require(k in items,f'Нет STL для декора {k}. Проверьте папку decor')
        _,path = items[k]
        sha = checksum(path)
        if legacy and not new:
            require(any(e['id']==k and e['sha256']==bytes(sha).hex() for e in meta['original']),
                    'Изменён оригинал '+path.name)
        hashes.append([k,sha])
        models[k] = load_asset(k,path)
    require(new or legacy or hashes==recipe.get('asset_hashes'),'Декор изменён. Укажите новое имя')
    recipe['asset_hashes'] = hashes
    return models


def preview(k,name,obj):
    z = min(9.4, (8+obj.bounding_box()[5])/2) if k>=100 else 9.4
    if k>=100:
        z = max(z, obj.bounding_box()[5]-.05)
    loops = [np.column_stack((loop[:,0],P-loop[:,1])).round(3).tolist()
             for loop in obj.slice(z).simplify(.12).to_polygons()]
    return dict(id=k,name=name,loops=loops,height=round(obj.bounding_box()[5],4))


def previews(root):
    _,items = assets(root)
    result = []
    for k,(name,path) in items.items():
        try:
            obj = load_asset(k,path)
            result.append(preview(k,name,obj))
        except (ValueError,TypeError,IndexError) as exc:
            result.append(dict(id=k,name=name,error=str(exc)))
    return result


if __name__=='__main__':
    extract(Path(__file__).resolve().parent)

