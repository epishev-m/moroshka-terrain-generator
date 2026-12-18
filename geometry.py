"""Parametric production geometry. Only numeric data crosses the AI boundary."""
from pathlib import Path
import math
import cadquery as cq
import numpy as np
from inspect_mesh import stl

def require(test,reason):
    if not test: raise ValueError(reason)


def box(x,y,w,h,z,d,c=0):
    a,b=w/2,h/2
    pts=[(-a,-b),(a,-b),(a,b),(-a,b)] if not c else [
        (-a+c,-b),(a-c,-b),(a,-b+c),(a,b-c),(a-c,b),(-a+c,b),(-a,b-c),(-a,-b+c)]
    return cq.Workplane("XY",origin=(x,y,z)).polyline(pts).close().extrude(d).val()


def dimensions(profile):
    l,d,h=profile['size_mm']
    f=profile['face']
    width, height = round(l-2*f['edge_x'],5), round(h-2*f['edge_z'],5)
    b,r = f['base'], f['relief']
    require(0<min(f['edge_x'],f['edge_z']) and min(width,height)>8 and b>=1.2 and r>=0.6
            and d>2*(b+r)+2, 'Проверьте размеры и отступы профиля')
    return dict(width=width,height=height,base=b,relief=r)


def decorate(spec, recipe):
    w,h,b,r = dimensions(spec).values()
    require(isinstance(recipe,dict) and set(recipe)=={'elements'},'Ожидается поле elements')
    elements = recipe['elements']
    require(isinstance(elements,list) and 1<=len(elements)<=80,'Допустимо от 1 до 80 элементов')
    shapes = []
    for i,element in enumerate(elements,1):
        err = f'Элемент {i}'
        require(set(element)==set('kind x y w h rise'.split()),err+' — поля')
        k=element['kind']
        x,y,a,c,z = [element[name] for name in ('x','y','w','h','rise')]
        require(all(type(v) in (int,float) and math.isfinite(v) for v in (x,y,a,c,z)),err+' — числа')
        require(min(a,c)>=1 and 0.4<=z<=r,err+' — толщина/высота')
        require(x-a/2>=0.39 and x+a/2<=w-0.39 and y-c/2>=0.39 and y+c/2<=h-0.39,
                err+' — нарушен отступ 0,4 мм от края панели')
        floor,delta=b-0.1,z+0.1
        if k in ('plate','armor'):
            shapes.append(box(x,y,a,c,floor,delta,0 if k=='plate' else min(a,c)*0.18))
        elif k in ('disc','bolt','ring'):
            require(abs(a-c)<0.001 and a>=2,err+' — требуется квадрат от 2 мм')
            if k=='bolt':
                shapes.append(cq.Workplane('XY', origin=(x,y,floor)).polygon(6,a).extrude(delta).val())
            else:
                solid = cq.Solid.makeCylinder(a/2,delta,(x,y,floor))
                if k=='ring':
                    require(a>=5,err+' — кольцо от 5 мм')
                    solid = solid.cut(cq.Solid.makeCylinder(a/2-1.25,delta+1,(x,y,floor-0.5)))
                shapes.append(solid)
        elif k in ('ribs','vent'):
            horizontal=k=='vent'
            span=c if horizontal else a
            require(span>=5,err+' — размер решётки вдоль повтора от 5 мм')
            n=max(2,int(span/2.6))
            step=span/n
            for j in range(n):
                off=(j-(n-1)/2)*step
                shapes.append(box(x if horizontal else x+off,y+off if horizontal else y,
                                  a if horizontal else step*0.56,step*0.56 if horizontal else c,
                                  floor,delta,0.22))
        elif k=='pipe':
            require(a>=2 and c>=a and z<=a/2,err+' — труба вертикальная, w ≥ 2, h ≥ w, rise ≤ w/2')
            radius=(a*a/4+z*z)/(2*z)
            tube=cq.Solid.makeCylinder(radius,c,(x,y-c/2,b+z-radius),(0,1,0))
            shapes.append(tube.intersect(box(x,y,a,c,floor,delta+1)))
        else: raise ValueError(err+' — тип '+str(k))
    require(len(shapes)<=240,'Слишком много повторов')
    plate=box(w/2,h/2,w,h,0,b,0.65)
    result=plate.fuse(*shapes).clean()
    valid(result)
    require(result.BoundingBox().zmax<=b+r+1e-4,'Превышен допустимый рельеф')
    return result


def valid(shape):
    require(shape.isValid() and len(shape.Solids())==1 and shape.Volume()>0,
            'Ожидается одно корректное замкнутое тело')


