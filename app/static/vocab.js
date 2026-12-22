nav('vocab');
const $ = (id) => document.getElementById(id);
const TZ = -new Date().getTimezoneOffset();
let offset = 0, lastDay = null, days = {}, current = '';

function fmtStats(stats) {
  return Object.entries(stats).map(([type, s]) =>
    `${TYPE_ZH[type]}：` + Object.entries(s).map(([st, n]) => `${STATE_ZH[st]} ${n}`).join('，')).join('　｜　') || '词库是空的';
}

function localDate(iso) {
  const d = new Date(iso);
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

function dayLabel(day) {
  const [y, m, d] = day.split('-').map(Number);
  const today = localDate(new Date().toISOString());
  const prefix = day === today ? '今天 · ' : '';
  return `${prefix}${y === new Date().getFullYear() ? '' : y + '年'}${m}月${d}日`;
}

// ---------- look up / add ----------

async function lookup(text) {
  text = (text ?? $('w').value).trim();
  if (!text) return;
  current = text;
  $('w').value = text;
  $('result').replaceChildren(el('p', { class: 'hint' }, '查找中…'));
  const r = await api('/api/lookup?' + new URLSearchParams({ q: text }));
  $('result').replaceChildren(r.entry ? existingView(r) : addForm(r));
}

function refresh() { lookup(current); load(); }

function dictLine(r) {
  if (!r.in_dict) return el('p', { class: 'hint' }, '词典里查不到这个词，也可以照样添加。');
  return el('p', { class: 'dict' }, r.dict.phonetic ? `/${r.dict.phonetic}/ ` : '', r.dict.translation);
}

function field(label, input) {
  return el('label', { class: 'field' }, el('span', {}, label), input);
}

function addForm(r) {
  const prefill = r.dict.translation || '';
  const lemma = el('input', { value: r.lemma });
  const meaning = el('textarea', { rows: 2 }); meaning.value = prefill;
  const note = el('input', { placeholder: '词根、联想、用法…（可选）' });
  const sentence = el('textarea', { rows: 2, placeholder: '在哪儿看到/听到的句子（可选）' });
  const translation = el('input', { placeholder: '例句的中文翻译（可选）' });
  const status = el('span', { class: 'hint' });
  const submit = el('button', { class: 'primary', onclick: async () => {
    let m = meaning.value.trim();
    // Untouched dictionary text + an example sentence: leave it to the AI step to write the meaning in context.
    if (sentence.value.trim() && m === prefill.trim()) m = '';
    submit.disabled = true;
    try {
      const res = await api('/api/manual', { method: 'POST', body: {
        text: lemma.value, meaning: m, note: note.value, sentence: sentence.value, translation: translation.value } });
      current = res.lemma;
      $('result').replaceChildren(el('p', { class: 'ok' }, `已加入「${res.entry.display}」，开始复习。`), existingView(res));
      load();
    } finally { submit.disabled = false; }
  } }, '加入生词并开始复习');
  // The AI only fills the form: the user checks it and then adds it with the button above.
  const fill = el('button', { onclick: async () => {
    fill.disabled = submit.disabled = true;
    status.textContent = 'AI 补全中…';
    try {
      const d = await api('/api/manual/draft', { method: 'POST', body: { text: lemma.value, sentence: sentence.value } });
      lemma.value = d.text;
      meaning.value = d.meaning;
      if (d.note) note.value = d.note;
      if (d.translation) translation.value = d.translation;
      status.textContent = '已填好，请检查、修改后再加入。';
    } catch (e) {
      status.textContent = '';
    } finally { fill.disabled = submit.disabled = false; }
  } }, 'AI 补全');
  return el('div', {},
    el('p', {}, `词库里还没有「${r.lemma}」。`),
    dictLine(r),
    el('div', { class: 'form' },
      field(r.kind === 'word' ? '单词' : '短语', lemma),
      field('释义', meaning),
      field('笔记', note),
      field('例句', sentence),
      field('例句翻译', translation)),
    el('p', { class: 'hint' }, '可以自己填，也可以先填好例句再点“AI 补全”（按例句语境写释义和翻译），检查后再加入。'
      + '都不填的话，释义会在下次给文章生成讲解时补上。'),
    el('div', { class: 'row' }, submit, fill, status));
}

function existingView(r) {
  const e = r.entry;
  return el('div', {},
    el('p', {}, `词库里已经有「${e.display}」：`),
    dictLine(r),
    entryBlock(e, true),
    e.type === 'word' ? subList('短语', e.phrases, phraseAdder(e)) : null,
    e.type === 'word' && e.senses.length ? subList('其他义项', e.senses) : null);
}

function subList(title, items, adder) {
  return el('div', { class: 'sub' }, el('h3', {}, `${title}（${items.length}）`),
    items.map((x) => entryBlock(x, false)), adder || null);
}

function entryBlock(e, main) {
  const sel = el('select', { onchange: async () => {
    await api(`/api/entries/${e.id}/state`, { method: 'POST', body: { state: sel.value } });
    refresh();
  } }, ...Object.keys(STATE_ZH).map((s) => el('option', { value: s, selected: s === e.state }, STATE_ZH[s])));
  const meaning = el('input', { value: e.meaning, placeholder: '（空：下次生成讲解时补）', class: 'grow' });
  const note = el('input', { value: e.note, placeholder: '笔记', class: 'grow' });
  const save = el('button', { onclick: async () => {
    await api(`/api/entries/${e.id}/meaning`, { method: 'POST', body: { meaning: meaning.value, note: note.value } });
    save.textContent = '已保存'; setTimeout(() => { save.textContent = '保存'; }, 1200);
    load();
  } }, '保存');
  const relearn = e.state !== 'learning' && e.type !== 'sense' ? el('button', { onclick: async () => {
    await api('/api/manual', { method: 'POST', body: { text: e.text } });
    refresh();
  } }, '重新加入复习（归到今天）') : null;
  const del = el('button', { onclick: async () => {
    if (!confirm(`删除「${e.display}」及其例句和复习记录？`)) return;
    await api(`/api/entries/${e.id}`, { method: 'DELETE' });
    main ? (current && lookup(current), load()) : refresh();
  } }, '删除');
  return el('div', { class: main ? 'entry main' : 'entry' },
    el('div', { class: 'head' },
      el('span', { class: main ? 'word big' : 'word' }, e.display),
      el('span', { class: 'badge' }, TYPE_ZH[e.type]), sel,
      el('span', { class: 'hint' }, `添加于 ${localDate(e.created_at)}`), relearn),
    el('div', { class: 'row' }, meaning, note, save, del),
    sentences(e));
}

function sentences(e) {
  const box = el('div', { class: 'sentences' });
  for (const o of e.occurrences) {
    const s = el('textarea', { rows: 2 }); s.value = o.sentence;
    const t = el('input', { value: o.translation, placeholder: '中文翻译（可选）', class: 'grow' });
    const save = el('button', { onclick: async () => {
      await api(`/api/occurrences/${o.id}`, { method: 'POST', body: { sentence: s.value, translation: t.value } });
      save.textContent = '已保存'; setTimeout(() => { save.textContent = '保存'; }, 1200);
    } }, '保存');
    box.append(el('div', { class: 'occ' }, s,
      el('div', { class: 'row' }, t, el('span', { class: 'hint' }, `${o.source} · ${localDate(o.created_at)}`), save,
        el('button', { onclick: async () => {
          if (!confirm('删除这条例句？')) return;
          await api(`/api/occurrences/${o.id}`, { method: 'DELETE' });
          refresh();
        } }, '删除'))));
  }
  const ns = el('textarea', { rows: 2, placeholder: '添加一条例句' });
  const nt = el('input', { placeholder: '中文翻译（可选）', class: 'grow' });
  box.append(el('div', { class: 'occ new' }, ns, el('div', { class: 'row' }, nt, el('button', { onclick: async () => {
    if (!ns.value.trim()) return;
    await api(`/api/entries/${e.id}/sentences`, { method: 'POST', body: { sentence: ns.value, translation: nt.value } });
    refresh();
  } }, '添加例句'))));
  return el('details', { open: e.occurrences.length > 0 || null },
    el('summary', {}, `例句（${e.occurrences.length}）`), box);
}

function phraseAdder(e) {
  const t = el('input', { placeholder: '新短语，比如 take into account', class: 'grow' });
  const m = el('input', { placeholder: '释义（可选）', class: 'grow' });
  const s = el('input', { placeholder: '例句（可选）', class: 'grow' });
  return el('div', { class: 'row' }, t, m, s, el('button', { onclick: async () => {
    if (!t.value.trim()) return;
    await api(`/api/entries/${e.id}/phrases`, { method: 'POST', body: { text: t.value, meaning: m.value, sentence: s.value } });
    refresh();
  } }, '添加短语'));
}

// ---------- list ----------

function row(e) {
  const tr = el('tr', {},
    el('td', {}, el('button', { class: 'link', title: '在上面查看和编辑', onclick: () => {
      lookup(e.type === 'sense' ? e.display : e.text);
      window.scrollTo({ top: 0, behavior: 'smooth' });
    } }, e.display),
    e.example ? el('div', { class: 'ex' }, e.example) : null),
    el('td', {}, TYPE_ZH[e.type]),
    el('td', {}, el('span', { class: `badge st-${e.state}` }, STATE_ZH[e.state])),
    el('td', {}, e.meaning || el('span', { class: 'hint' }, e.state === 'known' ? '' : '待补充')),
    el('td', { class: 'hint' }, e.source));
  return tr;
}

function filters() {
  return { q: $('q').value.trim(), type: $('type').value, state: $('state').value,
           source: $('source').value, date_from: $('from').value, date_to: $('to').value, tz: TZ };
}

async function load(reset = true) {
  if (reset) { offset = 0; lastDay = null; $('list').innerHTML = ''; }
  const d = await api('/api/vocab?' + new URLSearchParams({ ...filters(), offset }));
  if (d.days) days = d.days;
  $('stats').textContent = fmtStats(d.stats);
  let tbody = $('list').lastElementChild?.querySelector('tbody');
  for (const e of d.items) {
    if (e.day !== lastDay) {
      lastDay = e.day;
      tbody = el('tbody');
      $('list').append(el('section', { class: 'day' },
        el('h2', {}, el('button', { class: 'link', title: '只看这一天', onclick: () => {
          $('from').value = e.day; $('to').value = e.day; load();
        } }, dayLabel(e.day)), el('span', { class: 'hint' }, ` · ${days[e.day] ?? ''} 个`)),
        el('table', {}, tbody)));
    }
    tbody.append(row(e));
  }
  if (reset && !d.items.length) $('list').append(el('p', { class: 'hint' }, '没有符合条件的词条。'));
  offset += d.items.length;
  $('more').hidden = d.items.length < 50;
}

async function loadSources() {
  const list = await api('/api/vocab/sources');
  $('source').append(...list.map((s) => el('option', { value: s }, s)));
}

let timer;
$('q').oninput = () => { clearTimeout(timer); timer = setTimeout(load, 250); };
for (const id of ['type', 'state', 'source', 'from', 'to']) $(id).onchange = () => load();
$('today').onclick = () => { const t = localDate(new Date().toISOString()); $('from').value = t; $('to').value = t; load(); };
$('clear').onclick = () => { for (const id of ['q', 'type', 'state', 'source', 'from', 'to']) $(id).value = ''; load(); };
$('more').onclick = () => load(false);
$('look').onclick = () => lookup();
$('w').onkeydown = (ev) => { if (ev.key === 'Enter') lookup(); };
loadSources();
load();
