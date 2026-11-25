export let webMode = false;

const $ = selector => document.querySelector(selector);
const actionHeaders = {'X-Scouting-Action': 'gemini-web'};
const root = '/api/gemini-web';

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
    const feedback = $('#geminiFeedback');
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

export async function enqueueVideo(form) {
  const response = await exchange('/enqueue-clip', {
    method: 'POST', headers: actionHeaders, body: new FormData(form),
  });
  return response.json();
}

export function initGemini(mode) {
  const enabled = mode.trim().toUpperCase() === 'GEMINI_WEB_DRIVE';
  if (!enabled || webMode) return;
  webMode = true;
  $('#geminiPanel').hidden = false;
  $('#heroDescription').textContent = 'Graba partidos y consulta su subida, envío y resultado en Gemini Web.';
  $('#uploadButton').textContent = 'Añadir partido MP4 a la cola';
  $('#upload input').accept = 'video/mp4,.mp4';
  exchange('/setup').then(response => response.json()).then(setup => {
    const ready = setup.driveFolder && setup.oauthToken && setup.recipient;
    $('#geminiConnection').textContent = ready
      ? (setup.gmailMonitor
        ? 'Se enviarán instrucciones para el monitor de Gmail. Comprueba que la Tarea se ejecute en Gemini.'
        : 'El aviso llega por Gmail. Adjunta el MP4 en el chat de Gemini Web.')
      : 'Falta autorizar Gmail y Drive. La grabación y la cola siguen disponibles.';
    $('#geminiQueueState').textContent = setup.maxInflight + ' trabajos activos como máximo · experimental';
  }).catch(error => {
    $('#geminiConnection').textContent = error.message;
  });
}

function openResult(id) {
  const dialog = $('#geminiResultDialog');
  $('#geminiResultForm').dataset.match = id;
  $('#geminiJson').value = '';
  $('#geminiResultError').textContent = '';
  dialog.showModal();
}

$('#closeGeminiResult').onclick = () => $('#geminiResultDialog').close();
$('#geminiResultForm').onsubmit = async event => {
  event.preventDefault();
  const submit = event.submitter;
  submit.disabled = true;
  try {
    await exchange('/' + event.target.dataset.match + '/result', {
      method: 'POST', headers: actionHeaders, body: $('#geminiJson').value,
    });
    $('#geminiResultDialog').close();
    $('#geminiFeedback').textContent = 'Resultado recibido. La cola validará el JSON.';
  } catch (error) {
    $('#geminiResultError').textContent = error.message;
  } finally {
    submit.disabled = false;
  }
};

function renderJob(report) {
  const job = report.webJob;
  const card = element('article', '', 'match-window');
  const name = report.matchNumber ? 'Partido ' + report.matchNumber : report.id;
  card.append(element('h3', name), element('p', report.stage));
  const times = job.timestamps || {};
  const end = ['VALIDATED', 'INVALID', 'EXPIRED'].includes(job.state) ? times[job.state] : Date.now() / 1000;
  const since = times.WAITING || times.AWAITING_TASK || job.created;
  const seconds = Math.max(0, Math.round(end - since));
  const timing = (times.WAITING ? 'Desde el envío a Gemini' : times.AWAITING_TASK ? 'Desde el aviso al monitor' : 'Tiempo en cola') + ' · ' + seconds + ' s';
  card.append(element('p', timing + ' · Intentos de conexión ' + job.attempts, 'muted'));
  if (job.error) card.append(element('p', job.error, 'gemini-error'));
  if (job.retry_at) {
    card.append(element('p', 'Próximo reintento ' + new Date(job.retry_at * 1000).toLocaleTimeString(), 'muted'));
  }

  const actions = element('div', '', 'match-window-actions');
  if (job.drive_url) actions.append(link('MP4 en Drive', job.drive_url));
  if (job.state === 'VALIDATED') {
    actions.append(link('Ver informe de scouting', '/api/streams/reports/' + report.id));
  } else if (['READY', 'AWAITING_TASK', 'WAITING', 'INVALID', 'EXPIRED', 'NOTIFY_UNCERTAIN'].includes(job.state)) {
    actions.append(link('Abrir Gemini Web', 'https://gemini.google.com/app'));
    actions.append(button('Copiar instrucciones', async () => {
      const response = await exchange('/' + report.id + '/prompt');
      await navigator.clipboard.writeText(await response.text());
      return 'Instrucciones copiadas. Adjunta el MP4 en Gemini Web.';
    }));
    actions.append(button('Pegar resultado', () => openResult(report.id)));
    if (job.state !== 'WAITING') {
      actions.append(button('Marcar enviado a Gemini', async () => {
        await exchange('/' + report.id + '/submitted', {method: 'POST', headers: actionHeaders});
        return 'Envío a Gemini registrado.';
      }));
    }
    if (job.state === 'NOTIFY_UNCERTAIN') {
      actions.append(button('Reenviar aviso', async () => {
        if (!window.confirm('El aviso anterior pudo haberse enviado. ¿Reenviarlo?')) return;
        await exchange('/' + report.id + '/retry-notice', {method: 'POST', headers: actionHeaders});
        return 'Aviso programado para reenvío.';
      }));
    }
  }
  card.append(actions);
  return card;
}

export function renderGemini(stream, reports) {
  const list = $('#geminiJobs');
  const cards = reports.filter(report => report.webJob).map(renderJob);
  if (stream.status === 'IN_MATCH') {
    cards.unshift(element('article', 'Partido en grabación', 'match-window active-live'));
  }
  if (!cards.length) cards.push(element('p', 'La cola está vacía.', 'muted'));
  list.replaceChildren(...cards);
}
