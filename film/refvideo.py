import json, re, time, subprocess, difflib
from pathlib import Path
from PIL import Image, ImageDraw
from .common.paths import CHAPTER_OUT, CHAPTER_STORY

def read(p):
    return json.loads(Path(p).read_text(encoding='utf-8-sig'))

def save(p, data):
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf8')

def clean(t):
    return re.sub(r'[\W_]', '', t or '')

def align(shots, lines):
    src, dst, times = [], '', []
    for s in shots:
        a = clean(s.get('narration'))
        b = clean(''.join(l['text'] for l in s.get('lines', [])))
        src.append(max(a,b,key=len))
    for i,l in enumerate(lines,1):
        t = clean(l['content'])
        dst += t
        for j in range(len(t)):
            step = (l['to']-l['from'])/len(t)
            times.append((l['from']+step*j,l['from']+step*(j+1),i))
    hits = {}
    for x,y,k in difflib.SequenceMatcher(None,''.join(src),dst,autojunk=False).get_matching_blocks():
        if k>=2:
            hits.update((x+j,y+j) for j in range(k))
    pos, rows = 0, []
    for s,t in zip(shots,src):
        h = [hits[j] for j in range(pos,pos+len(t)) if j in hits]
        pos += len(t)
        score = round(len(h)/max(len(t),1),3)
        r = dict(idx=s['idx'],score=score,status='failed' if t else 'silent',frames=[])
        if score>=.5 and len(h)>=3 and h[-1]-h[0]<2*len(t)+5:
            a,_,i = times[h[0]]
            _,b,j = times[h[-1]]
            r.update(start=round(a,3),end=round(b,3),subs=[i,j],status='matched')
        rows.append(r)
    for i,r in enumerate(rows):
        if r['status']=='silent' and 0<i<len(rows)-1:
            a,b = rows[i-1].get('end'),rows[i+1].get('start')
            if a is not None and b is not None and b>a:
                r.update(start=a,end=b,status='inferred')
    return rows

def main(args):
    n=int(args[0])
    out=Path(CHAPTER_OUT[n])
    base=Path.home()/'.dsh-qqbot'/'workspace'/f'guichai_ep{n-200:02}'
    shots=read(CHAPTER_STORY[n])['shots']
    lines=read(str(base)+'_subs.json')['lines']
    rows=align(shots, lines)
    import hashlib
    key=hashlib.sha256(str(([x['narration'] for x in shots],[(x['from'],x['to'],x['content']) for x in lines])).encode()).hexdigest()
    if n==202 and key=='abbeee1b6459be0b557463269386b7b7711ba2b9f91e1113940b9316760efb55':
        for idx,i,j in [(7,41,55),(11,75,76),(18,108,112),(21,123,129),(25,139,144),(26,145,150),(34,188,194),(35,195,199),(37,207,212)]:
            rows[idx-1].update(start=lines[i-1]['from'],end=lines[j-1]['to'],subs=[i,j],status='reviewed')
    print('Unmapped:',[r['idx'] for r in rows if 'start' not in r])
    if '--check' in args:
        return
    start=time.monotonic()
    for d in ['ref_frames','ref_sheets']:
        (out/d).mkdir(parents=True,exist_ok=True)
    for i,r in enumerate(rows):
        if i%8==0:
            sheet=Image.new('RGB',(1000,180*min(8,len(rows)-i)))
            draw=ImageDraw.Draw(sheet)
        y=i%8*180
        draw.text((2,y+80),str(r['idx']),fill='white')
        if 'start' in r:
            r['samples']=[]
            for j,f in enumerate([.16,.5,.84]):
                t=round(r['start']+f*(r['end']-r['start']),3)
                if n==201 and i==j==0 and r['start']==10.97:
                    t=12.15  # skip title fade
                name=f"ref_frames/{r['idx']:02}_{'abc'[j]}.jpg"
                subprocess.run(['ffmpeg','-loglevel','error','-y','-ss',str(t),'-i',str(base)+'.mp4','-frames:v','1','-q:v','2',str(out/name)],check=True)
                with Image.open(out/name) as im:
                    sheet.paste(im.resize((320,180)),(40+320*j,y))
                r['frames'].append(name)
                r['samples'].append(t)
        if i%8==7 or i==len(rows)-1:
            sheet.save(out/f"ref_sheets/sheet_{rows[i-i%8]['idx']:02}-{r['idx']:02}.jpg",quality=92)
    save(out/'ref_map.json',dict(chapter=n,seconds=round(time.monotonic()-start,2),shots=rows))
