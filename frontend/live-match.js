async function update(){
  try{
    const response=await fetch('/api/vision/live',{cache:'no-store'});
    if(!response.ok)throw Error('HTTP '+response.status);
    const data=await response.json();
    const set=(id,value)=>{document.getElementById(id).textContent=String(value??'—')};
    set('state',data.status||'—');
    set('detector',data.model_ready?(data.detector+' / '+data.provider):'Movimiento (no detecta robots)');
    set('ready',data.model_ready?'Pesos custom ONNX cargados':(data.model_reason||'Sin pesos'));
    set('second',data.match_second);
    set('frames',data.frames_processed);
    set('robots',data.model_ready?(data.robots_visible??'—'):'No disponible');
    set('latency',data.latency_ms==null?'—':data.latency_ms+' ms');
    set('drops',data.dropped_segments);
    set('cuts',data.scene_cuts);
    set('ids',(data.detections||[]).map(d=>d.track_id).join(', ')||'—');
    const active=data.active&&data.frames_processed>0;
    const image=document.getElementById('frame');
    image.hidden=!active;
    document.getElementById('placeholder').hidden=active;
    if(active)image.src='/api/vision/frame?refresh='+Date.now();
    set('hint',active?'Procesando fotogramas durante el partido':'Esperando nuevo segmento de un partido en curso');
  }catch(error){document.getElementById('hint').textContent='Error de conexión con Captura AI: '+error.message;}
}
update();setInterval(update,1300);