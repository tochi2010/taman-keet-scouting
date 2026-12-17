"""Durable bridge checkpoints/outbox, without browser cookies or credentials."""
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from integrations.drive_bridge import ID,atomic_json,read_json


def conversation_url(value):
    if not isinstance(value,str):return None
    try:
        parsed=urlsplit(value)
        invalid=parsed.scheme!='https' or parsed.hostname!='gemini.google.com' or parsed.username or parsed.password or parsed.port
    except ValueError:return None
    if invalid:
        return None
    if not re.fullmatch(r'/(?:u/\d+/)?app/[A-Za-z0-9_-]{4,128}/?',parsed.path):return None
    return 'https://gemini.google.com'+parsed.path.rstrip('/')


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()


def safe_error(exc):
    # Playwright errors can include the entire SAML redirect URL. Never log its query.
    text=re.sub(r'https?://[^\s\"<>]+',lambda m:m[0].split('?')[0].split('#')[0],str(exc))
    return (type(exc).__name__+': '+text).replace('\n',' ')[:450]


class BridgeJournal:
    def __init__(self,folder):
        self.folder=Path(folder);self.folder.mkdir(parents=True,exist_ok=True)

    def path(self,mid):
        if not ID.fullmatch(mid):raise ValueError('Identificador de partido inválido')
        return self.folder/(mid+'.json')

    def load(self,mid,token):
        try:r=read_json(self.path(mid))
        except (OSError,ValueError):return {}
        return r if isinstance(r,dict) and r.get('tokenDigest')==digest(token) else {}

    def save(self,mid,token,**values):
        state=self.load(mid,token)
        state.update(values,matchId=mid,tokenDigest=digest(token))
        atomic_json(self.path(mid),state)
        return state

    def result(self,mid,token,result,claim_id):
        # Retain every original response; an outbox points at the latest complete one.
        filename=mid+'-response-'+digest(result)+'.json'
        path=self.folder/filename
        if not path.exists():atomic_json(path,result)
        return self.save(mid,token,responseFile=filename,claimId=claim_id,delivered=False)

    def pending_result(self,mid,token):
        state=self.load(mid,token)
        if state.get('delivered'):return None
        name=state.get('responseFile')
        if not name or Path(name).name!=name or not name.startswith(mid+'-response-'):return None
        try:r=read_json(self.folder/name)
        except (OSError,ValueError):return None
        return r if r.get('matchId')==mid and r.get('replyToken')==token else None


class BridgeLock:
    """One browser driver per profile, released by the OS even after a crash."""
    def __init__(self,path):self.path=Path(path);self.stream=None
    def __enter__(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        self.stream=self.path.open('a+b')
        self.stream.seek(0);self.stream.write(b'0');self.stream.flush();self.stream.seek(0)
        try:
            import os
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(self.stream.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(self.stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            self.stream.close();self.stream=None
            raise RuntimeError('Ya hay un puente usando este perfil')
        return self
    def __exit__(self,*args):
        if self.stream:self.stream.close();self.stream=None
