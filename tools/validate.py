#!/usr/bin/env python3
"""Structural checks only: no claim of recognition accuracy."""
import argparse, copy, json, math
from pathlib import Path
import jsonschema
SCHEMA=json.loads((Path(__file__).resolve().parents[1]/'schema/lines.schema.json').read_text())
def validate(d):
    jsonschema.Draft202012Validator(SCHEMA).validate(d)
    def need(ok,msg):
        if not ok: raise ValueError(msg)
    def finite(x):
        if isinstance(x,float): need(math.isfinite(x),'nonfinite number')
        elif isinstance(x,dict):
            for v in x.values(): finite(v)
        elif isinstance(x,list):
            for v in x: finite(v)
    finite(d); seen=set(); nums=[p['page'] for p in d['pages']];need(nums==sorted(set(nums)),'page numbers must be ordered and unique')
    for p in d['pages']:
        w,h=p['page_width'],p['page_height']; lines=p['lines']; glyphs=p.get('glyphs',[]); objects={o['id']:o for o in lines}; gs={g['id'] for g in glyphs}
        def box(r):
            if r is not None: need(r['top_left_x']+r['width']<=w+1e-6 and r['top_left_y']+r['height']<=h+1e-6,'region outside page')
        for o in lines+glyphs:
            k=o['id'];need(k not in seen,'duplicate ID '+k);seen.add(k);box(o['region']);need((o['region'] is None)==(o['geometry_status']=='unavailable'),'geometry status mismatch '+k)
        order=p['reading_order'];need(len(set(order))==len(order) and set(order)<=objects.keys(),'invalid reading order')
        for o in lines:
            k=o['id']; parent=o.get('parent_id'); children=o.get('children_ids',[])
            if parent is not None:need(parent in objects and k in objects[parent].get('children_ids',[]),'invalid parent '+k)
            need(len(set(children))==len(children),'duplicate child '+k)
            for c in children:need(c in objects and objects[c].get('parent_id')==k,'invalid child '+c)
            trail={k}; q=parent
            while q is not None:
                need(q not in trail and q in objects,'parent cycle or missing parent');trail.add(q);q=objects[q].get('parent_id')
            need(set(o.get('glyph_ids',[]))<=gs,'missing glyph');need(set(o.get('related_ids',[]))<=objects.keys(),'missing related object')
            if o['type']=='math':need(o['status']!='recognized' or o['math']['latex'] is not None,'recognized math without latex')
            if o['type']=='table':
                t=o['table'];nr,nc=t['nrows'],t['ncols'];slots=set()
                if nr is None or nc is None:need(nr is None and nc is None and not t['cells'] and o['status']!='recognized','unknown table dimensions');continue
                for c in t['cells']:
                    box(c['region']);r,j=c['row'],c['col'];rs,cs=c['rowspan'],c['colspan'];need(r+rs<=nr and j+cs<=nc,'cell outside grid');s={(a,b) for a in range(r,r+rs) for b in range(j,j+cs)};need(not slots&s,'overlapping cells');slots|=s
                    if 'id' in c:need(c['id'] in objects and objects[c['id']]['type']=='table_cell' and objects[c['id']].get('parent_id')==k,'invalid table cell link')
                    for mid in c.get('math_ids',[]):need(mid in objects and objects[mid]['type']=='math','invalid cell math ID')
                need(o['status']!='recognized' or len(slots)==nr*nc,'incomplete recognized grid')
if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('file',type=Path);ap.add_argument('--self-test',action='store_true');a=ap.parse_args();d=json.loads(a.file.read_text());validate(d);print('PASS: structural contract')
    if a.self_test:
        mutations=[lambda x:x['pages'][0]['lines'][0]['region'].update(width=999999),lambda x:x['pages'][0]['lines'][1].update(parent_id='missing'),lambda x:x['pages'][0]['lines'][3]['table']['cells'][1].update(col=0),lambda x:x['pages'][0]['lines'][2]['math'].update(latex=None)]
        for m in mutations:
            bad=copy.deepcopy(d);m(bad)
            try:validate(bad)
            except (ValueError,jsonschema.ValidationError):continue
            raise AssertionError('mutation accepted')
        print(f'PASS: {len(mutations)} negative controls')
