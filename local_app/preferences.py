"""Small, atomic UI preferences; no accounts, results or game formulas."""
import copy
import json
import os
from pathlib import Path
import threading
import uuid
from adapters.otonote import InputError,_pairs

FORMAT='ournotes-team-up.preferences/1'
MODES=('free','challenge','trial','arena')
FIELDS={'eventId','musicId','scoreId','mode','goal','boost','challengeConsumption','budgetMs','arenaLeagueId','arenaRank','difficulty','compareSongs','songBandId','minLevel','maxLevel','scoreOverrides','resultLimit','arenaSkillPreference','arenaAutoCompare','arenaUnlimited','perfectRate','missCount'}


def valid_score_overrides(value):
    return (isinstance(value, dict) and len(value) <= 1000
            and all(isinstance(key, str) and 1 <= len(key) <= 16 and key.isascii()
                    and key.isdecimal() and not key.startswith('0') and action in ('include', 'exclude')
                    for key, action in value.items()))


def selection(value):
    if not isinstance(value,dict) or set(value)-FIELDS:raise InputError('设置内容无效')
    for key,item in value.items():
        if key=='mode':valid=item in MODES
        elif key=='scoreOverrides':valid=valid_score_overrides(item)
        elif key=='songBandId' and item=='all':valid=True
        elif key=='goal':valid=item in ('pt','score','power','items','challengePt')
        elif key=='budgetMs':valid=type(item)is int and item in (0,3000,10000,30000,60000,180000,300000,600000)
        elif key=='resultLimit':valid=type(item)is int and item in (3,10)
        elif key=='perfectRate':valid=type(item) in (int,float) and 0<=item<=100
        elif key=='difficulty':valid=item in ('EASY','NORMAL','HARD','EXPERT')
        elif key in ('compareSongs','arenaAutoCompare','arenaUnlimited'):valid=type(item)is bool
        elif key=='arenaSkillPreference':valid=type(item)is int and item in (0,1,2,3)
        else:valid=type(item)is int and 0<=item<2**53 and (key not in ('musicId','scoreId','eventId') or item>0)
        if not valid:raise InputError('设置选项无效')
    return copy.deepcopy(value)


class Preferences:
    def __init__(self,path):self.path=Path(path);self.lock=threading.RLock()
    def read(self):
        with self.lock:
            default={'format':FORMAT,'theme':'light','selection':{},'byMode':{},'notice':None}
            if not self.path.exists():return default
            try:
                if self.path.is_symlink() or getattr(self.path.lstat(),'st_file_attributes',0)&0x400 or self.path.stat().st_size>128*1024:raise ValueError()
                value=json.loads(self.path.read_bytes(),object_pairs_hook=_pairs)
                if not isinstance(value,dict) or set(value)-{'byMode'}!={'format','theme','selection'} or value['format']!=FORMAT or value['theme'] not in ('light','dark'):raise ValueError()
                active=selection(value['selection'])
                modes=value.get('byMode',{})
                if not isinstance(modes,dict) or set(modes)-set(MODES):raise ValueError()
                for mode,settings in modes.items():
                    if selection(settings).get('mode')!=mode:raise ValueError()
                if active:
                    modes[active.get('mode','free')]={**active,'mode':active.get('mode','free')}
                return {**value,'byMode':modes,'notice':None}
            except (ValueError,OSError,TypeError):
                return {**default,'notice':'上次设置暂时无法读取，已使用默认设置；卡库没有改变。'}
    def save(self,value):
        with self.lock:
            if not isinstance(value,dict) or not value or set(value)-{'theme','selection'}:raise InputError('只允许保存主题和计算选项')
            current=self.read();current.pop('notice')
            if 'theme' in value:
                if value['theme'] not in ('light','dark'):raise InputError('主题选项无效')
                current['theme']=value['theme']
            if 'selection' in value:
                active=selection(value['selection'])
                current['selection']=active
                if active:
                    mode=active.get('mode','free')
                    current['byMode'][mode]={**active,'mode':mode}
            parent=self.path.parent
            if parent.is_symlink() or (parent.exists() and getattr(parent.lstat(),'st_file_attributes',0)&0x400) or self.path.is_symlink():raise InputError('设置保存位置无效')
            parent.mkdir(parents=True,exist_ok=True)
            temp=parent/(self.path.name+'.'+uuid.uuid4().hex+'.tmp')
            try:
                with temp.open('x',encoding='utf-8') as stream:
                    json.dump(current,stream,ensure_ascii=False);stream.flush();os.fsync(stream.fileno())
                os.replace(temp,self.path)
            except OSError:raise InputError('设置未能保存，请检查文件夹权限或磁盘空间；卡库没有改变。') from None
            finally:temp.unlink(missing_ok=True)
            return {**current,'notice':None}
