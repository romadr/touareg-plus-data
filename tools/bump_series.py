"""Chain consecutive speed bumps separately in each direction of travel."""
from collections import Counter, defaultdict
from math import cos, radians, sin, sqrt

from road_layers import warning_ranges

# Extend a run across a longer straight gap only with a third, close neighbour.
NEAR, FAR = 150, 275
METRES = 0.111226  # one microdegree north


class Member:
    def __init__(self, point):
        self.ids = [0, 0]
        self.more = 0
        self.ranges = list(warning_ranges(point[4], point[5], point[8]))


def groups(points):
    cells = defaultdict(list)
    ahead, behind = {}, {}

    def consider(p, q):
        # A two-way row contributes two independent approaches. A pair of
        # opposite one-way records is never evidence of a series.
        y, x, _, heading = points[p][:4]
        yy, xx, _, other = points[q][:4]
        north = (yy-y)*METRES
        east = (xx-x)*METRES*cos(radians((yy+y)*0.5e-6))
        gap2 = north*north + east*east
        if gap2 < 8**2 or gap2 > FAR**2:
            return
        close = gap2 <= NEAR**2
        for a in range(points[p][8]):
            course = (heading + 180*a) % 360
            for b in range(points[q][8]):
                turn = (other + 180*b - course + 180) % 360 - 180
                if abs(turn) > (15 if close else 5):
                    continue
                angle = radians(course + turn/2)
                offset = abs(east*cos(angle) - north*sin(angle))
                if offset > (6 if close else 4):
                    continue
                start, end = (p, a), (q, b)
                if north*cos(angle) + east*sin(angle) < 0:
                    start, end = end, start
                if start not in ahead or (gap2, end) < ahead[start]:
                    ahead[start] = gap2, end
                if end not in behind or (gap2, start) < behind[end]:
                    behind[end] = gap2, start

    # These cells cover 275 m even at the northern boundary of the RU export.
    for uid in sorted(points):
        y, x, tag = points[uid][:3]
        if tag not in ('BP', 'BG') or points[uid][8] not in (1, 2):
            continue
        i, j = y//2500, x//21000
        for yy in range(i-1, i+2):
            for xx in range(j-1, j+2):
                for other in cells.get((yy, xx), ()):
                    consider(other, uid)
        cells[i, j].append(uid)

    # Require reciprocal nearest neighbours so forks cannot merge chains.
    links = {a: b for a, (_, b) in ahead.items() if behind[b][1] == a}
    short = {a: b for a, b in links.items() if ahead[a][0] <= NEAR**2}
    ends = set(short.values())
    links = {a: b for a, b in links.items() if a in short or a in ends or b in short}
    rows, sizes = {}, Counter()
    extended = 0
    for number, start in enumerate(sorted(set(links) - set(links.values())), 1):
        if number > 65535:
            raise ValueError('Too many directional speed bump series')
        key, chain = start, []
        while key is not None:
            chain.append(key)
            key = links.get(key)
        sizes[len(chain)] += 1
        # A long range on the last bump can admit it before the head. Extend
        # upstream coverage only enough to see the nearer point first, leaving
        # each downstream approach intact for drivers entering mid-series.
        reach = 0
        for uid, reverse in reversed(chain):
            key = uid, reverse
            if uid not in rows:
                rows[uid] = Member(points[uid])
            row = rows[uid]
            row.ids[reverse] = number
            if key in links:
                row.more |= 1 << reverse
                lead = reach - max(0, int(sqrt(ahead[key][0])) - 15)
                if lead > row.ranges[reverse]:
                    row.ranges[reverse] = lead
                    extended += 1
            reach = row.ranges[reverse]
    return rows, dict(directional_series=sum(sizes.values()), members=len(rows), extended_ranges=extended,
                      inferred=sum(points[k][2] == 'BP' for k in rows), lengths=sizes)
