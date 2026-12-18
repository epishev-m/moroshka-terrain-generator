"""TerrainFlow 0.1 extension. Drop next to inspect_mesh.py. No network calls.
Usage: python floor_inspect.py "tile file stem or path" --item 1 --open
Coordinates along opposing edges increase in the same world direction.
"""
from pathlib import Path
import argparse, hashlib, html, json, math, sys, webbrowser
import numpy as np
from inspect_mesh import read, bounds

ROOT = Path(__file__).resolve().parent

def locate(name):
    p = Path(name)
    if p.is_file():
        return p
    allowed = ('.stl', '.3mf')
    matches = [q for q in (ROOT / 'references').rglob('*') if q.is_file()
               and q.suffix.lower() in allowed
               and p.name.casefold() in (q.stem.casefold(), q.name.casefold())]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise ValueError('Файл не найден в references. Укажите полный путь к STL или 3MF в кавычках.')
    raise ValueError('Найдено несколько файлов. Укажите один полный путь.\n' +
                     '\n'.join(map(str, matches)))

def plane(t, axis, at):
    x = t[:, :, axis]
    sub = t[(x.min(1) < at) & (x.max(1) >= at)]
    nxt = np.roll(sub, -1, axis=1)
    crossed = (sub[:, :, axis] < at) != (nxt[:, :, axis] < at)
    a, b = sub[crossed], nxt[crossed]
    frac = ((at - a[:, axis]) / (b[:, axis] - a[:, axis]))[:, None]
    pts = (a + frac*(b-a))[:, [1-axis, 2]]
    return pts.reshape(-1, 2, 2)

