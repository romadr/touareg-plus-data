"""Publish a synthetic map into an isolated folder and check the on-device contract."""
from pathlib import Path
from datetime import date
import sys,struct,zlib,json
from tempfile import TemporaryDirectory
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import release
from maps import RECORD

def run(root):
    day=date.today().strftime('%Y%m%d')
    stamp=day+'1234'
    name=f'tp-{stamp}-{day}-r4.tpr'
    rows=b''.join(RECORD.pack(i,10000000+i,50000000,0,b'SC' if i<=65000 else b'BP',
                               0,200,0,60 if i<=65000 else 0,0,18,1,0) for i in range(1,65002))
    h=struct.pack('>4s4I',b'TPR1',int(day),int(day),65001,32)
    raw=h+struct.pack('>I',zlib.crc32(h+rows))+rows
    (root/name).write_bytes(raw)
    report=dict(file=name,sha256=release.sha(raw),format='TPR1',count=65001,
                types={'SC':65000,'BP':1},cameras={'count':65000},roads={'count':1},provider='OpenSpeedcam')
    release.CURRENT=root/'current.json'
    release.CURRENT.write_text(json.dumps(report))
    out=release.publish(root/'dist')
    assert out.name==f'ru-{stamp}-r4'
    idx=(out/(name+'.idx')).read_bytes()
    assert len(idx)==32+9*((len(rows)+4095)//4096)
    assert idx[:24]==raw[:24] and zlib.crc32(idx[:-4])==int.from_bytes(idx[-4:],'big')
    assert int.from_bytes(idx[24:28],'big')==65000
    for num,off in enumerate(range(24,len(raw),4096)):
        page=raw[off:off+4096]
        last=RECORD.unpack_from(page,len(page)-RECORD.size)
        assert struct.unpack_from('>iIB',idx,28+9*num)==(last[1],zlib.crc32(page),0)
    values=(out/'ru-tpr1.manifest').read_text().split()
    assert values==['TPR1',out.name,name,'65001',str(len(raw)),release.sha(raw),str(len(idx)),release.sha(idx)]
    checks=(out/'SHA256SUMS').read_text().splitlines()
    assert len(checks)==4
    sd=out/'TouaregPlus-Data.zip'
    with ZipFile(sd) as package:
        members=['ru-tpr1.manifest',name,name+'.idx']
        assert package.namelist()==members and package.testzip() is None
        assert all(package.read(n)==(out/n).read_bytes() for n in members)
    assert {p.name for p in out.iterdir()}==set(members+['SHA256SUMS',sd.name])
    assert (release.publish(root/'repeated')/sd.name).read_bytes()==sd.read_bytes()
    for line in checks:
        digest,path=line.split()
        assert release.sha((out/path).read_bytes())==digest
    assert release.publish(root/'dist')==out
    (out/name).write_bytes(b'changed')
    try:release.publish(root/'dist')
    except ValueError:pass
    else:raise AssertionError('overwrote a different release')
    (root/name).write_bytes(raw[:-1])
    try:release.map_data()
    except AssertionError:pass
    else:raise AssertionError('accepted truncated data')
    print('PASS reproducible SD ZIP, synthetic release, index pages, immutable tag, SHA-256, corruption')

def directional(root):
    day=date.today().strftime('%Y%m%d')
    stamp=day+'1234'
    name=f'tp-{stamp}-{day}-r5.tpr'
    cameras=b''.join(RECORD.pack(i,55000000+i,50000000,0,b'SC',0,200,0,60,0,18,1,0)
                     for i in range(1,65001))
    def bump(i,flags):
        body=RECORD.pack(i,55000000+i*2,50000000,0,b'BP',0,200,150,0,0,15,2,0)
        return body[:12]+struct.pack('>HH',44555,33333)+body[16:29]+b'B1'+bytes([flags])
    release.CURRENT=root/'current.json'
    for mask in (1, 0, 3, 4):
        rows=cameras+bump(65001,mask)+bump(65002,2)
        h=struct.pack('>4s4I',b'TPR1',int(day),int(day),65002,32)
        raw=h+struct.pack('>I',zlib.crc32(h+rows))+rows
        (root/name).write_bytes(raw)
        report=dict(file=name,sha256=release.sha(raw),format='TPR1',count=65002,
                    types={'SC':65000,'BP':2},cameras={'count':65000},roads={'count':2},
                    bump_series={'members':2,'directional_series':2},provider='OpenSpeedcam')
        release.CURRENT.write_text(json.dumps(report))
        if mask==1:
            out=release.publish(root/'dist')
            assert out.name==f'ru-{stamp}-r5'
            assert (out/name).read_bytes()==raw
        else:
            try:release.map_data()
            except AssertionError:pass
            else:raise AssertionError('invalid series endpoint or flags')
    print('PASS r5 directional groups, unsigned IDs and malformed continuation flags')

if __name__=='__main__':
    with TemporaryDirectory() as tmp:
        run(Path(tmp))
        directional(Path(tmp))
