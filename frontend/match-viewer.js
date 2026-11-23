/* Monitor de partido: sin peticiones de IA, solo consulta el backend local. */
const $ = (selector) => document.querySelector(selector);
const escapeHtml = (value) => String(value ?? '').replace(/[&<>"']/g,
  char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const id = new URLSearchParams(location.search).get('match') ?? '';
const valid = /^partido_[a-f0-9]{12}$/.test(id);
const base = '/api/streams/reports/' + encodeURIComponent(id);
let lastFrameKey = '';
let clipLoaded = false;
let followProgress = true;
let lastEventMarkup = '';
let busy = false;

function formatSeconds(value) {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) return '—';
  const minutes = Math.floor(value / 60);
  return String(minutes).padStart(2, '0') + ':' + String(Math.floor(value % 60)).padStart(2, '0');
}
function countHives(obj) {
  if (!obj) return null;
  return ['red','blue'].reduce((total, side) => {
    const value = obj[side];
    if (!value || typeof value !== 'object') return total;
    return total + Object.values(value).reduce((sum, n) => sum + (typeof n === 'number' ? n : 0), 0);
  }, 0);
}
function showError(message) {
  $('#monitor-error').textContent = message;
  $('#monitor-error').hidden = false;
  $('#connection').textContent = 'Sin conexión';
}
function clearError() {
  $('#monitor-error').hidden = true;
  $('#connection').textContent = 'Actualizando';
}
function renderFrame(second) {
  const key = second === null ? '0' : String(second.toFixed(1));
  if (key === lastFrameKey) return;
  lastFrameKey = key;
  $('#local-frame').src = base + '/processed-frame?at=' + encodeURIComponent(key) + '&refresh=' + Date.now();
  $('#local-frame').hidden = false;
  $('#local-placeholder').hidden = true;
}
function seek(second) {
  if (!Number.isFinite(second) || second < 0) return;
  followProgress = false;
  $('#resume-follow').hidden = false;
  renderFrame(second);
  const player = $('#match-video');
  if (clipLoaded) player.currentTime = second;
}

function render(m) {
  clearError();
  document.title = 'TK · ' + (m.matchNumber ?? m.id) + ' · Monitor';
  $('#match-title').textContent = m.matchNumber != null ? 'Partido ' + m.matchNumber : 'Partido en identificación';
  $('#match-subtitle').textContent = m.id + ' · recorte individual de la transmisión';
  $('#match-status').textContent = m.status === 'ANALYZING' ? 'Analizando' :
    ({QUEUED:'En cola',NEEDS_REVIEW:'Para revisión',INCOMPLETE:'Incompleto',
      WAITING_RETRY:'Reintento pendiente',AI_FAILED:'Error de IA',LOCAL_TEST:'Prueba local',RECORDED:'Video grabado'})[m.status] ?? m.status;
  $('#analysis-stage').textContent = m.stage || 'Esperando procesamiento';
  $('#last-updated').textContent = m.updatedAt
    ? 'Reporte actualizado: ' + new Date(m.updatedAt).toLocaleTimeString('es-MX') : 'Sin actualización registrada';
  $('#analysis-steps').innerHTML = (m.steps || []).map(step =>
    '<li class="' + escapeHtml(step.status) + '"><span class="step-dot"></span>' +
    '<span>' + escapeHtml(step.label) + '</span><span class="muted">' +
    escapeHtml(({active:'Procesando',done:'Terminado',attention:'Revisar',pending:'Pendiente'})[step.status] || '') +
    '</span></li>').join('');
  const local = m.localVision || {};
  const progress = local.progress || {};
  const localLabel = ({
    CALIBRATION_REQUIRED:'Falta calibrar las dos posiciones del HIVE',
    OBSERVATIONS_READY:'Recorrido local completado · revisar TIPs',
    NEEDS_REVIEW:'Calibración parcial · requiere revisión',
    FAILED:'Falló la lectura OpenCV',
    NOT_RUN:'Todavía no iniciado',
  })[local.status] || local.status;
  $('#local-stage').textContent = progress.state === 'RUNNING'
    ? 'Leyendo fotogramas reales…' : localLabel;
  const fraction = typeof progress.duration === 'number' && progress.duration > 0 &&
    typeof progress.second === 'number' ? Math.max(0, Math.min(100, 100*progress.second/progress.duration)) : 0;
  $('#local-meter-fill').style.width = fraction + '%';
  $('#sampled-counter').textContent = 'Fotogramas visitados: ' + (progress.sampledFrames ?? local.sampledFrames ?? '—');
  $('#time-counter').textContent = 'Clip leído: ' + formatSeconds(progress.second) +
    (typeof progress.duration === 'number' ? ' / ' + formatSeconds(progress.duration) : '');
  const tips = countHives(local.hiveCounts);
  $('#hive-counter').textContent = 'TIPs observados: ' + (tips == null ? 'sin calibrar' : tips);
  $('#camera-counter').textContent = 'Cortes de cámara: ' + (local.sceneCuts ?? '—');

  if (m.videoAvailable && !clipLoaded) {
    const video = $('#match-video');
    video.src = base + '/video';
    video.hidden = false;
    $('#video-placeholder').hidden = true;
    $('#video-stage').textContent = 'Clip disponible';
    clipLoaded = true;
  }
  if (m.videoAvailable && followProgress && typeof progress.second === 'number') {
    renderFrame(Math.max(0, progress.second));
  } else if (m.videoAvailable && !lastFrameKey) {
    renderFrame(0);
  }
  if (local.status === 'CALIBRATION_REQUIRED') {
    $('#local-placeholder').textContent =
      'Video disponible, pero no se han configurado plantillas A/B para el HIVE.';
  }

  for (const side of ['red','blue']) {
    const members = m.teams?.[side] ?? [];
    $('#' + side + '-teams').textContent = members.length ? members.join(' + ') : 'Equipos no identificados';
    const score = m.scores?.[side] ?? {};
    $('#' + side + '-score').textContent = score.value ?? '—';
    $('#' + side + '-score-source').textContent = score.source === 'official'
      ? 'Resultado oficial' : score.source === 'unknown' ? 'Sin resultado' : 'Estimación IA · verificar';
  }
  $('#nim-status').textContent = 'Revisión general NVIDIA: ' + (m.nvidiaReview?.status ?? 'Pendiente');
  $('#nim-local-status').textContent = 'Revisión HIVE NIM: ' + (m.nvidiaReview?.localEventReviewStatus ?? 'Pendiente');

  const events = [
    ...(local.events || []).map(e => ({...e, kind:'opencv'})),
    ...(m.nvidiaReview?.events || []).map(e => ({...e, kind:'nim'})),
  ].sort((a,b) => (a.second ?? 0) - (b.second ?? 0));
  const markup = events.length ? events.slice(-60).map(event => {
    const ts = typeof event.second === 'number' && Number.isFinite(event.second) ? event.second : 0;
    const label = event.kind === 'opencv' ? 'HIVE TIP observado' : 'Revisión NVIDIA: ' + (event.verdict ?? 'dudoso');
    const side = event.alliance === 'red' ? 'Roja' : event.alliance === 'blue' ? 'Azul' : 'Sin alianza';
    const team = event.kind === 'nim' && event.suggested_team_number ? ' · equipo sugerido ' +
      event.suggested_team_number : ' · sin atribución individual';
    const conf = typeof event.confidence === 'number' ? ' · similitud/confianza ' +
      Math.round(event.confidence*100) + '%' : '';
    return '<button type="button" class="event-row" data-seek="' + ts.toFixed(2) + '">' +
      '<span class="event-time">' + formatSeconds(ts) + '</span><span class="event-detail"><b>' +
      escapeHtml(label) + '</b><small>' + escapeHtml(side + team + conf) +
      '</small></span><span class="event-tag">REVISAR</span></button>';
  }).join('') : '<p class="muted">Aún no hay eventos registrados en este recorte. Un vacío no equivale a cero jugadas.</p>';
  if (markup !== lastEventMarkup) {
    $('#events').innerHTML = markup;
    lastEventMarkup = markup;
  }
  $('#phase-windows').innerHTML = (m.phaseWindows || []).slice(-24).map(row =>
    '<span class="phase-chip ' + (row.status === 'error' ? 'error' : '') + '">' +
    escapeHtml(row.phase) + ' · ' + formatSeconds(row.start) + '–' + formatSeconds(row.end) +
    (row.status === 'error' ? ' · error' : ' · revisado') + '</span>').join('') ||
    '<span class="muted">Aún no hay pasadas guardadas.</span>';
  const pending = m.pendingFields || [];
  $('#pending-title').textContent = 'Campos pendientes: ' + pending.length;
  $('#pending-fields').innerHTML = pending.length ? pending.slice(0,80).map(value =>
    '<li>' + escapeHtml(value) + '</li>').join('') : '<li>Sin lista de pendientes guardada.</li>';
}
async function poll() {
  if (busy || document.hidden || !valid) return;
  busy = true;
  try {
    const response = await fetch(base + '/monitor', {cache:'no-store'});
    if (!response.ok) throw new Error('Estado HTTP ' + response.status);
    render(await response.json());
  } catch (error) {
    showError('No se pudo consultar el partido: ' + error.message +
      '. El monitor reintentará automáticamente.');
  } finally {
    busy = false;
  }
}
if (!valid) {
  showError('Falta un identificador de partido válido en la URL. Ábrelo desde el centro de captura.');
} else {
  $('#report-link').href = base;
  $('#events').addEventListener('click', e => {
    const button = e.target.closest('[data-seek]');
    if (button) seek(Number(button.dataset.seek));
  });
  $('#resume-follow').addEventListener('click', () => {
    followProgress = true;
    lastFrameKey = '';
    $('#resume-follow').hidden = true;
    poll();
  });
  poll();
  setInterval(poll, 1700);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); });
}
