"""Recoverable Gemini UI worker: checkpoints before sends, durable result outbox."""
import json
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from playwright.sync_api import sync_playwright,Error as BrowserError

from integrations.bridge_recovery import BridgeJournal,BridgeLock,conversation_url,digest,safe_error
from integrations.drive_bridge import atomic_json,read_json


class BridgeStopped(Exception):pass
class AmbiguousSubmission(Exception):pass
class IncompleteReply(ValueError):pass


def local_request(client,method,url,*,pause=time.sleep,**kwargs):
    for attempt in range(4):
        try:
            response=client.request(method,url,**kwargs)
            if response.status_code in {429,500,502,503,504} and attempt<3:
                pause(min(8,2**attempt));continue
            response.raise_for_status();return response
        except httpx.RequestError:
            if attempt==3:raise
            pause(min(8,2**attempt))


def auth_destination(url):
    parsed=urlsplit(url or '')
    return parsed.scheme in {'http','https'} and parsed.hostname not in {'gemini.google.com','localhost','127.0.0.1','::1'}


def sign_in_visible(page):
    sign_in=page.get_by_role('link',name=re.compile(r'^(sign in|iniciar sesi[oó]n|acceder|fazer login)$',re.I)).or_(
        page.get_by_role('button',name=re.compile(r'^(sign in|iniciar sesi[oó]n|acceder|fazer login)$',re.I)))
    return any(item.is_visible() for item in sign_in.all())


def challenge_visible(page):
    text=page.get_by_text(re.compile(r'verify (that )?you are human|unusual traffic|verifica que eres humano|tr[aá]fico inusual',re.I))
    frames=page.locator('iframe[title*="challenge"],iframe[title*="desafío"]')
    return any(x.is_visible() for x in text.all()+frames.all())


def app_ready(page,agent):
    return urlsplit(page.url).hostname=='gemini.google.com' and agent.composer(page).is_visible() and not sign_in_visible(page)


def wait_ready(page,agent,checkpoint=None):
    deadline=time.monotonic()+90
    while not agent.stopping():
        if page.is_closed():raise BrowserError('La pestaña de Gemini se cerró')
        if challenge_visible(page):
            agent.report_status('USER_ACTION_REQUIRED','Gemini pide una verificación en su ventana; se conserva la cola')
            deadline=time.monotonic()+90
            if checkpoint:checkpoint.sync(page)
            agent.pause(2);continue
        if app_ready(page,agent):return
        if auth_destination(page.url) or sign_in_visible(page):
            agent.report_status('LOGIN_REQUIRED','Completa el inicio de sesión en la ventana de Gemini; la cola está guardada')
            deadline=time.monotonic()+90
        elif time.monotonic()>=deadline:raise TimeoutError('Gemini no mostró su editor; se reintentará sin perder la cola')
        if checkpoint:checkpoint.sync(page)
        agent.pause(1)
    raise BridgeStopped()


def navigate(page,destination,agent,checkpoint=None):
    if auth_destination(page.url):wait_ready(page,agent,checkpoint)
    for attempt in range(3):
        try:
            if page.url!=destination:page.goto(destination,wait_until='domcontentloaded',timeout=30000)
            wait_ready(page,agent,checkpoint);return
        except BrowserError:
            if auth_destination(page.url):
                wait_ready(page,agent,checkpoint)
                if page.url!=destination:continue
                return
            if page.is_closed() or attempt==2:raise
            agent.report_status('RETRYING','Reconectando la pestaña de Gemini')
            agent.pause(2**attempt)


class Checkpoint:
    def __init__(self,agent,client,journal,job,token):
        self.agent=agent;self.client=client;self.journal=journal;self.job=job;self.token=token
        local=journal.load(job['id'],token)
        if local.get('generation',0)!=job.get('generation',0):
            journal.save(job['id'],token,generation=job.get('generation',0),checkpoint={},responseFile=None,initialFile=None,reviewAttempts=0,delivered=False)
            local={}
        self.value=dict(local.get('checkpoint') or job.get('checkpoint') or {})
        self.last_sync=0

    def save(self,page=None,**values):
        self.value.update(values)
        url=conversation_url(page.url) if page is not None else None
        if url:self.value['conversationUrl']=url
        self.journal.save(self.job['id'],self.token,checkpoint=self.value)
        self.sync(page,force=True)

    def sync(self,page=None,force=False):
        self.agent.touch_status()
        url=conversation_url(page.url) if page is not None else None
        changed=url and url!=self.value.get('conversationUrl')
        if changed:
            self.value['conversationUrl']=url
            self.journal.save(self.job['id'],self.token,checkpoint=self.value)
        if not force and not changed and time.monotonic()-self.last_sync<15:return
        local_request(self.client,'POST',self.agent.BASE+'/agent/'+self.job['id']+'/checkpoint',pause=self.agent.pause,
            json={'claimId':self.job['claimId'],'checkpoint':self.value})
        self.last_sync=time.monotonic()


