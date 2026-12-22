"""Field approvals and reversible, chapter-scoped shot overlays."""
import argparse
import json
import re
from datetime import datetime
from pathlib import Path
from .common.paths import CHAPTER_STORY

FILE = Path(__file__).with_name('continuity_bible.json')
GROUP = dict(scene='scenes', prop='props', wardrobe='wardrobes')


def merge(book, rows, chapter, indices):
    seen = set()
    for row in rows:
        ch, cat, key, field, value, frames, note = (
            row[k] for k in 'chapter category id field value from_frames note'.split())
        if ch != chapter:
            continue
        if not isinstance(frames, list) or not frames or not all(isinstance(x,str) and x for x in frames):
            raise ValueError('missing source frames')
        target = book[GROUP[cat]][key]
        token = (cat, key, field)
        if token in seen:
            raise ValueError(token)
        seen.add(token)
        match = re.fullmatch(r'prop_refs\.(\d+)\.state', field)
        if match:
            idx = int(match[1])
            if (cat != 'prop' or key != 'phone' or idx not in indices or
                value not in ('left ear','right ear','raised left hand')):
                raise ValueError(row)
            target = book.setdefault('shot_states',{}).setdefault(str(ch),{}).setdefault(str(idx),{}).setdefault(key,{})
            field = 'state'
        elif field in ('id','approved') or type(target[field]) != type(value):
            raise ValueError(row)
        print(ch, *token, target.get(field), '->', value)
        target[field] = value
        target.setdefault('approved',{})[field] = dict(approved=True, chapter=ch, from_frames=frames, note=note)
    if not seen:
        raise ValueError('no matching approvals')


def main(argv, path=FILE):
    parser = argparse.ArgumentParser()
    parser.add_argument('chapter',type=int)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--approvals',type=Path)
    group.add_argument('--undo',type=Path)
    parser.add_argument('--apply',action='store_true')
    a = parser.parse_args(argv)
    original = path.read_bytes()
    if a.undo:
        if a.undo.resolve().parent != path.resolve().parent or not a.undo.name.startswith(path.name+'.bak-'):
            parser.error('expected a bible backup')
        payload = a.undo.read_bytes()
        for key in GROUP.values():
            if not isinstance(json.loads(payload)[key],dict):
                parser.error('invalid backup')
        print('Restore entire bible from', a.undo)
    else:
        book = json.loads(original)
        story = json.loads(Path(CHAPTER_STORY[a.chapter]).read_bytes())
        merge(book,json.loads(a.approvals.read_bytes()),a.chapter,{s['idx'] for s in story['shots']})
        payload = json.dumps(book,ensure_ascii=False,indent=2).encode()
    if a.apply:
        backup = path.with_suffix('.json.bak-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
        backup.write_bytes(original)
        print('Backup',backup)
        tmp = backup.with_suffix(backup.suffix+'.tmp')
        tmp.write_bytes(payload)
        tmp.replace(path)
    return 0
