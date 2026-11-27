export let localWebMode = false;

const $ = selector => document.querySelector(selector);
const actionHeaders = {'X-Scouting-Action': 'gemini-web-local'};
const root = '/api/gemini-web-local';
let geminiWebUrl = 'https://gemini.google.com/app';

function element(tag, value, className) {
  const node = document.createElement(tag);
  node.textContent = value;
  if (className) node.className = className;
  return node;
}

function link(label, href) {
  const node = element('a', label, 'monitor-json');
  node.href = href;
  node.target = '_blank';
  node.rel = 'noopener noreferrer';
  return node;
}

function button(label, onClick) {
  const node = element('button', label, 'secondary');
  node.type = 'button';
  node.onclick = async () => {
    const feedback = $('#geminiLocalFeedback');
    node.disabled = true;
    try {
      feedback.textContent = (await onClick()) || '';
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      node.disabled = false;
    }
  };
  return node;
}

async function exchange(path, options) {
  const response = await fetch(root + path, options);
  if (!response.ok) {
    const error = await response.json();
    throw new Error(error.detail || 'Error consultando la cola');
  }
  return response;
}

export function enqueueLocalVideo(form, onProgress = () => {}) {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open('POST', root + '/enqueue-clip');
    for (const [name, value] of Object.entries(actionHeaders)) request.setRequestHeader(name, value);
    request.upload.onprogress = event => {
      if (event.lengthComputable) onProgress({loaded: event.loaded, total: event.total, done: false});
    };
    request.onload = () => {
      let body;
      try { body = JSON.parse(request.responseText); }
      catch { reject(new Error('El servidor devolvió una respuesta inválida.')); return; }
      if (request.status < 200 || request.status >= 300) {
        reject(new Error(body.detail || `Error al cargar el MP4 (HTTP ${request.status})`));
        return;
      }
      resolve(body);
    };
    request.upload.onload = () => onProgress({done: true});
    request.onerror = () => reject(new Error('Se perdió la conexión con Captura AI durante la carga.'));
    request.onabort = () => reject(new Error('Carga cancelada.'));
    request.timeout = 30 * 60 * 1000;
    request.ontimeout = () => reject(new Error('La carga superó 30 minutos. Comprueba el tamaño del archivo y vuelve a intentarlo.'));
    request.send(new FormData(form));
  });
}

export function initGeminiLocal(mode) {
  const enabled = mode.trim().toUpperCase() === 'GEMINI_WEB_LOCAL';
  if (!enabled || localWebMode) return;
  localWebMode = true;
  $('#geminiLocalPanel').hidden = false;
  $('#youtubeVideoCard').hidden = false;
  $('#heroDescription').textContent = 'Añade partidos MP4 locales y gestiona su análisis en Gemini Web.';
  $('#uploadButton').textContent = 'Añadir partido MP4 a la cola local';
  $('#upload input').accept = 'video/mp4,.mp4';
  exchange('/setup').then(response => response.json()).then(setup => {
    geminiWebUrl = setup.geminiWebUrl;
    $('#geminiLocalConnection').textContent =
      `Límite de trabajos activos: ${setup.maxInflight} · Sondeo cada ${setup.pollSeconds}s · Timeout ${setup.timeoutSeconds}s`;
    $('#geminiLocalQueueState').textContent = 'Listo para recibir MP4 locales';
  }).catch(error => {
    $('#geminiLocalConnection').textContent = error.message;
  });
}

$('#youtubeVideo').onsubmit = async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const submit = form.querySelector('button');
  const feedback = $('#youtubeVideoMsg');
  const params = new URLSearchParams();
  for (const [name, value] of new FormData(form)) {
    if (value !== '') params.set(name, value);
  }
  submit.disabled = true;
  feedback.textContent = 'Programando la descarga…';
  try {
    const response = await exchange('/enqueue-youtube?' + params, {method: 'POST', headers: actionHeaders});
    const {id} = await response.json();
    feedback.textContent = 'Descarga en cola. Consulta el progreso de ' + id + ' en la cola local.';
  } catch (error) {
    feedback.textContent = error.message;
  } finally {
    submit.disabled = false;
  }
};

function openResult(id) {
  const dialog = $('#geminiLocalResultDialog');
  $('#geminiLocalResultForm').dataset.match = id;
  $('#geminiLocalJson').value = '';
  $('#geminiLocalResultError').textContent = '';
  dialog.showModal();
}

