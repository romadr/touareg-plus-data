"""Synthetic importer cases and integrity checks against the actual release pair."""
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from struct import unpack_from
import sys
import unittest
from zlib import crc32

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
import maps
import json
from release import map_data


DAY = date(2026, 12, 16)
HEADER = 'IDX,X,Y,TYPE,SPEED,DIRTYPE,DIRECTION // OpenSpeedcam 15-12-2026 14:05'


def line(uid, kind=1, mode=1, d=180, flag=0, model='', confirmation=''):
    return ('1,53.250000,56.830000,%d,60,%d,%d // %024x | 500 | 25 | %d%s | %s | %s | ' %
            (kind, mode, d, uid, flag, '0'*51, confirmation, model))


def parse(*rows):
    return maps.cameras(('\n'.join([HEADER, *rows])).encode('cp1251'), DAY)


class Cameras(unittest.TestCase):
    def test_heading_rear_bidirectional_and_speed(self):
        points, info = parse(line(1, d=179, flag=1), line(2, 3, 2, 360, 1),
                                line(3, 11), line(4, 12, model='Платон'), line(5, 10, 0))
        by_type = {p[2]: p[3:] for p in points.values()}
        self.assertEqual(info['stamp'], '2026-12-15T14:05:00')
        self.assertEqual(by_type['SC'], (359, 500, 100, 60, 25, 3))
        self.assertEqual(by_type['RL'], (180, 500, 500, 0, 25, 2, 0))
        self.assertEqual(by_type['DM'][-1], 0)
        for kind in ('BL', 'DM', 'PT'):
            self.assertEqual(by_type[kind][3], 0)

    def test_specialized_cameras(self):
        def record(kind, *bits):
            flags=''.join('1' if i in bits else '0' for i in range(52))
            text=line(1,kind).replace('0'*52,flags)
            rows,_=parse(text)
            return next(iter(rows.values()))
        for bit,tag in ((11,'SS'),(6,'PC'),(8,'MK'),(3,'LC'),(7,'LC'),(12,'OC'),(15,'MC')):
            self.assertEqual(record(1,bit)[2],tag)
        self.assertEqual(record(1,8,11,6)[2],'SS')
        self.assertEqual(record(12,4)[2],'PK')
        self.assertEqual(record(12,37)[2],'CP')
        self.assertEqual(record(23,16)[2],'WC')
        self.assertEqual(record(3,10)[6],60)
        self.assertEqual(record(3,9)[6],0)
        self.assertEqual(next(iter(parse(line(1,model='Ящик антивандальный'))[0].values()))[2],'BX')

    def test_light_controls(self):
        for bits, limit, mask in [((8,9),0,3), ((9,10),60,1), ((3,7,8,9,10),60,7),
                                   ((11,),0,0), ((4,6,13),0,56), ((),0,0)]:
            flags=''.join('1' if i in bits else '0' for i in range(52))
            points,_=parse(line(1,3).replace('0'*52,flags))
            data=maps.encode(points,'202612151405','20261215')[24:]
            self.assertEqual((len(data),data[16:18],data[24],data[29:]),(32,b'RL',limit,b'R1'+bytes([mask])))
        raw=maps.encode(parse(line(1))[0],'202612151405','20261215')
        self.assertEqual(raw[-3:],bytes(3))

    def test_bad_input_and_duplicates(self):
        for rows in [(line(1), line(1)), (line(1), line(2).replace(',60,', ',70,')),
                     (line(1, 999),), (line(1, d=361),), ('1,52,53,3,60,1,90',)]:
            with self.assertRaises(ValueError):
                parse(*rows)
        points, info = parse(line(1), line(2))
        self.assertEqual(len(points), 1)
        self.assertEqual(info['excluded']['duplicate'], 1)

    def test_mobile_is_excluded(self):
        rows, info = parse(line(1, 5, confirmation='14-12-2026'), line(2, 5))
        self.assertFalse(rows)
        self.assertEqual(info['excluded']['mobile'], 2)

    def test_own_format(self):
        points, _ = parse(line(1))
        raw = maps.encode(points, '202612151405', '20261215')
        self.assertEqual(raw[:4], b'TPR1')
        self.assertEqual(raw[24+16:24+18], b'SC')
        self.assertEqual(maps.RECORD.size, 32)

    def test_freshness_and_regression(self):
        for delta in (-15, 1):
            with self.assertRaises(ValueError):
                maps.check_date(DAY+timedelta(days=delta), DAY)
        def snapshot(stamp='2026-12-15', count=100, roads=100, digest='test'):
            return dict(file='snapshot', sha256=digest, cameras=dict(stamp=stamp, count=count),
                        roads=dict(count=roads))
        for other in (snapshot('2026-12-14'), snapshot(count=89), snapshot(roads=79), snapshot(digest='x')):
            with self.assertRaises(ValueError):
                maps.check_progress(snapshot(), other)


