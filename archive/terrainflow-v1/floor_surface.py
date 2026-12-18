"""Local mesh relief, clipped above the mechanical base."""
import hashlib
import numpy as np
from manifold3d import Manifold, Mesh64
from geometry import require
from inspect_mesh import stl

P = 50.8
FIRST = 4
SIDE_CELLS = (1, 3, 5, 7)


def source(root):
    return root/'references'/'floors'/'SF Floor Tile 3x3 A v01.STL'


def fingerprint(root):
    path = source(root)
    require(path.is_file(), 'Нет локального файла '+path.name)
    return list(hashlib.sha256(path.read_bytes()).digest())


def solid(tri):
    vertices, ids = np.unique(tri.reshape(-1, 3), axis=0, return_inverse=True)
    obj = Manifold(Mesh64(vertices, ids.reshape(-1, 3).astype('uint64')))
    require(obj.volume() > 0, 'Ошибка замкнутости поверхности STL')
    return obj


def reference(root):
    tri = stl(source(root))
    tri -= tri.min((0, 1))
    require(np.allclose(tri.max((0, 1)), [3*P, 3*P, 9.748], atol=.0001),
            'Проверьте габариты исходной плитки')
    return solid(tri)


def local_cell(obj, index):
    x, y = index % 3, 2-index//3
    return obj.translate((-x*P,-y*P,0))


def cell(obj, index):
    # Avoid slivers at source seams and coincident walls on adjacent patches.
    window = Manifold.cube((P-.02, P-.02, 2)).translate((.01,.01,7.9))
    return local_cell(obj,index) ^ window


def decorative_recesses(obj, index):
    # B2 reaches 5.582 mm, side cells 6.568 mm. Components crossing
    # the lower plane belong to connectors and are handled separately.
    bottom = 5.4 if index == 4 else 6.4
    window = Manifold.cube((P-.02,P-.02,8.05-bottom)).translate((.01,.01,bottom))
    voids = window - local_cell(obj,index)
    return [v for v in voids.decompose()
            if bottom+.001 < v.bounding_box()[2] < 8 and v.bounding_box()[5] > 8]


def center_sockets(obj):
    # Windows enclose the four measured cavities. Their actual profiles
    # come from the local solid, including the stepped retaining shoulders.
    tools = []
    for offset in (52.8, 93.6):
        for x,y,w,d in [(69.7,offset,13,6),(offset,69.7,6,13)]:
            window = Manifold.cube((w,d,8.1)).translate((x,y,0))
            tool = window - obj
            require(tool.volume()>0 and tool.bounding_box()[2]>0, 'Нет верхнего гнезда')
            tools.append(tool.translate((-P,-P,0)))
    return Manifold.compose(tools)


def stl_triangles(body):
    """Keep distinct vertex fans separate when STL drops vertex indices."""
    mesh = body.to_mesh64()
    vertices = mesh.vert_properties.copy()
    faces = mesh.tri_verts.astype(np.int64)
    _, ids, counts = np.unique(vertices.astype('f4'), axis=0,
                                return_inverse=True, return_counts=True)
    for j in np.flatnonzero(counts[ids.ravel()] > 1):
        rows, cols = np.where(faces == j)
        neighbors = faces[rows, (cols+1)%3]
        # Move toward this fan only, by at most half a micron.
        delta = vertices[neighbors].mean(axis=0) - vertices[j]
        vertices[j] += delta * min(.05, .0005/max(np.linalg.norm(delta), 1e-10))
    vertices = vertices.astype('f4')
    require(len(np.unique(vertices, axis=0)) == len(vertices),
            'Совпадающие вершины STL после разделения')
    check_edges(faces)
    return vertices[faces].astype(float)


def check_edges(faces):
    # Pack each pair of indices into one integer for large STL files.
    start = faces.astype(np.int64)
    end = np.roll(start, 1, axis=1)
    edges = np.sort(((start << 32) + end).ravel())
    reverse = np.sort(((end << 32) + start).ravel())
    require(np.all(start != end) and np.all(edges[1:] != edges[:-1])
            and np.array_equal(edges, reverse), 'Нарушена ориентация или связность граней STL')


