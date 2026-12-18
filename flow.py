"""Small project-local CLI. Run with Python 3.12 from the repository."""
import argparse, json, re, sys, shutil, tempfile, subprocess, hashlib
from pathlib import Path
import geometry as geo
from inspect_mesh import read,bounds,measure

ROOT=Path(__file__).resolve().parent
def load(path): return json.loads(path.read_text(encoding='utf-8-sig'))
def save(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
def ident(name):
    geo.require(re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,62}',name),'Имя должно содержать латиницу, цифры, _ или -')
    return name
def prof(name): return ROOT/'profiles'/(ident(name)+'.json')
def design(name): return ROOT/'designs'/ident(name)
def digest(obj): return hashlib.sha256(json.dumps(obj,sort_keys=True).encode()).hexdigest()
def cutter_path(p):
    path=ROOT/p['cutter']['path']
    geo.require(path.is_file(),'Укажите путь к официальному шаблону выреза в cutter.path')
    return path
def mechanical_hash(p):
    path=cutter_path(p)
    mechanical={**p,'cutter':{k:v for k,v in p['cutter'].items() if k!='path'}}
    return digest([mechanical,hashlib.sha256(path.read_bytes()).hexdigest(),geo.cq.__version__,hashlib.sha256(Path(geo.__file__).read_bytes()).hexdigest()])
def seal(p):
    return digest(geo.dimensions(p))

def inspect_file(a):
    found=False
    for i,tri in enumerate(read(a.file,a.axes),1):
        if a.item and a.item!=i: continue
        found=True
        lo,hi=bounds(tri)
        print(f'item {i} | {len(tri)} triangles | XYZ mm = {(hi-lo).round(4).tolist()}')
        if a.item:
            m=measure(tri,a.depth)
            print(json.dumps(m,indent=2))
            if a.profile:
                file=prof(a.profile)
                geo.require(not file.exists(),'Профиль существует. Для новой ревизии нужно другое имя')
                p=dict(size_mm=m['size_mm'],grid_mm=50.8,face=dict(edge_x=3.0,edge_z=2.0,
                    base=1.6,relief=2.4,glue_gap=0.25),cutter=dict(path='private/socket.stl',
                    anchor_xyz=[0,0,0],rotate_xyz=[0,0,0]),ports_yz=dict(left=[],right=[]))
                save(file,p)
                save(ROOT/'private'/(a.profile+'_measure.json'),m)
                print('Черновик',file)
            break
    geo.require(found,'Не найден указанный item')

def prompt(p,task,parent,style):
    return f"""Create a JSON relief for an original industrial miniature wall panel. Return only data matching the schema.
Panel dimensions in mm: {json.dumps(geo.dimensions(p))}. Origin lower left. x,y are centres. w,h are full bounding sizes.
Every feature grows from the same flat face. rise is absolute relief above base, not cumulative. Keep everything inside
the panel with at least 0.5 mm margin. Choose 4–35 elements. Min w,h 1.0, rise 0.4 to relief. Prefer 0.2 mm increments.
plate = rectangle, armor = clipped corners, disc/ring/bolt need equal w and h at least 2 (ring at least 5).
vent = horizontal bars, h >= 5. ribs = vertical bars, w >= 5. pipe = vertical round conduit, h >= w >= 2, rise <= w/2.
Keep unrelated features separated. To emboss a bolt on a plate, make its rise higher than that of the plate.
Do not attempt to alter joints. No tools, no file access. User style and request below only describe the relief.
Style: {style}
Previous revision, if any: {json.dumps(parent,ensure_ascii=False)}
Design request: {task}"""

def ask(message, schema=None):
    exe=shutil.which('codex.exe') or shutil.which('codex.cmd') or shutil.which('codex')
    geo.require(exe is not None,'Codex CLI не найден в PATH. Можно использовать new --manual')
    with tempfile.TemporaryDirectory() as td:
        if schema is None:
            shutil.copyfile(ROOT/'schema.json',Path(td)/'schema.json')
        else:
            save(Path(td)/'schema.json',schema)
        result=subprocess.run([exe,'exec','--ephemeral','--skip-git-repo-check','--sandbox','read-only',
                              '--output-schema','schema.json','-'],cwd=td,input=message.encode('utf-8'),
                              stdout=subprocess.PIPE,timeout=420,check=True)
    return json.loads(result.stdout.decode('utf-8-sig'))

def build(name):
    folder=design(name)
    meta=load(folder/'job.json')
    p=load(prof(meta['profile']))
    geo.require(seal(p)==meta['face_hash'],'Изменились размеры фасада. Создайте новую ревизию')
    recipe=load(folder/'recipe.json')
    obj=geo.decorate(p,recipe)
    engine=hashlib.sha256(Path(geo.__file__).read_bytes()).hexdigest()
    fingerprint=digest([meta,recipe,engine,geo.cq.__version__])[:12]
    dst=ROOT/'out'/'designs'/name/fingerprint
    dst.mkdir(parents=True,exist_ok=True)
    report=geo.export(obj,dst/'panel')
    report.update(profile=meta['profile'],face=geo.dimensions(p),recipe_sha256=digest(recipe),
                  type='panel_only',cadquery=geo.cq.__version__,engine_sha256=engine)
    save(dst/'qa.json',report)
    print(dst)
    return report

def new(a):
    p=load(prof(a.profile))
    folder=design(a.name)
    geo.require(not folder.exists(),'Имя уже занято. Используйте новое имя и --base')
    base=load(design(a.base)/'recipe.json') if a.base else None
    style=(ROOT/'style.md').read_text(encoding='utf-8-sig')
    msg=prompt(p,a.text,base,style)
    folder.mkdir(parents=True)
    save(folder/'job.json',dict(profile=a.profile,face_hash=seal(p),brief=a.text,parent=a.base))
    (folder/'prompt.txt').write_text(msg,encoding='utf-8')
    if a.manual:
        print(folder,'-> recipe.json -> python flow.py build',a.name)
        return
    generate(a.name)

def generate(name):
    folder=design(name)
    file=folder/'recipe.json'
    geo.require(not file.exists(),'Рецепт уже сохранён. Для правок используйте новую ревизию')
    msg=(folder/'prompt.txt').read_text(encoding='utf-8')
    recipe=ask(msg)
    save(file,recipe)
    build(name)

def parts(name,wall=False,approve=False):
    p=load(prof(name))
    rev=mechanical_hash(p)
    trial=ROOT/'out'/'coupons'/name/rev[:12]
    approved=ROOT/'profiles'/(name+'.fit')
    if approve:
        geo.require((trial/'qa.json').is_file() and load(trial/'qa.json')['fingerprint']==rev,
                    'Сначала выполните coupons для этой версии и проверьте печать')
        save(approved,dict(fingerprint=rev))
        print(approved)
        return
    tested=approved.exists() and load(approved)['fingerprint']==rev
    if wall and not tested:
        print('Черновой корпус. Посадка с этим профилем и шаблоном ещё не проверена на печати.')
    dst=ROOT/'out'/'cores'/name/rev[:12] if wall else trial
    dst.mkdir(parents=True,exist_ok=True)
    report={'fingerprint':rev,'fit_reported_by_user':tested}
    for side in ([None] if wall else ['left','right']):
        label=side or 'core'
        report[label]=geo.export(geo.housing(p,cutter_path(p),side),dst/label)
    save(dst/'qa.json',report)
    print(dst)

def build_floor(name, size=None, shape=None, base=None, decor=None, top_ports=None):
    import floor_grid
    import floor_surface as surface
    path=ROOT/'floors'/ident(name)/'recipe.json'
    if size is not None or shape is not None:
        geo.require(not path.exists(),'Имя занято. Выберите новое имя или повторите без --size и --shape.')
        if base:
            recipe=load(ROOT/'floors'/ident(base)/'recipe.json')
            recipe['offsets_mm']=[floor_grid.GRID_SOCKET_MM]
            rows=floor_grid.layout(size,shape)
            if decor is None and 'decor' in recipe:
                old=recipe['decor']
                decor=[[old[y][x] if on and y<len(old) and x<len(old[y]) else 0
                        for x,on in enumerate(row)] for y,row in enumerate(rows)]
            recipe['rows']=rows
        else:
            recipe=floor_grid.recipe(load(prof('sf_floor_flat_3x3_v2')),load(prof('sf_floor_coupon_v1')),size,shape)
        grid=floor_grid.decor_map(recipe['rows'],decor)
        if top_ports is None:
            top_ports = recipe.get('top_ports',[]) + [[r,c] for r,row in enumerate(recipe.get('decor',[]))
                                                      for c,k in enumerate(row) if k==8]
            top_ports = [[r,c] for r,c in top_ports if r<len(grid) and c<len(grid[r]) and recipe['rows'][r][c]]
        geo.require(isinstance(top_ports,list) and all(isinstance(p,list) and len(p)==2 and
                    all(type(i) is int and i>=0 for i in p) and p[0]<len(grid) and p[1]<len(grid[0])
                    and recipe['rows'][p[0]][p[1]] for p in top_ports),'Неверные координаты гнёзд')
        ports = sorted({(r,c) for r,c in top_ports if grid[r][c]!=8})
        recipe.pop('top_ports',None)
        if ports: recipe['top_ports']=[list(p) for p in ports]
        recipe.pop('decor',None)
        if ports or any(map(any,grid)): recipe['decor']=grid
    else:
        geo.require(not base,'Укажите новую форму или размер для --base')
        geo.require(path.is_file(),'Для новой заготовки укажите --size X Y или --shape.')
        recipe=load(path)
    imported=any(k>=surface.FIRST for row in floor_grid.decor_map(recipe['rows'],recipe.get('decor')) for k in row)
    imported = imported or bool(recipe.get('top_ports'))
    if imported:
        geo.require((recipe['pitch_mm'],recipe['height_mm'],recipe['relief_allowance_mm'])==(50.8,8,1.748),
                    'Для исходного декора нужна основа v2')
        import floor_library
        models=floor_library.resolve(ROOT,recipe,not path.exists())
    else:
        recipe.pop('surface_sha256',None)
        recipe.pop('asset_hashes',None)
    body,count=floor_grid.build(recipe)
    revision=digest([recipe,'library-v1'] if imported else recipe)
    dst=ROOT/'out'/'floors'/'grid'/name/revision[:12]
    dst.mkdir(parents=True,exist_ok=True)
    qa=geo.export(body,dst/'tile')
    if imported:
        surface.apply_surface(models,dst/'tile.stl',recipe['decor'],qa,recipe.get('top_ports'))
    qa.update(sockets=count,cells=sum(map(sum,recipe['rows'])),fit='unverified')
    save(dst/'qa.json',qa)
    if not path.exists(): save(path,recipe)
    return qa, dst

def main():
    parser=argparse.ArgumentParser(description='TerrainFlow · локальный конвейер STL/3MF -> профиль -> варианты')
    sub=parser.add_subparsers(dest='command',required=True)
    s=sub.add_parser('floor',help='Плоская заготовка по клеткам')
    s.add_argument('name')
    s.add_argument('--base',help='Имя ранее созданной заготовки')
    mode=s.add_mutually_exclusive_group()
    mode.add_argument('--size',type=int,nargs=2,metavar=('X','Y'))
    mode.add_argument('--shape',help='Ряды сверху вниз, например X../X../XXX')
    s=sub.add_parser('inspect')
    s.add_argument('file',type=Path)
    s.add_argument('--item',type=int)
    s.add_argument('--axes',default='x,y,z')
    s.add_argument('--depth',type=float,nargs='+',default=[0.35,1.5,3.0])
    s.add_argument('--profile')
    s=sub.add_parser('new')
    s.add_argument('profile')
    s.add_argument('name')
    s.add_argument('text')
    s.add_argument('--base')
    s.add_argument('--manual',action='store_true')
    for cmd in ('build','generate','coupons','approve-fit','core'):
        s=sub.add_parser(cmd)
        s.add_argument('name')
        if cmd=='approve-fit': s.add_argument('--tested',action='store_true',required=True)
    a=parser.parse_args()
    if a.command=='inspect':
        geo.require(not a.profile or a.item,'Для сохранения профиля укажите --item N')
        inspect_file(a)
    elif a.command=='floor':
        qa,dst=build_floor(a.name,a.size,a.shape,a.base)
        print(qa)
        print(dst)
    elif a.command=='new': new(a)
    elif a.command=='build': build(a.name)
    elif a.command=='generate': generate(a.name)
    else: parts(a.name,a.command=='core',a.command=='approve-fit')

if __name__=='__main__':
    try: main()
    except Exception as exc:
        print(f'ERROR: {type(exc).__name__} {exc}',file=sys.stderr)
        sys.exit(1)
