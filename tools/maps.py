"""Build the offline Touareg+ TPR1 from the complete OpenSpeedcam Strelka export."""
import argparse
from collections import Counter
from datetime import date, datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
from struct import Struct, pack
from tempfile import TemporaryDirectory
from zlib import crc32

from road_layers import CAMERAS, FLAGS, camera_kind, junction_controls, warning_ranges
import osc_full
import bump_series

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT/'private/maps'
CURRENT = DATA/'current.json'
DIRECT = 'https://openspeedcam.net/export'
# Touareg+ record layout. Type is a two-letter ASCII tag, independent of
# external point IDs, provider categories, UI groups and speech filenames.
RECORD = Struct('>iiii2sHHHBBBBB3x')
# Road types are decoded independently from the same extended export.
HAZARDS = set(osc_full.MASKS)
HEADER = r'IDX,X,Y,TYPE,SPEED,DIRTYPE,DIRECTION\s*//\s*OpenSpeedcam (\d\d-\d\d-\d{4} \d\d:\d\d)'


def check_date(day, today):
    if not today-timedelta(days=14) <= day <= today:
        raise ValueError('Expired or future snapshot: '+str(day))


def cameras(raw, today):
    lines = raw.decode('cp1251').splitlines()
    header = re.fullmatch(HEADER, lines[0].strip()) if lines else None
    if not header:
        raise ValueError('Expected extended OpenSpeedcam Strelka with export timestamp')
    stamp = datetime.strptime(header[1], '%d-%m-%Y %H:%M')
    check_date(stamp.date(), today)
    stats, excluded, features = Counter(), Counter(), Counter()
    ids, accepted = set(), {}
    for n, line in enumerate(lines[1:], 2):
        if not line.strip():
            continue
        try:
            columns, fields = osc_full.parse_line(line)
        except ValueError as error:
            raise ValueError('Expected extended Strelka with ID on line %d' % n) from error
        _, x, y, source, speed, mode, d = columns
        x, y = round(float(x)*1e6), round(float(y)*1e6)
        source, speed, mode, d = map(int, (source, speed, mode, d))
        uid, distance, angle, flags, _, model, _ = fields
        stats[source] += 1
        if uid in ids:
            raise ValueError('Repeated OpenSpeedcam ID on line %d' % n)
        ids.add(uid)
        if source in HAZARDS:
            excluded['other_road_layer'] += 1
            continue
        if source == 5:
            excluded['mobile'] += 1
            continue
        distance, angle = int(distance), int(angle)
        if (source not in CAMERAS or mode not in (0, 1, 2) or not 0 <= d <= 360
                or not 0 <= speed <= 180 or not 1 <= distance <= 2000 or not 1 <= angle <= 180
                or not 40000000 <= y <= 83000000 or not 19000000 <= x <= 180000000
                or not re.fullmatch('[01]{52}', flags)):
            raise ValueError('Invalid or unknown Strelka record on line %d' % n)
        # DIRECTION is the approach side, TPR1 stores the travel heading.
        heading = (d + 180) % 360
        kind = camera_kind(source,model,flags)
        if mode == 1 and flags[0] == '1':
            mode = 3
        # Two directions take precedence over an ambiguous rear flag.
        back = distance if mode == 2 else min(100, distance) if mode == 3 else 0
        # Posts, dummies, CCTV and bus lanes also carry a numeric road speed.
        # Do not turn it into a claim of speed enforcement.
        if source != 1 and not (source == 3 and flags[10] == '1'):
            speed = 0
        key = (y, x, kind, heading, mode)
        row = (y, x, kind, heading, distance, back, speed, angle, mode)
        if kind == 'RL':
            row += (junction_controls(flags),)
        if key in accepted:
            if accepted[key][1] != row:
                raise ValueError('Conflicting duplicate on line %d' % n)
            excluded['duplicate'] += 1
            continue
        features.update(name for bit,name in FLAGS.items() if flags[bit]=='1')
        accepted[key] = ('osc:'+uid, row)
    return dict(accepted.values()), dict(stamp=stamp.isoformat(), raw_types=stats,
        features=features, excluded=excluded, count=len(accepted), sha256=sha256(raw).hexdigest())