def responses(page):
    # Prefer the stable custom element. The fallback covers alternate Gemini layouts.
    primary=page.locator('model-response')
    return primary if primary.count() else page.locator('[data-message-author-role="model"], .model-response-text')


def wait_response(page,agent,cp,kind,baseline,timeout,*,resume=False):
    deadline=time.monotonic()+timeout;last=None;stable=0
    while not agent.stopping() and time.monotonic()<deadline:
        if page.is_closed():raise BrowserError('Se cerró la pestaña durante el análisis')
        if auth_destination(page.url) or sign_in_visible(page) or challenge_visible(page):
            wait_ready(page,agent,cp);deadline=time.monotonic()+timeout
        cp.sync(page)
        items=responses(page)
        if items.count()>(0 if resume else baseline):
            text=items.last.inner_text(timeout=10000)
            if text!=last:last=text;stable=time.monotonic()
            result=agent.extract_result(text,cp.job['id'],cp.token,require_four=False)
            correct=result is not None and (('limitations' in result and 'redScore' not in result) if kind=='auto' else 'redScore' in result)
            if correct and time.monotonic()-stable>=5:
                if not (resume and cp.value.get('phase')=='REVIEW_PENDING' and digest(result)==cp.value.get('previousDigest')):
                    return result
            # A completed malformed reply gets a bounded corrective prompt rather
            # than a fatal bridge shutdown or a blind MP4 resubmission.
            if text and not correct and time.monotonic()-stable>=20:
                generating=page.get_by_role('button',name=re.compile(r'stop response|stop generating|detener respuesta|detener generaci[oó]n|interromper resposta',re.I))
                if not any(x.is_visible() for x in generating.all()):raise IncompleteReply('Gemini terminó una respuesta sin JSON completo y correlacionado')
        agent.pause(1)
    if agent.stopping():raise BridgeStopped()
    raise TimeoutError('Respuesta de Gemini pendiente fuera del plazo; se conserva la conversación')


def stage(page,agent,cp,phase,message,kind,timeout,previous=None):
    if hasattr(agent,'stopping') and agent.stopping():raise BridgeStopped()
    pending=cp.value.get('phase')==phase and cp.value.get('sendIntent')
    if pending:
        if not conversation_url(cp.value.get('conversationUrl')):
            raise AmbiguousSubmission('Hay un envío previo sin URL de conversación; se evita duplicarlo')
        agent.report_status('RECOVERING','Recuperando la respuesta de la misma conversación',cp.job['id'])
        return wait_response(page,agent,cp,kind,0,timeout,resume=True)
    wait_ready(page,agent,cp)
    box=agent.composer(page)
    box.fill(message,timeout=30000)
    baseline=responses(page).count()
    cp.save(page,phase=phase,sendIntent=True,submitted=False,previousResponses=baseline,
        previousDigest=digest(previous) if previous is not None else '')
    if agent.stopping():
        cp.save(page,sendIntent=False,submitted=False)
        raise BridgeStopped()
    send=page.get_by_role('button',name=re.compile(r'^(send( message)?|enviar( mensaje| mensagem)?)$',re.I))
    send.first.click(timeout=90000)
    cp.job['submitted']=True
    cp.save(page,submitted=True)
    return wait_response(page,agent,cp,kind,baseline,timeout)


def archive(journal,mid,raw):
    filename=mid+'-observed-'+digest(raw)+'.json'
    path=journal.folder/filename
    if not path.exists():atomic_json(path,raw)
    return filename


