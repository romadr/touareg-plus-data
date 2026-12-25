from datetime import date, datetime
from io import BytesIO
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
from maps import CURRENT, check_date, RECORD
from osc_full import ROAD_CODES
from road_layers import CAMERA_TAGS
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import struct
from tempfile import TemporaryDirectory
import zlib

if not __debug__:
    raise SystemExit('Run without -O so release checks are enabled')

def sha(data):
    return sha256(data).hexdigest()


def map_data():
    report=json.loads(CURRENT.read_text())
    return report,index_map(report)


def index_map(report):
    name=report['file']
    if not re.fullmatch(r'tp-[0-9]{12}-[0-9]{8}-r[45]\.tpr',name):
        raise ValueError('Invalid map filename')
    raw=(CURRENT.parent/name).read_bytes()
    assert sha(raw)==report['sha256']
    magic,stamp,osm,count,step,total=struct.unpack_from('>4s5I',raw)
    assert report['format']=='TPR1'
    assert (magic,stamp,osm)==(b'TPR1',int(name[3:11]),int(name[16:24]))
    for value in (stamp,osm):
        value=str(value)
        check_date(date(int(value[:4]),int(value[4:6]),int(value[6:])), date.today())
    assert step==RECORD.size and len(raw)==24+count*step<=16*1024*1024 and count==report['count']
    assert zlib.crc32(raw[24:],zlib.crc32(raw[:20]))==total
    data=bytearray(raw[:24])
    assert report['provider']=='OpenSpeedcam' and stamp==osm
    devices=report['cameras']['count']
    assert count==devices+report['roads']['count']
    data.extend(struct.pack('>I',devices))
    previous=(-90000000,0,0)
    ids=set()
    cameras=0
    counts=Counter()
    series,ends=Counter(),Counter()
    members=0
    for start in range(24,len(raw),4096):
        page=raw[start:start+4096]
        for i,(ident,y,x,link,tag,d,front,back,speed,avg,angle,mode,role) in enumerate(RECORD.iter_unpack(page)):
            kind=tag.decode('ascii')
            assert ident>0 and ident not in ids and previous<(y,x,ident)
            ids.add(ident)
            assert abs(y)<=90000000 and abs(x)<=180000000 and d<360
            assert 0<front<=2000 and back<=2000 and speed<=180 and 0<angle<=180 and mode<=3
            counts[kind]+=1
            assert not (avg or role)
            if link:
                assert name.endswith('-r5.tpr') and kind in ('BP','BG') and mode in (1,2)
                pos=i*RECORD.size+29
                assert page[pos:pos+2]==b'B1'
                more=page[pos+2]
                assert more<4
                members+=1
                for direction,number in enumerate(((link>>16)&65535,link&65535)):
                    if number:
                        assert direction<mode
                        series[number]+=1
                        if not more & (1<<direction):
                            ends[number]+=1
                    else:
                        assert not more & (1<<direction)
            elif kind in ('BP','BG'):
                assert not any(page[i*RECORD.size+29:(i+1)*RECORD.size])
            assert front>=25 and (mode!=2 or back>=25)
            if kind in CAMERA_TAGS:
                cameras+=1
            else:
                assert kind in ROAD_CODES
                if kind=='SL':
                    assert 10<=speed<=130 and speed%10==0 and mode in (1,2)
                else:
                    assert speed==0
            previous=y,x,ident
        data.extend(struct.pack('>iIB',previous[0],zlib.crc32(page),0))
    assert all(size>=2 and ends[k]==1 for k,size in series.items())
    if name.endswith('-r5.tpr'):
        assert members==report['bump_series']['members']
        assert len(series)==report['bump_series']['directional_series']
    assert counts==report['types'] and cameras==devices and count>cameras
    assert report['cameras']['count']>=65000
    data.extend(struct.pack('>I',zlib.crc32(data)))
    return {name:raw,name+'.idx':bytes(data)}


SD_FILE = 'TouaregPlus-Data.zip'
MANIFEST = 'ru-tpr1.manifest'


def sd_archive(files, name):
    """Fixed names in the ZIP root, no system scripts, paths or source dumps."""
    stamp=datetime.strptime(name[3:15],'%Y%m%d%H%M')
    stream=BytesIO()
    members=[MANIFEST,name,name+'.idx']
    with ZipFile(stream,'w',allowZip64=False) as archive:
        for member in members:
            entry=ZipInfo(member,stamp.timetuple()[:6])
            entry.create_system=3
            archive.writestr(entry,files[member],compress_type=ZIP_DEFLATED)
    with ZipFile(stream) as archive:
        assert archive.namelist()==members
        for member in members:
            assert archive.read(member)==files[member]
    return stream.getvalue()


def publish(root=None):
    report, files = map_data()
    name = report['file']
    tag = 'ru-' + name[3:15] + name[24:27]
    data, index = files[name], files[name+'.idx']
    values = ['TPR1',tag,name,report['count'],len(data),sha(data),len(index),sha(index)]
    files[MANIFEST] = (' '.join(map(str,values))+'\n').encode('ascii')
    files[SD_FILE] = sd_archive(files,name)
    files['SHA256SUMS'] = ''.join(sha(files[n])+'  '+n+'\n' for n in sorted(files)).encode()
    if root is None:root = Path(__file__).resolve().parents[1]/'dist'
    root.mkdir(exist_ok=True)
    target = root/tag
    if target.exists():
        if {p.name:p.read_bytes() for p in target.iterdir()} != files:
            raise ValueError('Refusing to overwrite an existing data release')
    else:
        with TemporaryDirectory(dir=root) as folder:
            ready = Path(folder)/tag
            ready.mkdir()
            for item,raw in files.items():
                (ready/item).write_bytes(raw)
            ready.rename(target)
    print(tag,report['count'],'rows,',report['cameras']['count'],'cameras')
    return target


if __name__=='__main__':
    publish()