def encode(points, stamp, road_day, series=None):
    if series is None:
        series, _ = bump_series.groups(points)
    used, rows = set(), []
    for uid, point in sorted(points.items()):
        y, x, k, d, front, back, speed, angle, mode = point[:9]
        ident = int.from_bytes(sha256(uid.encode()).digest()[:4], 'big') & 0x7fffffff
        while not ident or ident in used:
            ident = (ident + 1) & 0x7fffffff
        used.add(ident)
        chain = series.get(uid)
        front, back = chain.ranges if chain else warning_ranges(front, back, mode)
        row = RECORD.pack(ident, y, x, 0, k.encode('ascii'), d, front, back, speed, 0, angle, mode, 0)
        # TPR1's three reserved bytes. Existing readers skip them.
        if k == 'RL' and len(point) > 9:
            row = row[:29] + b'R1' + bytes([point[9]])
        elif chain:
            # No section link on speed bumps. Use its two halves for the
            # forward and reverse chain numbers, with separate continuation bits.
            row = row[:12] + pack('>HH', *chain.ids) + row[16:29] + b'B1' + bytes([chain.more])
        rows.append((y, x, ident, row))
    payload = b''.join(row[-1] for row in sorted(rows))
    header = pack('>4sIIII', b'TPR1', int(stamp[:8]), int(road_day), len(rows), RECORD.size)
    return header+pack('>I', crc32(payload, crc32(header)))+payload


def check_progress(old, new):
    if (old['cameras']['stamp'] > new['cameras']['stamp']
            or new['cameras']['count'] < old['cameras']['count']*.9):
        raise ValueError('Camera date or coverage regression')
    if 'roads' in old and new['roads']['count'] < old['roads']['count']*.8:
        raise ValueError('Road coverage regression')
    if old['file'] == new['file'] and old['sha256'] != new['sha256']:
        raise ValueError('Conflicting snapshots with identical dates')


def build(strelka=None):
    DATA.mkdir(parents=True, exist_ok=True)
    today = date.today()
    previous = json.loads(CURRENT.read_text()) if CURRENT.exists() else {}
    path = strelka or osc_full.DEFAULT/'all.txt'
    if not path.is_file():
        raise SystemExit('Missing OpenSpeedcam export: '+str(path)+' (see README.md)')
    source = path.read_bytes()
    points, info = cameras(source, today)
    info.update(source=DIRECT)
    if (info['raw_types'][1] < 50000 or info['raw_types'][3] < 9000
            or not CAMERAS.keys() <= info['raw_types'].keys() or len(points) < 65000):
        raise ValueError('Incomplete RU camera export')
    exported = datetime.fromisoformat(info['stamp'])
    masks, selections = osc_full.read_controls(path.parent, exported, re.compile(HEADER))
    objects, roads = osc_full.roads(source, masks)
    points.update(objects)
    stamp = exported.strftime('%Y%m%d%H%M')
    series, stats = bump_series.groups(objects)
    raw = encode(points, stamp, stamp[:8], series)
    name = 'tp-'+stamp+'-'+stamp[:8]+'-r5.tpr'
    meta = dict(format='TPR1', file=name, count=len(points), bump_series=stats, types=Counter(p[2] for p in points.values()),
                adjusted_to_200m=Counter(p[2] for p in points.values()
                                         if warning_ranges(p[4], p[5], p[8]) != p[4:6]),
                provider='OpenSpeedcam', cameras=info, roads=roads, selections=selections, sha256=sha256(raw).hexdigest())
    if previous:
        check_progress(previous, meta)
    with TemporaryDirectory(dir=DATA) as temp:
        data = Path(temp)/name
        report = Path(temp)/CURRENT.name
        data.write_bytes(raw)
        report.write_text(json.dumps(meta, ensure_ascii=False, sort_keys=True, indent=2)+'\n')
        data.replace(DATA/name)
        report.replace(CURRENT)
    print(name, meta['count'], meta['types'], meta['sha256'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--strelka', type=Path, help='Full RU TXT beside subset-A.txt through subset-D.txt')
    build(parser.parse_args().strelka)
