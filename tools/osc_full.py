"""Parse a single full Russian OpenSpeedcam snapshot and its type selections."""
from collections import Counter
from datetime import datetime
from hashlib import sha256
from pathlib import Path
import re

from osc_types import ALERTS
from road_layers import CAMERAS

# Four overlapping selections recover original category membership despite
# the Strelka writer merging 19/31/100. Match on the 24-digit ID, never IDX.
# A: average speed, exit, children, poor road, overtaking ban
# B: average speed, exit, crossing, junction, speed limit, overtaking ban
# C: exit, crossing, children, speed limit, bend
# D: railway crossing, speed limit, poor road, bend, overtaking ban
MASKS = {6:{8:'RX'},16:{2:'JX'},18:{0:'BP'},19:{5:'CH',6:'PX'},20:{12:'turn'},
         31:{0:'GD',9:'RH',11:'NO'},100:{0:'EN',7:'EX'},101:{14:'SL'}}
ROAD_CODES = set(ALERTS) | set('RX BP BG PX CH ST GW EN EX NO TB RS SL RH'.split())
DEFAULT = Path(__file__).resolve().parents[1]/'private'/'openspeedcam'
DEFECTS = ((25,'EA'),(24,'JP'),(21,'PH'),(20,'RT'),(22,'WV'),(26,'RS'))
HAZARDS = ((33,'NE'),(11,'ST'),(28,'GW'),(36,'WK'),(31,'DB'),(47,'NB'),
           (45,'TB'),(5,'CH'),(6,'PS'),(35,'AN'),(34,'TM'),(46,'RV'),
           (43,'IJ'),(51,'TU'),(49,'ND'),(50,'NL'),(48,'NR'),(42,'BI'),
           (41,'OW'),(39,'DD'),(38,'UD'),(40,'LV'))


def junction(flags):
    # One message at a site. Do not announce conflicting right-of-way rules.
    if 29 in flags and flags.intersection((11,28,30)):
        return 'JX'
    if 11 in flags:
        return 'JS'
    if 30 in flags:
        return 'JY' if 28 in flags else 'JR'
    if 28 in flags:
        return 'JL' if 40 in flags else 'JG'
    if 29 in flags:
        return 'JE'
    if 40 in flags:
        return 'JV'
    return 'JA' if 27 in flags else 'JX'


def classify(category, flags):
    if category=='JX':
        return junction(flags)
    if category=='RX' and 11 in flags:
        return 'RZ'
    if category=='BP' and 19 in flags:
        return 'BG'
    if category=='PX' and 44 in flags:
        return 'PF'
    if category in ('RH','GD'):
        if category=='GD' and {49,50} <= flags:
            return 'NR'
        rules = DEFECTS if category=='RH' else HAZARDS
        return next((code for bit,code in rules if bit in flags),category)
    return category


def parse_line(line):
    body,sep,extra=line.partition('//')
    cols=body.strip().split(',')
    parts=[val.strip() for val in extra.split('|')]
    if not sep or len(cols)!=7 or len(parts)!=7 or not re.fullmatch('[0-9a-f]{24}',parts[0]):
        raise ValueError('Expected extended OpenSpeedcam Strelka with IDs')
    return cols,parts


def read_controls(folder, stamp, header):
    selected,inputs={},{}
    for i,key in enumerate('ABCD'):
        path=folder/('subset-'+key+'.txt')
        raw=path.read_bytes()
        lines=raw.decode('cp1251').splitlines()
        match=header.fullmatch(lines[0].strip()) if lines else None
        if not match or abs((datetime.strptime(match[1],'%d-%m-%Y %H:%M')-stamp).total_seconds())>3600:
            raise ValueError('Inconsistent OpenSpeedcam selection time: '+key)
        count=0
        for line in lines[1:]:
            if not line.strip():
                continue
            _,parts=parse_line(line)
            uid=parts[0]
            mask,prior=selected.get(uid,(0,line))
            if prior!=line or mask & (1<<i):
                raise ValueError('Conflicting or duplicate selection '+key+': '+uid)
            selected[uid]=(mask|(1<<i),line)
            count+=1
        if not count:
            raise ValueError('Empty OpenSpeedcam selection: '+key)
        inputs[key]=dict(stamp=match[1],count=count,sha256=sha256(raw).hexdigest())
    return selected,inputs


def roads(raw, controls, strict=True):
    result,seen={},{}
    source,features,excluded,short=Counter(),Counter(),Counter(),Counter()
    for line in raw.decode('cp1251').splitlines()[1:]:
        if not line.strip():
            continue
        (_,x,y,code,speed,mode,d),(uid,dist,angle,bits,_,_,_)=parse_line(line)
        mask,copy=controls.pop(uid,(0,line))
        code=int(code)
        if copy!=line or mask and code not in MASKS:
            raise ValueError('Selection differs from full export: '+uid)
        if code in CAMERAS or code==5:
            continue
        category=MASKS.get(code,{}).get(mask)
        if not category or not re.fullmatch('[01]{52}',bits):
            raise ValueError('Unknown type or inconsistent selections: '+uid)
        source[category]+=1
        flags={i for i,bit in enumerate(bits) if bit=='1'}
        features.update(flags)
        if category=='turn' or 32 in flags:
            excluded['turn' if category=='turn' else 'accident_site']+=1
            continue
        k=classify(category,flags)
        y,x=round(float(y)*1e6),round(float(x)*1e6)
        speed,mode,d,dist,angle=map(int,(speed,mode,d,dist,angle))
        if not (40000000<=y<=83000000 and 19000000<=x<=180000000 and mode in (0,1,2)
                and 0<=d<=360 and 0<=speed<=180 and 1<=dist<=2000 and 1<=angle<=180):
            raise ValueError('Invalid road geometry or distance: '+uid)
        # Strelka reverses only exits relative to Navitel. Do not fabricate the
        # reverse of an entrance on a potentially divided or one-way road.
        course=(d+(0 if k=='EX' else 180))%360
        if k=='SL' and not (10<=speed<=130 and speed%10==0):
            raise ValueError('No spoken value available for speed sign: '+uid)
        if mode==0 and k in ('SL','NO','NE','OW','ST','GW'):
            excluded['missing_sign_direction']+=1
            continue
        if dist<25:
            short[k]+=1
        row=(y,x,k,course,dist,dist if mode==2 else 0,speed if k=='SL' else 0,angle,mode)
        signature=y,x,k,course,mode
        if signature in seen:
            if seen[signature]!=row:
                raise ValueError('Conflicting road geometry: '+uid)
            excluded['duplicate']+=1
            continue
        seen[signature]=row
        result['osc:'+uid]=row
    if controls:
        raise ValueError('Selection contains objects missing from full export')
    if strict:
        for name,minimum in dict(BP=35000,EN=20000,PX=8000,NO=3000,CH=100,JX=1800,
                                 RX=3000,SL=4000,RH=3500,GD=500,EX=10).items():
            if source[name]<minimum:
                raise ValueError('Incomplete Russian OpenSpeedcam category: '+name)
    return result,dict(categories=source,features=features,excluded=excluded,
                       under_25m=short,count=len(result))