def scan(lines, height):
    # On a horizontal scan line, each pair of crossings encloses solid.
    # Gaps between consecutive solids are grouped across adjacent rows.
    n = min(1400, max(32, math.ceil(height / 0.05)))
    step = height/n
    parent, rects, prev, drawing = [], [], [], []
    def root(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k
    odd = 0
    z0, z1 = lines[:, 0, 1], lines[:, 1, 1]
    for j in range(n):
        z = (j+0.5)*step
        live = lines[(z0 < z) != (z1 < z)]
        u, v = live[:,0], live[:,1]
        xs = np.sort(u[:,0] + (z-u[:,1]) * (v[:,0]-u[:,0])/(v[:,1]-u[:,1]))
        if len(xs) % 2:
            odd += 1
            prev = []
            continue
        spans = [(a,b) for a,b in xs.reshape(-1,2) if b-a>0.0001]
        for a,b in spans:
            drawing.append(f'M{a:.4f} {height-z:.4f}H{b:.4f}')
        active = []
        for (_,a),(b,_) in zip(spans, spans[1:]):
            if b-a < 0.05:
                continue
            k = len(parent)
            parent.append(k)
            rects.append((a,b,j*step,(j+1)*step))
            for l,r,old in prev:
                if max(l,a) < min(r,b):
                    parent[root(old)] = k
            active.append((a,b,k))
        prev = active
    groups = {}
    for i,(l,r,low,high) in enumerate(rects):
        group = groups.setdefault(root(i),[l,r,low,high])
        group[:] = min(group[0],l),max(group[1],r),min(group[2],low),max(group[3],high)
    gaps = []
    for l,r,low,high in sorted(groups.values()):
        if min(r-l,high-low)<0.25:
            continue
        gaps.append(dict(u=round(float((l+r)/2),3), z=round(float((low+high)/2),3),
                         width=round(float(r-l),3), height=round(float(high-low),3),
                         touches_base=bool(low==0)))
    return gaps, ''.join(drawing), step, odd

def fmt(x):
    return f'{x:.3f}'.rstrip('0').rstrip('.').replace('.',',')

def edge_svg(span, height, ink, step, gaps, grid):
    parts = [f'<svg viewBox="-2 -1 {span+4} {height+4.3}" xmlns="http://www.w3.org/2000/svg">',
        f'<rect width="{span}" height="{height}" fill="#f1f5f7"/>',
        f'<path d="{ink}" stroke="#21475a" stroke-width="{step*1.04}" fill="none"/>']
    for i in range(math.ceil(span/grid)):
        pos=i*grid
        parts.append(f'<path d="M{pos} 0v{height}" stroke="#61bdb1" stroke-width=".17" stroke-dasharray=".65 .45"/>')
        parts.append(f'<text x="{pos}" y="{height+2.25}" font-size="1.85" fill="#466574">{fmt(pos)}</text>')
    parts.append(f'<text x="{span}" y="{height+2.25}" text-anchor="end" font-size="1.85" fill="#466574">{fmt(span)}</text>')
    for g in gaps:
        u,z,w,h = (g[k] for k in ('u','z','width','height'))
        parts.append(f'<rect x="{u-w/2}" y="{height-z-h/2}" width="{w}" height="{h}" stroke="#dd6b22" stroke-width=".18" fill="#ffb057" fill-opacity=".23"/>')
    return ''.join(parts)+'</svg>'

STYLE = """*{box-sizing:border-box}body{margin:0 auto;padding:24px;max-width:1120px;background:#f2f5f6;color:#183748;font:16px/1.45 system-ui,sans-serif}
h1{font-size:27px;margin:6px 0}h2{font-size:18px;margin:0}p{margin:8px 0 16px}
small,.small{color:#486570}header{font-weight:bold;letter-spacing:1px;color:#116c64}
section{margin:12px 0;padding:16px 21px;background:white;border-radius:12px;break-inside:avoid}
input{position:absolute;opacity:0}label{cursor:pointer;display:inline-block;padding:8px 14px;background:white;margin:3px;border-radius:7px}
input:checked+label{background:#13675f;color:white}input:focus-visible+label{outline:2px solid #ed8231}
article{display:none}svg{display:block;width:100%;margin:12px 0 4px}summary{cursor:pointer;color:#166962}
table{width:100%;text-align:left;font-variant-numeric:tabular-nums}th,td{border-bottom:1px solid #e8edef;padding:4px}strong{color:#a04012}
@media print{article{display:block}input,label{display:none}}"""

def analyze(tri, depths, grid, title, item, axes):
    lo, hi = bounds(tri)
    size = hi-lo
    if np.min(size)<=0 or size[2]>=min(size[:2]):
        raise ValueError('Ожидался плоский тайл в XY. Уточните --item или ориентацию --axes.')
    if not all(0<d<min(size[:2])/2 for d in depths) or not (0 < grid and max(size[:2])/grid < 100):
        raise ValueError('Проверьте глубины и шаг сетки.')
    t = tri-lo
    report = dict(type='floor_measurements',status='unverified',item=item,axes=axes,
        size_mm=size.round(4).tolist(),pitch_mm=grid,cells_xy=(size[:2]/grid).round(5).tolist(),
        coordinates='X edges: u=Y-Ymin. Y edges: u=X-Xmin. z=Z-Zmin. All in mm.',
        notes='Cross-sectional gap bounds only. Not socket centres or cutter anchors.',sections=[])
    markup, buttons, rules = [], [], []
    for i,d in enumerate(depths):
        buttons.append(f'<input type="radio" name="depth" id="d{i}" {"checked" if not i else ""}><label for="d{i}">{fmt(d)} мм</label>')
        rules.append(f'#d{i}:checked~#a{i}{{display:block}}')
        rows=[]
        for axis in (0,1):
            for high in (False,True):
                name = 'XY'[axis]+('+' if high else '−')
                lines=plane(t,axis,size[axis]-d if high else d)
                gaps, ink, step, odd=scan(lines,size[2])
                report['sections'].append(dict(edge=name,depth_mm=d,step_z_mm=round(float(step),6),
                    odd_rows=odd,has_material=bool(ink),gaps=gaps))
                note=''
                if not ink: note='<strong>На этой глубине материал не найден.</strong>'
                elif odd: note='<strong>Обнаружены незамкнутые сечения. Проверьте сетку.</strong>'
                output=edge_svg(size[1-axis],size[2],ink,step,gaps,grid)
                if gaps:
                    items=''.join('<tr>'+''.join(f'<td>{fmt(g[k])}</td>' for k in ('u','z','width','height'))+
                       ('<td>да</td>' if g['touches_base'] else '<td>нет</td>')+'</tr>' for g in gaps)
                    note+=f'<details><summary>Промежутки в сечении · {len(gaps)}</summary><table><tr><th>U</th><th>Z</th><th>Ширина</th><th>Высота</th><th>До низа</th></tr>{items}</table></details>'
                else: note+='<small>Внутренних промежутков ≥ 0,25 мм не видно.</small>'
                rows.append(f'<section><h2>{name} &nbsp; <small>U вдоль +{"YX"[axis]}</small></h2>{output}{note}</section>')
        markup.append(f'<article id="a{i}"><p class="small">Глубина от внешнего габарита {fmt(d)} мм</p>{"".join(rows)}</article>')
    sizes=' × '.join(fmt(v) for v in size)
    cells=' × '.join(fmt(v) for v in size[:2]/grid)
    page=f"""<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>TerrainFlow · {html.escape(title)}</title><style>{STYLE}{''.join(rules)}</style>
<header>TERRAINFLOW / ПРОВЕРКА КРОМОК</header><h1>{html.escape(title)}</h1>
<p>{sizes} мм &nbsp; · &nbsp; {cells} яч. при шаге {fmt(grid)} мм &nbsp; · &nbsp; Объект {item}</p>
<p>Выбери глубину сечения и сравни противоположные кромки. Синим показан материал, оранжевым выделены промежутки. Пунктир отмечает шаг сетки.</p>
{''.join(buttons)}{''.join(markup)}
<p class="small">U отсчитывается от минимума указанной оси, Z от низа детали. На противоположных гранях оси направлены одинаково.
В таблице показаны центры и размеры охватывающих прямоугольников, в мм. Шаг по высоте около {fmt(step)} мм.
В выборку могут попадать декоративные вырезы и внутренние полости. Угловые проёмы могут не выделяться.
Для привязки шаблона клипсы сверь место и ориентацию гнёзд с деталью. Сечения сами по себе не подтверждают совместимость.</p></html>"""
    return report,page

def main():
    parser=argparse.ArgumentParser(description='Сечения кромок тайла TerrainFlow')
    parser.add_argument('source',help='Имя в references или полный путь к STL/3MF')
    parser.add_argument('--item',type=int)
    parser.add_argument('--axes',default='x,y,z')
    parser.add_argument('--depth',nargs='+',type=float,default=[0.35,1.5,3.0])
    parser.add_argument('--grid',type=float,default=50.8)
    parser.add_argument('--open',action='store_true')
    a=parser.parse_args()
    file=locate(a.source)
    parts=read(file,a.axes)
    item=a.item if a.item is not None else 1
    tri=next((x for j,x in enumerate(parts,1) if j==item),None)
    if tri is None: raise ValueError('Не найден --item с указанным номером.')
    if a.item is None and next(parts,None) is not None:
        raise ValueError('В 3MF несколько объектов. Укажите --item N по списку tf.cmd inspect.')
    report,page=analyze(tri,a.depth,a.grid,file.stem,item,a.axes)
    key=hashlib.sha256(page.encode()).hexdigest()[:10]
    dst=ROOT/'private'/'floors'/(file.stem+'_'+str(item)+'_'+key)
    dst.mkdir(parents=True,exist_ok=True)
    (dst/'measure.json').write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
    path=dst/'edges.html'
    path.write_text(page,encoding='utf-8')
    print('XYZ, mm:',report['size_mm'])
    print('XY, cells:',report['cells_xy'])
    print(path)
    if a.open: webbrowser.open(path.as_uri())

if __name__=='__main__':
    try: main()
    except Exception as e:
        print('ERROR:',e,file=sys.stderr)
        sys.exit(1)