def import_cutter(path):
    if path.suffix.lower() in ('.step','.stp'):
        shape=cq.importers.importStep(str(path)).val()
    elif path.suffix.lower()=='.stl':
        from OCP.StlAPI import StlAPI_Reader
        from OCP.TopoDS import TopoDS_Shape
        raw=TopoDS_Shape()
        require(StlAPI_Reader().Read(raw,str(path)),'Не удалось открыть STL шаблона')
        faces=cq.Shape.cast(raw).Faces()
        shell=cq.Shell.makeShell(faces)
        require(shell.ShapeType()=='Shell' and shell.Closed(),'Шаблон должен иметь одну замкнутую оболочку')
        shape=cq.Solid.makeSolid(shell).clean()
    else: raise ValueError('Шаблон выреза должен быть в STEP или STL')
    valid(shape)
    return shape


def housing(profile,path,side=None):
    """X along the wall, Y through it, Z up. Both ends use common world Y,Z."""
    l,d,h=profile['size_mm']
    f=profile['face']
    dims=dimensions(profile)
    skin=f['base']+f['relief']
    spine=d-2*skin
    lip=f['edge_x']-f['glue_gap']
    require(0<f['glue_gap']<f['edge_x']-0.8,'Проверьте ширину бортиков')
    cut=profile['cutter']
    src=import_cutter(path)
    src=src.translate(tuple(-q for q in cut['anchor_xyz']))
    for axis,angle in zip(((1,0,0),(0,1,0),(0,0,1)),cut['rotate_xyz']):
        if angle: src=src.rotate((0,0,0),axis,angle)
    b=src.BoundingBox()
    require(b.xmin< -0.001 and b.xmax>0.5,'Вырез должен пересекать X=0 и идти внутрь по +X')
    length = max(b.xmax+2,lip+2) if side else l
    require(2*b.xmax+1<l and length<=l,'Вырез глубже половины стены')
    body=box(length/2,0,length,spine,0,h)
    for end in (('left','right') if not side else (side,)):
        right=end=='right'
        x=length if right else 0
        body=body.fuse(box(x+(-1 if right else 1)*lip/2,0,lip,d,0,h)).clean()
        ports=profile['ports_yz'][end]
        require(ports,'Не указаны гнёзда для '+end)
        die=src.rotate((0,0,0),(0,0,1),180) if right else src
        cuts=[]
        for y,z in ports:
            tool=die.translate((x,y,z))
            bounds=tool.BoundingBox()
            require(bounds.ymin>=-spine/2+0.8 and bounds.ymax<=spine/2-0.8,
                    'Гнездо близко к лицевой стороне. Уменьшите толщину фасада или выберите другой профиль')
            require(bounds.zmin<h and bounds.zmax>0,'Вырез вне высоты стены')
            require(all(tool.distance(c)>0.1 for c in cuts),'Гнёзда накладываются друг на друга')
            require(body.intersect(tool).Volume()>0.1,'Нет пересечения с болванкой')
            cuts.append(tool)
        body=body.cut(*cuts).clean()
    valid(body)
    return body


def export(shape, dest):
    valid(shape)
    b=shape.BoundingBox()
    require(abs(b.zmin)<1e-4 and max(b.xlen,b.ylen,b.zlen)<=180.0001,'Выход за объём A1 mini')
    shape.exportStep(str(dest.with_suffix('.step')))
    path=dest.with_suffix('.stl')
    shape.exportStl(str(path),tolerance=0.02,angularTolerance=0.15,relative=False)
    tri=stl(path)
    _,ids=np.unique(tri.reshape(-1,3),axis=0,return_inverse=True)
    faces=ids.reshape(-1,3)
    edges=np.stack((faces,np.roll(faces,1,1)),2).reshape(-1,2)
    directed,count=np.unique(edges,axis=0,return_counts=True)
    reverse=np.unique(edges[:,::-1],axis=0)
    require(np.all(count==1) and np.array_equal(directed,reverse) and np.all(edges[:,0]!=edges[:,1]),
            'Проверка ориентированных рёбер STL не пройдена')
    vol=np.sum(tri[:,0]*np.cross(tri[:,1],tri[:,2]))/6
    require(vol>0 and abs(vol/shape.Volume()-1)<0.005,'Расхождение объёма STL и CAD')
    from cadquery import exporters
    for name,direction in [('front',(0,0,1)),('iso',(0.55,-0.75,1.3))]:
        svg=exporters.getSVG(shape,opts={'projectionDir':direction,'showAxes':False,
                                        'showHidden':False,'width':650,'height':650,'strokeWidth':0.14})
        (dest.parent/(dest.name+'_'+name+'.svg')).write_text(svg,encoding='utf-8')
    return dict(size_mm=[round(a,4) for a in (b.xlen,b.ylen,b.zlen)],triangles=len(tri),
                volume_mm3=round(float(vol),3),closed_edges=True,one_solid=True)
