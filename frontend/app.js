import {renderGemini, webMode, initGemini, enqueueVideo} from "./gemini-web.js";
import {renderGeminiLocal, initGeminiLocal, enqueueLocalVideo, localWebMode} from "./gemini-web-local.js";
const $=s=>document.querySelector(s); const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function api(url,opts){const r=await fetch(url,opts);if(!r.ok)throw new Error(await r.text());return r.json()}
async function refresh(){const [s,m,p]=await Promise.all([api('/api/status'),api('/api/matches'),api('/api/providers')]);initGemini(s.mode);initGeminiLocal(s.mode);$('#health').textContent='Local listo';$('#health').style.color='var(--accent)';$('#cards').innerHTML=[['Matches',s.matches],['Procesados',s.processed],['En revisión',s.pending_reviews],['Modo',s.mode]].map(x=>'<div class="card"><span class="muted">'+x[0]+'</span><strong>'+esc(x[1])+'</strong></div>').join('');$('#matches').innerHTML=m.length?'<table><thead><tr><th>Match</th><th>Equipos</th><th>Estado</th><th>Confianza</th></tr></thead><tbody>'+m.map(x=>'<tr><td>'+esc(x.match_number)+'</td><td>R '+esc(x.red_1||'—')+' · '+esc(x.red_2||'—')+' / B '+esc(x.blue_1||'—')+' · '+esc(x.blue_2||'—')+'</td><td>'+esc(x.status)+'</td><td>'+Math.round(x.confidence*100)+'%</td></tr>').join('')+'</tbody></table>':'<p class="muted">Aún no hay matches. Importa un video y crea uno.</p>';$('#providers').innerHTML=p.map(x=>'<div class="provider"><strong>'+esc(x.name)+'</strong><div class="'+(x.ready?'ready':'not-ready')+'">'+(x.ready?'Disponible':'No configurado')+'</div><small class="muted">'+x.capabilities.join(' · ')+'</small></div>').join('')}
async function startLive(form){
  const f=new FormData(form);
  const q=new URLSearchParams({url:f.get('url'),name:f.get('name')||'directo',signal_mode:'true'});
  if(f.get('event')?.trim())q.set('event',f.get('event').trim());
  try {
    await api('/api/streams/start?'+q,{method:'POST'});
    $('#liveMsg').textContent=webMode?'Escuchando la trompeta. Los recortes confirmados entrarán en la cola de Drive.':'Escuchando la trompeta en esta PC.';
    pollStream();
  } catch(err){$('#liveMsg').textContent=err.message}
}
$('#upload').onsubmit=async e=>{
  e.preventDefault();
  const form=e.target, button=$('#uploadButton'), file=form.elements.file.files[0];
  if(!file)return;
  button.disabled=true;
  $('#uploadMsg').textContent='Preparando MP4…';
  try{
    let r;
    if(localWebMode){
      if(file.size>2_000_000_000)throw new Error('El MP4 supera el límite local de 2 GB.');
      r=await enqueueLocalVideo(form,progress=>{
        if(progress.done){$('#uploadMsg').textContent='Archivo recibido; validando el video…';return;}
        const loaded=(progress.loaded/1048576).toFixed(1), total=(progress.total/1048576).toFixed(1);
        $('#uploadMsg').textContent=`Subiendo MP4: ${loaded} de ${total} MB (${Math.round(progress.loaded/progress.total*100)}%)`;
      });
      $('#uploadMsg').textContent='MP4 guardado localmente y añadido a la cola: '+r.id;
    }else{
      r=webMode?await enqueueVideo(form):await api('/api/vods/import',{method:'POST',body:new FormData(form)});
      $('#uploadMsg').textContent=webMode?'MP4 en cola: '+r.id:'Importado: '+r.path;
    }
    await Promise.allSettled([refresh(),pollStream()]);
  }catch(err){$('#uploadMsg').textContent='No se pudo importar el video: '+err.message}
  finally{button.disabled=false}
};
$('#youtubeLive').onsubmit=async e=>{e.preventDefault();startLive(e.target)};
$('#twitchLive').onsubmit=async e=>{e.preventDefault();startLive(e.target)};
for(const form of [$('#youtubeLive'),$('#twitchLive')]){
  const input=document.createElement('input');
  input.name='event'; input.placeholder='Código FTCScout (opcional)'; input.maxLength=24;
  input.setAttribute('aria-label','Código de evento FTCScout');
  form.querySelector('button').before(input);
}
$('#stopLive').onclick=async()=>{try{const r=await api('/api/streams/stop',{method:'POST'});$('#liveMsg').textContent='Captura detenida: '+(r.output||'sin archivo');pollStream();refresh()}catch(err){$('#liveMsg').textContent=err.message}};
let showAllReports = false;
const reportList = document.createElement('div');
$('#streamLog').closest('section').after(reportList);
reportList.onclick=async event=>{
  const history=event.target.closest('button[data-toggle-history]');
  if(history){showAllReports=!showAllReports;await pollStream();return;}
  const open=event.target.closest('button[data-open-match]');
  if(open){
    const id=open.dataset.openMatch;
    if(/^partido_[a-f0-9]{12}$/.test(id)){
      window.open('/static/match-viewer.html?match='+encodeURIComponent(id),
                  'tk_'+id, 'popup=yes,width=1350,height=900');
    }
    return;
  }
  const nimButton=event.target.closest('button[data-nim-local]');
  if(nimButton){
    if(!window.confirm('Esto enviará fotogramas de los HIVE TIPs observados a NVIDIA NIM y puede consumir cuota. ¿Continuar?'))return;
    nimButton.disabled=true;
    try {
      const result=await api('/api/streams/reports/'+encodeURIComponent(nimButton.dataset.nimLocal)+'/review-local-with-nim',{method:'POST'});
      $('#liveMsg').textContent='Revisión NVIDIA: '+(result.reviews?.length||0)+' sugerencias guardadas. Revisar informe antes de aceptar.';
    }catch(err){$('#liveMsg').textContent=err.message}
    finally{nimButton.disabled=false}
    return;
  }
  const localButton=event.target.closest('button[data-local]');
  if(localButton){
    localButton.disabled=true;
    try {
      const result=await api('/api/streams/reports/'+encodeURIComponent(localButton.dataset.local)+'/local-vision',{method:'POST'});
      $('#liveMsg').textContent=result.status==='CALIBRATION_REQUIRED'
        ? 'Calibra el HIVE en config/local_vision.json para detectar TIPs localmente.'
        : 'Visión local: '+result.events.length+' transiciones observadas; revisar antes de atribuir equipos.';
      await pollStream();
    }catch(err){$('#liveMsg').textContent=err.message}
    finally{localButton.disabled=false}
    return;
  }
  const button=event.target.closest('button[data-retry]');
  if(!button)return;
  button.disabled=true;
  try {
    await api('/api/streams/reports/'+encodeURIComponent(button.dataset.retry)+'/retry',{method:'POST'});
    await pollStream();
  } catch(err) {
    $('#liveMsg').textContent=err.message;
    button.disabled=false;
  }
};
async function pollStream(){
  try {
    const params = new URLSearchParams({
      all_reports: String(showAllReports || webMode || localWebMode),
      local_web_only: String(localWebMode),
    });
    const [s,reports]=await Promise.all([api('/api/streams/status'),api('/api/streams/reports?'+params)]);
    $('#streamState').textContent=({RECORDING:'Grabando',LISTENING:'Escuchando',IN_MATCH:'Grabando partido'})[s.status]||'Sin captura';
    $('#processText').textContent=s.output?'Último archivo: '+s.output:'Esperando un partido…';
    $('#streamLog').textContent=(s.logs||[]).map(x=>'['+x.time+'] '+x.message).join('\n')||'Sin eventos todavía.';
    const img=$('#streamFrame');
    if(s.preview_ready){img.hidden=false;img.src='/api/streams/frame?ts='+Date.now()}else{img.hidden=true}
    if(webMode) renderGemini(s,reports);
    if(localWebMode) renderGeminiLocal(s,reports);
    const labels={QUEUED:'En cola',ANALYZING:'Analizando',NEEDS_REVIEW:'Para revisión',INCOMPLETE:'Incompleto',WAITING_RETRY:'En espera',AI_FAILED:'Error de IA',LOCAL_TEST:'Prueba local'};
    const expanded = new Set([...reportList.querySelectorAll('details[open]')].map(detail=>detail.dataset.report));
    const cards = reports.filter(r=>!r.webJob).map(r=>{
      const progress=r.localVision?.progress||{};
      const ratio=typeof progress.second==='number'&&typeof progress.duration==='number'&&progress.duration>0
        ?Math.min(100,Math.max(0,progress.second/progress.duration*100)):0;
      const stage=esc(r.stage||'Esperando análisis');
      return '<article class="match-window">'+
        '<div class="match-window-top"><strong>'+esc(r.matchNumber!=null?'Partido '+r.matchNumber:'Partido por identificar')+
        '</strong><span class="match-state '+(r.status==='ANALYZING'?'active':'')+'">'+esc(labels[r.status]||r.status)+'</span></div>'+
        '<p class="match-window-id">'+esc(r.id)+'</p>'+
        '<p class="match-window-stage">'+stage+'</p>'+
        '<div class="mini-progress"><div style="width:'+ratio.toFixed(1)+'%"></div></div>'+
        '<p class="muted match-window-meta">'+(progress.state==='RUNNING'?'OpenCV · '+esc(Math.floor(progress.second||0))+' s de '+esc(Math.ceil(progress.duration||0))+' s':
            r.localVision?.status==='CALIBRATION_REQUIRED'?'OpenCV: calibración pendiente':
            'HIVE observados: '+esc(r.localVision?.tipCount??'—')+' · NVIDIA: '+esc(r.localNimReview||'pendiente'))+'</p>'+
        '<div class="match-window-actions">'+
          '<button type="button" class="monitor-open" data-open-match="'+esc(r.id)+'">Abrir ventana</button>'+
          '<a class="monitor-json" href="/api/streams/reports/'+encodeURIComponent(r.id)+'" target="_blank" rel="noopener">JSON</a>'+
          (!webMode&&!r.nextRetryAt&&['AI_FAILED','LOCAL_TEST','NEEDS_REVIEW','INCOMPLETE'].includes(r.status)
            ?'<button type="button" data-retry="'+esc(r.id)+'">Reanalizar</button>':'')+
          (webMode?'':'<button type="button" data-local="'+esc(r.id)+'">Visión local</button>')+
          (!webMode&&r.localVision?.tipCount>0?'<button type="button" data-nim-local="'+esc(r.id)+'">Revisar TIPs con NIM</button>':'')+
        '</div>'+
        (r.pendingFields?.length?'<details data-report="'+esc(r.id)+'"'+(expanded.has(r.id)?' open':'')+
          '><summary>'+r.pendingFields.length+' campos pendientes</summary><ul>'+
          r.pendingFields.map(field=>'<li>'+esc(field)+'</li>').join('')+'</ul></details>':'')+
        '</article>';
    });
    const liveCard=s.status==='IN_MATCH'?'<article class="match-window active-live">'+
      '<div class="match-window-top"><strong>Partido en captura</strong><span class="match-state active">EN DIRECTO</span></div>'+
      '<p class="muted">Esperando el cierre del partido para generar el clip y abrir su ventana individual. '+
      'La vista previa en vivo sigue arriba.</p></article>':'';
    reportList.hidden=(webMode||localWebMode)&&!cards.length;
    reportList.innerHTML='<section class="section-block"><div class="section-head">'+
      '<div><span class="step">3</span><h2>Ventanas por partido</h2></div>'+
      '<button type="button" class="secondary" data-toggle-history>'+esc(showAllReports?'Mostrar recientes':'Ver historial completo')+'</button></div>'+
      '<p class="muted">Cada partido conserva su propia ventana con video, fotogramas procesados, avance real y evidencias. '+
      'Las ventanas aparecen cuando termina el recorte.</p>'+
      '<div class="match-window-grid">'+liveCard+cards.join('')+
      (!reports.length?'<p class="muted">Aún no hay partidos recortados.</p>':'')+'</div></section>';
  } catch(err){$('#streamLog').textContent='Error consultando el proceso: '+err.message}
}
$('#match').onsubmit=async e=>{e.preventDefault();const f=new FormData(e.target);const body=Object.fromEntries(f);for(const k of ['red_1','red_2','blue_1','blue_2'])body[k]=body[k]?Number(body[k]):null;try{await api('/api/matches',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});e.target.reset();refresh()}catch(err){alert(err.message)}};
$('#export').onclick=async()=>{const r=await api('/api/exports',{method:'POST'});alert('Exportado '+r.matches+' matches y '+r.observations+' observaciones')};refresh().catch(e=>{$('#health').textContent='Backend no disponible';$('#health').style.color='var(--warn)'});pollStream();setInterval(pollStream,5000);