$('#closeGeminiLocalResult').onclick = () => $('#geminiLocalResultDialog').close();
$('#geminiLocalResultForm').onsubmit = async event => {
  event.preventDefault();
  const submit = event.submitter;
  submit.disabled = true;
  try {
    await exchange('/' + event.target.dataset.match + '/result', {
      method: 'POST', headers: actionHeaders, body: $('#geminiLocalJson').value,
    });
    $('#geminiLocalResultDialog').close();
    $('#geminiLocalFeedback').textContent = 'Resultado recibido. La cola validará el JSON.';
  } catch (error) {
    $('#geminiLocalResultError').textContent = error.message;
  } finally {
    submit.disabled = false;
  }
};

function renderJob(report) {
  const job = report.webJob;
  const card = element('article', '', 'match-window');
  const name = report.matchNumber ? 'Partido ' + report.matchNumber : report.id;
  const title = element('h3', '');
  if (report.sourceUrl) title.append(link(name, report.sourceUrl));
  else title.textContent = name;
  card.append(title);
  if (report.sourceName) card.append(element('p', report.sourceName, 'muted'));
  card.append(element('p', report.stage));
  const times = job.timestamps || {};
  const end = ['VALIDATED', 'INVALID', 'EXPIRED'].includes(job.state) ? times[job.state] : Date.now() / 1000;
  const since = times.AGENT_WORKING || times.READY || times.AWAITING_USER || times.WAITING || job.created;
  const seconds = Math.max(0, Math.round(end - since));
  const timing = times.AGENT_WORKING ? 'Desde que Hermes tomó el MP4' : times.READY ? 'Desde MP4 listo' : times.AWAITING_USER ? 'Desde instrucciones copiadas' : 'Tiempo en cola';
  card.append(element('p', timing + ' · Intentos ' + job.attempts, 'muted'));
  if (job.error) card.append(element('p', job.error, 'gemini-error'));
  if (job.retry_at) {
    card.append(element('p', 'Próximo reintento ' + new Date(job.retry_at * 1000).toLocaleTimeString(), 'muted'));
  }

  const actions = element('div', '', 'match-window-actions');
  if (report.videoAvailable) {
    actions.append(link('Ver MP4', '/api/streams/reports/' + report.id + '/video'));
  }
  if (job.state === 'VALIDATED') {
    actions.append(link('Ver informe de scouting', '/api/streams/reports/' + report.id));
  } else if (['READY', 'AWAITING_USER', 'WAITING', 'INVALID', 'EXPIRED'].includes(job.state)) {
    actions.append(link('Abrir Gemini Web', geminiWebUrl));
    actions.append(button('Copiar instrucciones', async () => {
      const response = await exchange('/' + report.id + '/prompt');
      await navigator.clipboard.writeText(await response.text());
      return 'Instrucciones copiadas. Adjunta el MP4 en Gemini Web.';
    }));
    actions.append(button('Marcar como "Adjuntado en Gemini"', async () => {
      await exchange('/' + report.id + '/awaiting-user', {method: 'POST', headers: actionHeaders});
      return 'Marcado: esperando que envíes el prompt en Gemini Web.';
    }));
    actions.append(button('Marcar "Enviado a Gemini"', async () => {
      await exchange('/' + report.id + '/submitted', {method: 'POST', headers: actionHeaders});
      return 'Envío a Gemini registrado. Inicio del plazo de espera.';
    }));
    actions.append(button('Pegar resultado', () => openResult(report.id)));
  }
  if (['DOWNLOAD_FAILED', 'INVALID', 'EXPIRED', 'READY', 'AWAITING_USER'].includes(job.state)) {
    actions.append(button('Reintentar', async () => {
      await exchange('/' + report.id + '/retry', {method: 'POST', headers: actionHeaders});
      return 'Reintento programado.';
    }));
  }
  card.append(actions);
  return card;
}

export function renderGeminiLocal(stream, reports) {
  const list = $('#geminiLocalJobs');
  const cards = reports.filter(report => report.webJob).map(renderJob);
  if (stream.status === 'IN_MATCH') {
    cards.unshift(element('article', 'Partido en grabación', 'match-window active-live'));
  }
  if (!cards.length) cards.push(element('p', 'La cola local está vacía. Añade un MP4 para empezar.', 'muted'));
  list.replaceChildren(...cards);
}