def preserve_ports(body, original, x, y, mechanical):
    # Keep the original retaining shoulders and socket entrances at every Z.
    windows = Manifold.compose([
        Manifold.cube((w,d,10)).translate((u,v,0))
        for offset in (2,42.8)
        for u,v,w,d in [(18.9,offset,13,6),(offset,18.9,6,13)]])
    position = (x*P,y*P,0)
    window = windows.translate(position)
    lateral = window.trim_by_plane((0,0,-1),-8) - mechanical
    insert = (original ^ windows).translate(position) - lateral
    return (body - window) + insert


def apply_surface(models, path, decor, qa, top_ports=None):
    base = solid(stl(path))
    mechanical = base
    patches = []
    sockets = 0
    recesses = []
    for y, row in enumerate(reversed(decor)):
        for x, kind in enumerate(row):
            if kind >= FIRST:
                patch = models[kind]
                if kind >= 100 and patch.bounding_box()[2] < 8:
                    # Deep assets describe the finished volume within their footprint.
                    a,b,z,u,v,_ = patch.bounding_box()
                    position = (x*P,y*P,0)
                    window = Manifold.cube((u-a,v-b,8-z)).translate((a,b,z))
                    local = base.translate((-x*P,-y*P,0))
                    cuts = window - patch
                    for socket in (window - local).decompose():
                        if socket.volume()>1e-7 and (socket ^ cuts).volume()>1e-8:
                            # Separate coincident faces at STL precision.
                            footprint = socket.project().offset(.0005)
                            cuts -= footprint.extrude(8-z).translate((0,0,z))
                    recesses.append(cuts.translate(position))
                    patch = patch.trim_by_plane((0,0,1),8)
                elif kind < 100:
                    # Replace the interior while retaining the CAD perimeter and sockets.
                    window = Manifold.cube((P-.01,P-.01,8)).translate((.005,.005,0))
                    local_base = base.translate((-x*P,-y*P,0))
                    lateral = window - local_base
                    patch = patch ^ Manifold.cube((P-.01,P-.01,10)).translate((.005,.005,0))
                    if lateral.volume()>1e-8:
                        if kind != FIRST+4 and (lateral - patch).volume()>.00001:
                            for socket in lateral.decompose():
                                if (socket - patch).volume()>.00001:
                                    roof = socket.project().offset(.0005).extrude(8)
                                    patch += roof ^ window
                        require(abs((patch ^ lateral).volume()-lateral.volume())<.001,
                                'Верхние вырезы пересекают боковые гнёзда')
                        patch = patch - lateral
                    recesses.append(window.translate((x*P,y*P,0)))
                require(patch.volume()>0, 'Пустая поверхность')
                patches.append(patch.translate((x*P,y*P,0)))
                if kind == FIRST+4:
                    sockets += 4
    if recesses:
        cuts = Manifold.compose(recesses)
        base = base - cuts
    result = (base + Manifold.compose(patches)).simplify(.0001)
    for row,col in top_ports or []:
        result = preserve_ports(result,models[8],col,len(decor)-1-row,mechanical)
        sockets += 4
    shells = [part for part in result.decompose() if part.volume()>1e-9]
    require(len(shells)==1, 'Отдельный фрагмент декора')
    mesh = shells[0].to_mesh()
    tri = mesh.vert_properties[mesh.tri_verts, :3]
    tri = stl_triangles(solid(tri.astype(float)))
    # Check the actual float32 coordinates used by binary STL.
    checked = solid(tri)
    require(len(checked.decompose()) == 1 and checked.num_tri() == len(tri)
            and checked.bounding_box()[5] <= 9.7481 and checked.volume()>0,
            'Не удалось соединить декор с основой')
    write_stl(path,tri)
    qa.update(oriented_edges=True, step_base_only=True, top_sockets=sockets, triangles=len(tri), volume_mm3=round(checked.volume(),3),
              size_mm=[round(v,4) for v in checked.bounding_box()[3:]])


def write_stl(path,tri):
    records = np.zeros(len(tri), dtype=[('n','<3f4'),('p','<f4',(3,3)),('attr','<u2')])
    records['p'] = tri
    normals = np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0])
    lengths = np.linalg.norm(normals,axis=1)
    require(np.all(lengths>0), 'Вырожденная грань STL')
    records['n'] = normals / lengths[:,None]
    path.write_bytes(bytes(80)+len(tri).to_bytes(4,'little')+records.tobytes())

