nav('vocab');
const $ = (id) => document.getElementById(id);
let offset = 0;

function fmtStats(stats) {
  return Object.entries(stats).map(([type, s]) =>
    `${TYPE_ZH[type]}：` + Object.entries(s).map(([st, n]) => `${STATE_ZH[st]} ${n}`).join('，')).join('　｜　') || '词库是空的';
}

function row(e) {
  const sel = el('select', { onchange: () => api(`/api/entries/${e.id}/state`, { method: 'POST', body: { state: sel.value } }) },
    ...Object.keys(STATE_ZH).map((s) => el('option', { value: s, selected: s === e.state }, STATE_ZH[s])));
  const meaning = el('td', { title: '点击编辑', style: 'cursor:pointer', onclick: async () => {
    const m = prompt(`「${e.display}」的释义`, e.meaning);
    if (m === null) return;
    await api(`/api/entries/${e.id}/meaning`, { method: 'POST', body: { meaning: m, note: e.note } });
    e.meaning = m;
    meaning.textContent = m;
  } }, e.meaning);
  const tr = el('tr', {}, el('td', {}, e.display), el('td', {}, TYPE_ZH[e.type]), el('td', {}, sel), meaning,
    el('td', {}, el('button', { onclick: async () => {
      if (!confirm(`删除「${e.display}」？`)) return;
      await api(`/api/entries/${e.id}`, { method: 'DELETE' });
      tr.remove();
    } }, '删除')));
  return tr;
}

async function load(reset = true) {
  if (reset) { offset = 0; $('rows').innerHTML = ''; }
  const params = new URLSearchParams({ q: $('q').value.trim(), type: $('type').value, state: $('state').value, offset });
  const d = await api('/api/vocab?' + params);
  $('stats').textContent = fmtStats(d.stats);
  d.items.forEach((e) => $('rows').append(row(e)));
  offset += d.items.length;
  $('more').hidden = d.items.length < 50;
}

let timer;
$('q').oninput = () => { clearTimeout(timer); timer = setTimeout(load, 250); };
$('type').onchange = () => load();
$('state').onchange = () => load();
$('more').onclick = () => load(false);
load();