def saved_initial(journal,job,token):
    name=journal.load(job['id'],token).get('initialFile')
    if not name or Path(name).name!=name or not name.startswith(job['id']+'-observed-'):return None
    try:raw=read_json(journal.folder/name)
    except (OSError,ValueError):return None
    return raw if raw.get('matchId')==job['id'] and raw.get('replyToken')==token else None


def analyze(page,agent,cp):
    job=cp.job;mid=job['id'];journal=cp.journal;token=cp.token
    destination=conversation_url(cp.value.get('conversationUrl'))
    if cp.value.get('sendIntent') and not destination:raise AmbiguousSubmission('Envío interrumpido sin conversación recuperable')
    navigate(page,destination or agent.URL,agent,cp)
    if not destination or cp.value.get('phase')=='UPLOADED':
        video=Path(job['clipPath'])
        if not video.is_file():raise ValueError('No está el MP4 local')
        agent.report_status('UPLOADING','Adjuntando MP4; el trabajo permanece guardado',mid)
        agent.attach(page,video)
        cp.save(page,phase='UPLOADED',sendIntent=False,submitted=False)
    phase=cp.value.get('phase')
    if phase in {None,'UPLOADED','AUTO_PENDING'}:
        from integrations.autonomous_exchange import prompt
        agent.report_status('AUTONOMOUS','Analizando AUTO; recuperación de conversación activada',mid)
        try:
            early=stage(page,agent,cp,'AUTO_PENDING',prompt(mid,token,job['durationSeconds']),'auto',240)
            archive(journal,mid,early)
            local_request(cp.client,'POST',agent.BASE+'/agent/'+mid+'/autonomous',pause=agent.pause,json={'claimId':job['claimId'],'result':early})
        except (IncompleteReply,TimeoutError,ValueError) as exc:
            agent.LOG.warning('AUTO limitado: %s',safe_error(exc))
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in {400,422}:raise
            agent.LOG.warning('AUTO preliminar no validado; continúa el scouting completo')
        cp.save(page,phase='AUTO_DONE',sendIntent=False,submitted=False)
    initial=saved_initial(journal,job,token)
    if cp.value.get('phase')=='REVIEW_PENDING':
        try:initial=stage(page,agent,cp,'REVIEW_PENDING','','full',180,previous=initial)
        except TimeoutError:
            if initial is None:raise
            journal.save(mid,token,reviewAttempts=3)
            agent.report_status('REVIEW_LIMITED','Corrección pendiente; se conserva el informe verificable anterior',mid)
        journal.save(mid,token,initialFile=archive(journal,mid,initial))
        cp.save(page,phase='FULL_DONE',sendIntent=False,submitted=False)
    if initial is None:
        for repair in range(3):
            message=job['prompt']+'\nDevuelve un único objeto JSON completo como texto, sin Markdown ni archivos.'
            if repair:message='La respuesta anterior quedó incompleta o no contiene JSON válido. Vuelve a revisar el mismo MP4 y devuelve el objeto completo.\n'+message
            agent.report_status('ANALYZING','Esperando el scouting completo; checkpoint guardado',mid)
            try:
                initial=stage(page,agent,cp,'FULL_PENDING',message,'full',480)
                journal.save(mid,token,initialFile=archive(journal,mid,initial))
                cp.save(page,phase='FULL_DONE',sendIntent=False,submitted=False)
                break
            except (IncompleteReply,TimeoutError):
                if repair==2:raise
                # This is a corrective request in the same conversation, not an MP4 resend.
                cp.save(page,phase='AUTO_DONE',sendIntent=False,submitted=False)
    from integrations.scouting_quality import review_until_done
    used=int(journal.load(mid,token).get('reviewAttempts',0))
    def revise(message,round_number):
        nonlocal used,initial
        used+=1;journal.save(mid,token,reviewAttempts=used)
        cp.save(page,reviewRound=used)
        agent.report_status('REVIEWING',f'Comprobando evidencia · corrección {used}/3',mid)
        result=stage(page,agent,cp,'REVIEW_PENDING',message,'full',180,previous=initial)
        initial=result
        journal.save(mid,token,initialFile=archive(journal,mid,result))
        cp.save(page,phase='FULL_DONE',sendIntent=False,submitted=False)
        return result
    result,quality,_=review_until_done(initial,revise,mid,token,job['durationSeconds'],max_rounds=max(0,3-used))
    job['qualityReview']=quality
    journal.result(mid,token,result,job['claimId'])
    cp.save(page,phase='FULL_DONE',sendIntent=False,submitted=False)
    return result