class FullExport(unittest.TestCase):
    def test_chains(self):
        def row(north, east=0, angle=0, mode=2, tag='BP'):
            return (55000000+round(north/.111226), 50000000+round(east/.0638), tag,
                    angle, 100, 100 if mode==2 else 0, 0, 15, mode)
        # One shared street with different endpoints in opposite directions.
        pts = dict(a=row(0, angle=359), b=row(127, angle=180),
                   c=row(360, mode=1), d=row(394, angle=180, mode=1))
        rows, stats = maps.bump_series.groups(pts)
        self.assertEqual(stats['lengths'], {3:2})
        rows = {k: v.ids+[v.more] for k, v in rows.items()}
        f, r, mask = rows['a']
        self.assertEqual(mask, 1)
        self.assertTrue(f and r and f!=r)
        self.assertEqual(rows['b'], [r, f, 3])
        self.assertEqual(rows['c'], [f, 0, 0])
        self.assertEqual(rows['d'], [r, 0, 1])
        raw = maps.encode(pts, '202612161758', '20261216')
        self.assertEqual(raw, maps.encode(dict(reversed(list(pts.items()))), '202612161758', '20261216'))
        for i, key in enumerate('abcd'):
            pos = 24 + i*32
            self.assertEqual(unpack_from('>HH',raw,pos+12),tuple(rows[key][:2]))
            self.assertEqual(raw[pos+29:pos+32], b'B1'+bytes([rows[key][2]]))
        for bad in (row(90, 12), row(100, angle=30), row(30, angle=180, mode=1),
                    row(100, mode=0), row(200), row(3), row(70, tag='PX')):
            self.assertFalse(maps.bump_series.groups({'a':row(0, mode=1),'b':bad})[0])
        # Unequal approaches must not turn a pair into a solitary tail.
        tail = list(row(30))
        tail[4] = 200
        records, stats = maps.bump_series.groups({'a': row(0), 'b': tuple(tail)})
        self.assertEqual(stats['extended_ranges'], 1)
        self.assertTrue(180 <= records['a'].ranges[0] <= 190)
        self.assertEqual(records['a'].ranges[1], 100)
        # Respect an existing explicit series, even with no nearby points.
        self.assertEqual(maps.osc_full.classify('BP',{19}), 'BG')
        self.assertEqual(maps.encode({'a':row(0, tag='BG')},'202612161758','20261216')[40:42],b'BG')
        self.assertEqual(maps.bump_series.groups(dict(a=row(0),b=row(110),c=row(400)))[1]['lengths'],{2:2})

    def test_short_approaches(self):
        for tag,mode,front,back,want in (
                ('BP',2,1,1,(200,200)), ('RX',2,25,24,(25,200)),
                ('SC',3,24,24,(200,24)), ('PX',1,25,0,(25,0)),
                ('RL',1,24,0,(200,0)), ('MK',0,8,0,(200,0))):
            raw=maps.encode({'osc:1':(55000000,50000000,tag,0,front,back,0,15,mode)},
                            '202612161758','20261216')
            self.assertEqual(maps.RECORD.unpack_from(raw,24)[6:8],want)

    def test_types_and_distances(self):
        def read(kind,mask,mode=1,dist=500):
            text=line(1,kind,mode=mode).replace('| 500 |','| %d |'%dist)
            return maps.osc_full.roads((HEADER+'\n'+text).encode(),{'%024x'%1:(mask,text)},strict=False)[0]
        for code,mask,tag in ((19,5,'CH'),(19,6,'PX'),(31,0,'GD'),(31,9,'RH'),
                              (31,11,'NO'),(100,7,'EX'),(100,0,'EN'),(101,14,'SL')):
            result,=read(code,mask,mode=2,dist=2000).values()
            self.assertEqual(result[2:6],(tag,180 if tag=='EX' else 0,2000,2000))
        self.assertFalse(read(31,11,mode=0))
        self.assertFalse(read(20,12))
        for dist in (0,2001):
            with self.assertRaises(ValueError):
                read(18,0,dist=dist)
        with self.assertRaises(ValueError):
            read(31,7)

    def test_junctions(self):
        for bits,tag in (([],'JX'),([27],'JA'),([28],'JG'),([11],'JS'),([29],'JE'),([30],'JR'),
                         ([40],'JV'),([30,28],'JY'),([28,40],'JL'),([29,11],'JX'),([28,11],'JS')):
            self.assertEqual(maps.osc_full.junction(set(bits)),tag)


@unittest.skipUnless(maps.CURRENT.exists(),"Local export required")
class Package(unittest.TestCase):
    def test_real_files(self):
        report, files = map_data()
        self.assertEqual(report['provider'],'OpenSpeedcam')
        self.assertTrue({'supplement','osm'}.isdisjoint(report))
        self.assertEqual(set(report['selections']),set('ABCD'))
        name = report['file']
        data, index = files[name], files[name+'.idx']
        self.assertEqual(index[:24], data[:24])
        self.assertEqual(crc32(index[:-4]), unpack_from('>I', index, len(index)-4)[0])
        counts = Counter(row[4].decode('ascii') for row in maps.RECORD.iter_unpack(data[24:]))
        self.assertEqual(counts, report['types'])
        self.assertEqual(data[:4], b'TPR1')
        self.assertTrue(name.endswith('.tpr'))

if __name__=="__main__": unittest.main()
