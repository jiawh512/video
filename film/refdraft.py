"""Build review copies from visual annotations. No bible writes."""
from .refvideo import read,save,Path,CHAPTER_OUT,CHAPTER_STORY
import sys
import hashlib

def build(n):
    out=Path(CHAPTER_OUT[n])
    rows=read(out/'ref_map.json')['shots']
    signatures={201:'6923534753785c0af61db68de37213efa85cc2512d19b60d8c9e549a7a912fee',
                202:'737b0d1b3de60d990d7f8487194241af45f597038e9acc772fc4e8533a5ac622'}
    if hashlib.sha256(str(rows).encode()).hexdigest()!=signatures[n]:
        raise ValueError('映射变更，请重新目检和标注')
    manual=read(Path(__file__).with_name('continuity_bible.json'))
    shots=read(CHAPTER_STORY[n])['shots']
    assert len(rows)==len(shots) and all(len(r['frames'])==3 for r in rows)
    draft=dict(chapter=n,approved=False,scenes={},props={},wardrobes={})
    def add(group,key,refs,confidence='high',**fields):
        frames=[f'ref_frames/{int(x[:-1]):02}_{x[-1]}.jpg' for x in refs.split()]
        assert all((out/f).is_file() for f in frames)
        draft[group][key]=dict(id=key,source_frames=frames,confidence=confidence,approved=False,**fields)
    def scene(key,refs,env,furniture,decor,exclude):
        add('scenes',key,refs,environment=env,furniture=furniture,decor=decor,exclude_in_sample=exclude)
    def prop(key,refs,look,owner,state,lock,confidence='high',count=1):
        add('props',key,refs,confidence,appearance=look,owner=owner,count=count,states=state,
            lock_candidates=lock,visible_in=sorted(set(int(x[:-1]) for x in refs.split())))
    def wear(key,refs,look,shoes='未清晰入画'):
        add('wardrobes',key,refs,outfit=look,shoes=shoes,changes='取样未见换装')
    wear('杨间','1a 7b 16c 37b' if n==201 else '2b 22c 35b','炭黑敞襟长外套、黑裤、黑腰带，胸前敞开','鞋尖裁切，白鞋待证')
    wear('万德路','10a 27a' if n==201 else '4b 6b','黑宽檐帽、红外套、黄围巾、白衬衣红领带、金链')
    scene('LOC_CABIN','18b 27a' if n==201 else '1a 6b 8b','暖木色前舱，侧窗','米色高背椅、黑头枕','浅色窗帘、木隔断','S6座位背景未见挂画' if n==202 else '座位区未见书架')
    if n==201:
        scene('LOC_ER_ROOM','1a 5b','有窗病房，木墙裙','带轮病床、饮水机','隔帘、绿植、百叶窗','未见诊桌、玻璃柜')
        scene('CAR','6c 7b','暗窗车内','米色座椅、方向盘','浅色头枕','非医院走廊')
        scene('LOC_AIRPORT','8a 10a 16c','蓝灰航站楼及安检插镜','闸机、浅灰台面、蓝排椅','盆栽、登机导牌','未见书写夹板')
        wear('医生','1a 4b','白大褂、深领带、眼镜、听诊器','棕色鞋尖疑似')
        wear('安检员','10a 11c','深蓝制服、帽、肩章、腰带，两名男性形象')
        prop('phone','8b 9b 12c 13b 14b 15b 16c 37b 38b','掌长亮黄硬壳矩形，材质待证','杨间','8–9、12尾至15左耳，16切右耳，37–38右耳','黄壳、逐段持侧','medium')
        prop('bag','8a 11b','黑灰软质翻盖包，约腰宽','杨间','右手提，11仅露局部，肩带不明','颜色、翻盖','medium')
        prop('case','10a 10c 34b','黄色圆角拉杆箱，黑猫图案与字母，轮子可见，约半身长，材质不明','红衣帽男（疑万德路）','横放后打开，34插回忆','图案、颜色、归属待核','medium')
        prop('counter','10a 11b 12a','灰白长直台面，材质不明','机场','固定','浅色','medium')
        prop('china','10c 34b','浅蓝扎口包裹和金色细颈器形，约手掌至前臂长，瓷质未证','黄箱持有人','开箱露出','暂不锁','low',None)
        prop('steering_wheel','6c 7b','黑色圆形硬质方向盘，肩宽','车辆','驾驶','圆形、黑色')
    else:
        scene('REAR_CABIN','12a 17b 38b','冷灰后舱','灰色多排座椅、舷窗','远端黄褐双门','未见可辨厕所门把')
        scene('LOC_AFT_LAV','22c 23a 24b','米褐方砖卫生间','白马桶、碗形洗手盆','棕色马赛克腰线','未见档案本或明确门扇')
        wear('王东','12b 22c','蓝衬衫、深蓝领带裤装、肩章、带徽大檐帽')
        wear('空乘','2b 8b','蓝紫短裙套装、小帽、绿色丝巾、白色腿部','远景脚部过小')
        wear('女乘客','23b 35c','红外衣、白色前襟')
        prop('phone','9a 10b 17b 18b 19a '+' '.join(f'{i}b' for i in range(24,34)),'亮黄掌长硬壳机，长天线、小屏、圆键，材质不明','杨间','9–10右耳，17–19左耳，24–33左手举起','天线、黄壳、持侧')
        prop('sidearm','22c','亮黄枪身黑握把，略长于手掌，材质不明','杨间','伸向王东，未见接稳','双色、借出方向')
        prop('framed_panel','8b 9a 10a','两块蓝白底红标黑框方板，约头宽，材质不明','航司','木门上固定，可能为窗或标牌','位置，勿移到S6','medium',2)
        prop('rear_doors','12a 17b 38b','黄褐双扇带窄窗，人高，材质不明','航司','远端关闭，不能认作厕所门','双扇','medium')
    save(out/'continuity_auto.json',draft)
    md=[f'# {n} 待审对照','左为手工设定，右为参考采样。空列表只表示没有确认帧。','']
    for g in ['props','scenes','wardrobes']:
        md+=['## '+g,'','|项目|手工|参考|手工镜号|prop_refs 镜号|采样镜号|','|---|---|---|---|---|---|']
        for k in sorted(set(manual[g])|set(draft[g])):
            a=manual[g].get(k,{})
            b=draft[g].get(k,{})
            refs=[s['idx'] for s in shots if any(p['id']==k for p in s.get('prop_refs',[]))] if g=='props' else []
            vis=manual['episode_props'].get(str(n),{}).get(k,[]) if n==202 else a.get('visible_in',[])
            if not (refs or vis or b or (g=='props' and k in manual['episode_props'].get(str(n),{}))): continue
            def desc(x):
                return ' '.join(str(x[f]) for f in ('appearance','owner','states','environment','furniture','decor','outfit','shoes') if f in x) or '—'
            md.append(f"|{k}|{desc(a)}|{desc(b)}|{vis}|{refs}|{b.get('visible_in',[])}|")
        md.append('')
    (out/'continuity_diff.md').write_text('\n'.join(md),encoding='utf8')

if __name__=='__main__':
    build(int(sys.argv[1]))
