"""Offline smoke tests using only synthetic solids in private temporary folders."""
import json, tempfile, unittest, zipfile
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
import numpy as np
import flow
from geometry import box,decorate,dimensions,import_cutter,housing
from inspect_mesh import read,measure,bounds

class Tests(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root=Path(td.name)
        (self.root/'style.md').write_text('steel',encoding='utf-8')
        (self.root/'schema.json').write_text((flow.ROOT/'schema.json').read_text())
        rp=patch.object(flow,'ROOT',self.root)
        rp.start()
        self.addCleanup(rp.stop)
        self.p=dict(size_mm=[48,30,54],grid_mm=50.8,face=dict(edge_x=3,edge_z=2,
            base=1.6,relief=2.4,glue_gap=.25),cutter=dict(path='tool.stl',anchor_xyz=[0,0,0],
            rotate_xyz=[0,0,0]),ports_yz=dict(left=[[0,12],[0,38]],right=[[0,12],[0,38]]))
        flow.save(flow.prof('test'),self.p)
        self.tool=box(2,0,6,6,-2,4,0.5)
        self.tool.exportStl(str(self.root/'tool.stl'))
        self.recipe={'elements':[dict(kind=k,x=x,y=y,w=w,h=h,rise=z)
            for k,x,y,w,h,z in [('plate',21,25,40,47,0.6), ('armor',10,10,12,10,1.0),
                ('bolt',10,10,3,3,2),('disc',26,10,6,6,1.4),('vent',11,24,16,12,1.8),
                ('pipe',36,24,4,36,2),('ribs',12,40,16,8,2),('ring',26,25,10,10,1.8)]]}
    def test_stl_and_fit(self):
        self.tool.exportStep(str(self.root/'tool.step'))
        for ext in ('stl','step'):
            self.assertAlmostEqual(self.tool.Volume(),import_cutter(self.root/('tool.'+ext)).Volume(),places=3)
        flow.parts('test')
        flow.parts('test',approve=True)
        flow.parts('test',wall=True)
        path=next((self.root/'out'/'cores').rglob('core.stl'))
        tri=next(read(path))
        m=measure(tri,[0.35])
        self.assertEqual(m['size_mm'],[48,30,54])
        self.assertEqual([q['yz_center'] for q in m['left']['0.35'][1:]],[[0,12],[0,38]])
        self.p['ports_yz']['left'][0][1]=13
        flow.save(flow.prof('test'),self.p)
        self.assertNotEqual(flow.mechanical_hash(self.p),flow.load(self.root/'profiles'/'test.fit')['fingerprint'])
    def test_3mf(self):
        path=self.root/'probe.3mf'
        with zipfile.ZipFile(path,'w') as archive:
            archive.writestr('3D/3dmodel.model','''<model xmlns="a" xmlns:p="b" unit="centimeter">
            <resources><object id="1"><components><component p:path="/3D/Objects/b.model" objectid="2"
            transform="1 0 0 0 1 0 0 0 1 2 0 1"/></components></object></resources>
            <build><item objectid="1" transform="0 1 0 -1 0 0 0 0 1 1 2 3"/><item objectid="1"/></build></model>''')
            archive.writestr('3D/Objects/b.model','''<model xmlns="a" unit="centimeter"><resources>
            <object id="2"><mesh><vertices><vertex x="0" y="0" z="0"/><vertex x="2" y="0" z="0"/>
            <vertex x="0" y="1" z="0"/></vertices><triangles><triangle v1="0" v2="1" v3="2"/></triangles>
            </mesh></object></resources></model>''')
        items=list(read(path))
        self.assertEqual(len(items),2)
        lo,hi=bounds(items[0])
        self.assertEqual(lo.tolist(),[0,40,40])
        self.assertEqual(hi.tolist(),[10,60,40])
    def test_offline(self):
        params=SimpleNamespace(profile='test',name='one',text='test prompt',base=None,manual=False)
        with patch.object(flow,'ask',return_value=self.recipe):
            flow.new(params)
        a=flow.build('one')
        b=flow.build('one')
        self.assertEqual(a,b)
        params.base='one'
        params.name='two'
        params.manual=True
        flow.new(params)
        self.assertIn('Previous revision', (flow.design('two')/'prompt.txt').read_text(encoding='utf-8'))
        self.assertRaises(ValueError,flow.new,params)
        self.recipe['elements'][0]['x']=0
        self.assertRaises(ValueError,decorate,self.p,self.recipe)
    def test_cli_boundary(self):
        def fake_cli(cmd,**kwargs):
            self.assertEqual(sorted(x.name for x in Path(kwargs['cwd']).iterdir()),['schema.json'])
            self.assertIn('read-only',cmd)
            self.assertEqual(kwargs['input'].decode(),'эскиз')
            return SimpleNamespace(stdout=json.dumps(self.recipe).encode())
        with patch('flow.shutil.which',return_value='codex'), patch('flow.subprocess.run',side_effect=fake_cli):
            self.assertEqual(flow.ask('эскиз'),self.recipe)

if __name__=='__main__': unittest.main()