def token_for(job):
    match=re.search(r'replyToken="([0-9a-f]{48})"',job.get('prompt',''))
    if not match:raise ValueError('Prompt sin token de correlación')
    return match[1]


def worker_id(folder):
    path=Path(folder)/'bridge-worker-id'
    try:value=path.read_text(encoding='ascii').strip()
    except OSError:value=''
    if not re.fullmatch(r'[0-9a-f]{48}',value):
        value=secrets.token_hex(24);path.write_text(value,encoding='ascii')
    return value


def run(agent):
    agent.PROFILE.mkdir(parents=True,exist_ok=True)
    import logging
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s',
        handlers=[logging.StreamHandler(),logging.FileHandler(agent.PROFILE.parent/'gemini-bridge.log',encoding='utf-8')])
    journal=BridgeJournal(agent.PROFILE.parent/'recovery')
    identity=worker_id(agent.PROFILE.parent)
    headers=dict(agent.HEADERS,**{'X-Scouting-Worker':identity})
    with BridgeLock(agent.PROFILE.parent/'bridge-worker.lock'),sync_playwright() as driver,httpx.Client(timeout=30,headers=headers,trust_env=False) as client:
        context=None;page=None;failures=0
        try:
            while not agent.stopping():
                job=None;cp=None
                try:
                    agent.touch_status()
                    job=local_request(client,'GET',agent.BASE+'/agent/next',pause=agent.pause).json().get('job')
                    if not job:
                        agent.report_status('IDLE','Puente supervisado; esperando partidos',None);agent.pause(3);continue
                    token=token_for(job);cp=Checkpoint(agent,client,journal,job,token)
                    result=journal.pending_result(job['id'],token)
                    if result is None:
                        if context is None:
                            agent.report_status('STARTING','Abriendo Gemini y recuperando su perfil',job['id'])
                            context=driver.chromium.launch_persistent_context(str(agent.PROFILE),channel='chrome',headless=False,chromium_sandbox=True)
                        if page is None or page.is_closed():
                            live=[p for p in context.pages if not p.is_closed()]
                            page=(next((p for p in live if urlsplit(p.url).hostname=='gemini.google.com'),None)
                                or next((p for p in live if auth_destination(p.url)),None)
                                or next(iter(live),None) or context.new_page())
                        result=analyze(page,agent,cp)
                    agent.report_status('SAVING','Guardando resultado desde la bandeja persistente',job['id'])
                    local_request(client,'POST',agent.BASE+'/agent/'+job['id']+'/complete',pause=agent.pause,json={'claimId':job['claimId'],'result':result})
                    journal.save(job['id'],token,delivered=True)
                    failures=0
                    agent.report_status('IDLE','Resultado recibido; la validación y captura continúan',job['id'])
                except BridgeStopped:break
                except httpx.HTTPError as exc:
                    agent.LOG.warning('Conexión local: %s',safe_error(exc))
                    agent.report_status('OFFLINE','Reconectando con Captura AI; resultados y checkpoint guardados',job['id'] if job else None)
                    agent.pause(5)
                except Exception as exc:
                    from integrations.scouting_quality import ReviewBlocked
                    needs_user=isinstance(exc,(AmbiguousSubmission,ReviewBlocked))
                    agent.LOG.warning('Fallo recuperable del puente: %s',safe_error(exc))
                    if job:
                        try:local_request(client,'POST',agent.BASE+'/agent/'+job['id']+'/fail',pause=agent.pause,
                            json={'claimId':job['claimId'],'error':safe_error(exc),'recoverable':True,'needsUser':needs_user})
                        except httpx.HTTPError:pass
                    if context:
                        try:context.close()
                        except Exception:pass
                    context=None;page=None;failures+=1
                    agent.report_status('RECOVERING','Reabriendo Gemini; el resto de la cola continúa' if not needs_user else 'Un partido requiere revisión; continúo con los demás',job['id'] if job else None)
                    agent.pause(min(60,2**min(failures,6)))
        finally:
            if context:
                try:context.close()
                except Exception:pass
