nav('index');
const slug = new URLSearchParams(location.search).get('slug');
const main = document.getElementById('main');
const popup = document.getElementById('popup');
const phraseBtn = document.getElementById('phrase-btn');
const modal = document.getElementById('modal');
let tab = sessionStorage.getItem('tab:' + slug) || 'study';
let mode = '';
const PHRASE_KIND_ZH = { phrasal_verb: '短语动词', idiom: '习语', slang: '俚语', expression: '固定说法', collocation: '搭配' };

async function load() {
  const meta = await api(`/api/articles/${slug}`);
  document.getElementById('title').textContent = meta.title;
  document.title = meta.title;
  const tabs = document.getElementById('tabs');
  tabs.hidden = meta.stage !== 'study';
  tabs.querySelectorAll('button').forEach((b) => {
    b.classList.toggle('on', b.dataset.tab === tab);
    b.onclick = () => { tab = b.dataset.tab; sessionStorage.setItem('tab:' + slug, tab); load(); };
  });
  if (meta.stage === 'select') return renderSelect();
  if (meta.stage === 'needs_ocr' || meta.stage === 'needs_prep') return renderWaiting(meta.stage);
  if (meta.stage === 'study') return tab === 'read' ? renderRead() : renderStudy();
  main.textContent = '处理中…';
}

// ---------- select ----------
function figureNode(p) {
  const label = { figure: '图', table: '表格', formula: '公式' }[p.kind];
  return el('div', { class: 'figure', onclick: p.image ? () => showImage(p.image) : null },
    `[${label}]${p.image ? ' 点击查看' : ''}`);
}

async function renderSelect() {
  mode = 'select';
  const [c, d] = await Promise.all([api(`/api/articles/${slug}/candidates`), api(`/api/articles/${slug}/read`)]);
  const words = new Set(c.words.map((w) => w.lemma));
  const proper = new Set(c.proper.map((w) => w.lemma));
  const picked = new Set();
  main.innerHTML = '';
  const counter = el('b', {});
  const update = () => {
    counter.textContent = `已标 ${picked.size} 个`;
    main.querySelectorAll('.tok.cand').forEach((s) => s.classList.toggle('picked', picked.has(s.dataset.l)));
  };
  const submit = async () => {
    const selected = [...picked].filter((l) => words.has(l));
    const proper_selected = [...picked].filter((l) => proper.has(l));
    const rest = words.size + proper.size - picked.size;
    if (!confirm(`你标了 ${picked.size} 个生词。\n其余 ${rest} 个词会记为"会了"（人名、缩写等记为"忽略"），以后的文章里不会再问你。\n确定提交？`)) return;
    await api(`/api/articles/${slug}/selection`, { method: 'POST', body: { selected, proper_selected } });
    load();
  };
  const skip = async () => {
    if (!confirm('跳过选词：在 Claude Code 运行 /prep 后，AI 会从这篇文章里挑出你可能不认识的词并写好讲解，你在预习页逐个选"不会 / 我会"。\n这一步什么都不记录。确定跳过？')) return;
    await api(`/api/articles/${slug}/skip-selection`, { method: 'POST' });
    load();
  };
  const buttons = () => [
    el('button', { class: 'primary', onclick: submit }, '提交：我点的是生词，其余都会'),
    el('button', { onclick: skip }, '跳过选词，让 AI 挑'),
  ];
  main.append(el('div', { class: 'select-bar' },
    el('div', { class: 'select-help' },
      el('div', {}, el('b', {}, '方式一：自己点。'), '在原文里点你不认识的词（同一个词的各种形式一起标红，再点取消），然后点"提交"。',
        '没点的词都记为"会了"，词库会越来越准，以后的文章只会出现真正的新词。'),
      el('div', {}, el('b', {}, '方式二：让 AI 挑。'), '懒得点或怕漏，就点"跳过"。AI 会挑出你可能不认识的词，你在预习页逐个选"不会 / 我会"。')),
    counter, ...buttons()));
  for (const p of d.paragraphs) {
    if (['figure', 'table', 'formula'].includes(p.kind)) { main.append(figureNode(p)); continue; }
    const refs = d.refs_start !== null && p.id >= d.refs_start;
    const node = el(p.kind === 'heading' ? 'h2' : 'p', { class: `para ${p.kind}${refs ? ' refs' : ''}` });
    let pos = 0;
    for (const t of refs ? [] : (d.tokens[p.id] || [])) {
      if (!words.has(t.l) && !proper.has(t.l)) continue;
      if (t.s > pos) node.append(p.text.slice(pos, t.s));
      node.append(el('span', { class: 'tok cand', 'data-l': t.l, onclick: () => {
        picked.has(t.l) ? picked.delete(t.l) : picked.add(t.l);
        update();
      } }, p.text.slice(t.s, t.e)));
      pos = t.e;
    }
    if (pos < p.text.length) node.append(p.text.slice(pos));
    main.append(node);
  }
  main.append(el('p', { class: 'actions' }, ...buttons()));
  update();
}

function renderWaiting(stage) {
  main.innerHTML = '';
  main.append(el('div', { class: 'card' },
    el('p', {}, `请在 Claude Code 中运行 /prep（${stage === 'needs_ocr' ? '识别图片文字' : '生成生词讲解、短语和熟词僻义；如果你跳过了选词，AI 也会帮你挑出可能的生词'}）。`),
    el('button', { class: 'primary', onclick: load }, '完成了，刷新')));
}

// ---------- study ----------
async function renderStudy() {
  mode = 'study';
  const d = await api(`/api/articles/${slug}/study`);
  const showNote = localStorage.getItem('showNote') !== '0';
  main.innerHTML = '';
  const fresh = d.words.filter((w) => w.state === 'new');
  main.append(el('p', {},
    el('label', {}, el('input', { type: 'checkbox', checked: showNote, onchange: (e) => {
      localStorage.setItem('showNote', e.target.checked ? '1' : '0'); renderStudy();
    } }), ' 显示词根 / 记忆提示'),
    fresh.length ? el('button', { style: 'margin-left:12px', onclick: async () => {
      for (const w of fresh) await api(`/api/entries/${w.id}/study`, { method: 'POST' });
      renderStudy();
    } }, `全部标为学过（${fresh.length}）`) : null));
  main.append(el('h2', {}, d.auto ? `AI 挑出的可能生词（${d.words.length}）` : `生词（${d.words.length}）`));
  if (d.auto) main.append(el('p', { class: 'hint' }, '逐个看讲解：不认识点"不会，加入学习"（进入复习），认识点"我会"（记为会了）。没选的词不会记录。'));
  main.append(...d.words.map((w) => wordCard(w, showNote)));
  if (d.phrases.length) main.append(el('h2', {}, '短语候选'), ...d.phrases.map((p) => candCard('phrase', p, p.text, showNote)));
  if (d.senses.length) main.append(el('h2', {}, '熟词僻义候选'), ...d.senses.map((s) => candCard('sense', s, s.word, showNote)));
  main.append(el('p', {}, el('button', { class: 'primary', onclick: () => document.querySelector('[data-tab=read]').click() }, '去读原文 →')));
}

function exampleNode(text, marks) {
  const node = el('div', { class: 'ex' });
  let pos = 0;
  for (const [s, e] of [...(marks || [])].sort((a, b) => a[0] - b[0])) {
    if (s < pos) continue;
    node.append(text.slice(pos, s), el('mark', {}, text.slice(s, e)));
    pos = e;
  }
  node.append(text.slice(pos));
  return node;
}

async function suggest(lemma, know) {
  await api(`/api/articles/${slug}/suggested/${encodeURIComponent(lemma)}`, { method: 'POST', body: { know } });
  renderStudy();
}

function undoBtn(fn) {
  return el('button', { class: 'link', onclick: async () => { await fn(); renderStudy(); } }, '撤销');
}

function wordCard(w, showNote) {
  return el('div', { class: 'card' },
    el('div', { class: 'head' },
      el('b', { class: 'word' }, w.text),
      w.phonetic ? el('span', { class: 'phon' }, `/${w.phonetic}/`) : null,
      el('button', { onclick: () => speak(w.text) }, '🔊'),
      w.state === 'learning' && !w.decision ? el('span', { class: 'badge st-learning' }, '✓ 已学，进入复习') : null),
    el('div', { class: 'meaning' }, w.meaning || '（暂无讲解）'),
    w.example ? exampleNode(w.example, w.marks) : null,
    w.example_zh ? el('div', { class: 'ex-zh' }, w.example_zh) : null,
    showNote && w.note ? el('div', { class: 'note' }, w.note) : null,
    w.dict ? el('div', { class: 'dict' }, '词典：' + w.dict) : null,
    w.state === 'suggested' ? el('div', { class: 'actions' },
      el('button', { class: 'primary', onclick: () => suggest(w.text, false) }, '不会，加入学习'),
      el('button', { onclick: () => suggest(w.text, true) }, '我会'))
      : w.decision ? el('div', { class: 'actions' },
        el('span', { class: w.decision === 'unknown' ? 'badge st-learning' : 'badge' }, w.decision === 'unknown' ? '✓ 已加入复习' : '已标为会了'),
        undoBtn(() => api(`/api/articles/${slug}/suggested/${encodeURIComponent(w.text)}/undo`, { method: 'POST' })))
      : w.state === 'new' ? el('div', { class: 'actions' }, el('button', { class: 'primary', onclick: async () => {
      await api(`/api/entries/${w.id}/study`, { method: 'POST' }); renderStudy();
    } }, '学过了'))
      : w.state === 'learning' ? el('div', { class: 'actions' },
        undoBtn(() => api(`/api/entries/${w.id}/unstudy`, { method: 'POST' }))) : null);
}

function candCard(kind, c, title, showNote) {
  const decide = async (add) => {
    await api(`/api/articles/${slug}/candidates/${kind}/${c.index}`, { method: 'POST', body: { add } });
    renderStudy();
  };
  return el('div', { class: 'card' },
    el('div', { class: 'head' },
      el('b', { class: 'word' }, title),
      kind === 'phrase' ? el('span', { class: 'badge' }, PHRASE_KIND_ZH[c.kind] || c.kind) : null,
      el('button', { onclick: () => speak(title) }, '🔊')),
    el('div', { class: 'meaning' }, c.meaning),
    c.example ? exampleNode(c.example, c.marks) : null,
    c.sentence_zh ? el('div', { class: 'ex-zh' }, c.sentence_zh) : null,
    showNote && c.note ? el('div', { class: 'note' }, c.note) : null,
    c.status ? el('div', { class: 'actions' },
      el('span', { class: c.status === 'added' ? 'badge st-learning' : 'badge' }, c.status === 'added' ? '✓ 已加入复习' : '已跳过'),
      undoBtn(() => api(`/api/articles/${slug}/candidates/${kind}/${c.index}/undo`, { method: 'POST' })))
      : el('div', { class: 'actions' },
        el('button', { class: 'primary', onclick: () => decide(true) }, '加入'),
        el('button', { onclick: () => decide(false) }, '跳过')));
}

// ---------- read ----------
async function renderRead() {
  mode = 'read';
  const d = await api(`/api/articles/${slug}/read`);
  const y = window.scrollY;
  main.innerHTML = '';
  const group = (list) => list.reduce((m, x) => ((m[x.para] ||= []).push(x), m), {});
  const phraseAt = group(d.phrases), senseAt = group(d.senses);
  for (const p of d.paragraphs) {
    if (['figure', 'table', 'formula'].includes(p.kind)) { main.append(figureNode(p)); continue; }
    const refs = d.refs_start !== null && p.id >= d.refs_start;
    const node = el(p.kind === 'heading' ? 'h2' : 'p', { class: `para ${p.kind}${refs ? ' refs' : ''}`, 'data-para': p.id });
    renderTokens(node, p, refs ? [] : (d.tokens[p.id] || []), d.states, phraseAt[p.id] || [], senseAt[p.id] || []);
    if (p.page) node.append(el('button', { class: 'page-btn', onclick: () => showImage(`pages/page-${p.page}.png`) }, '原页'));
    main.append(node);
  }
  main.append(el('p', {}, el('button', { class: 'primary', onclick: finish }, '读完了')));
  window.scrollTo(0, y);
}

function renderTokens(node, p, toks, states, phrases, senses) {
  let pos = 0;
  const text = p.text;
  for (const t of toks) {
    if (t.s > pos) node.append(text.slice(pos, t.s));
    const st = states[t.l];
    const ph = phrases.filter((x) => t.s >= x.s && t.e <= x.e);
    const se = senses.find((x) => x.s === t.s);
    const cls = ['tok'];
    if (st && (st.state === 'new' || st.state === 'learning')) cls.push('st-' + st.state);
    if (ph.length) cls.push('in-phrase');
    if (se) cls.push('sense');
    const span = el('span', { class: cls.join(' '), 'data-s': t.s, 'data-e': t.e }, text.slice(t.s, t.e));
    span.onclick = (ev) => openPopup(ev, t, st, ph, se);
    node.append(span);
    pos = t.e;
  }
  if (pos < text.length) node.append(text.slice(pos));
}

async function openPopup(ev, t, st, phrases, sense) {
  ev.stopPropagation();
  if (!getSelection().isCollapsed) return;
  const info = await api(`/api/dict/${encodeURIComponent(t.l)}`);
  const e = info.entry;
  popup.innerHTML = '';
  const act = (action) => async () => {
    await api(`/api/articles/${slug}/mark`, { method: 'POST', body: { lemma: t.l, sentence: t.n, action } });
    popup.hidden = true;
    renderRead();
  };
  popup.append(
    el('div', { class: 'head' },
      el('b', { class: 'word' }, t.l),
      info.dict && info.dict.phonetic ? el('span', { class: 'phon' }, `/${info.dict.phonetic}/`) : null,
      el('button', { onclick: () => speak(t.l) }, '🔊'),
      e ? el('span', { class: `badge st-${e.state}` }, STATE_ZH[e.state]) : null),
    e && e.meaning ? el('div', { class: 'meaning' }, e.meaning) : null,
    info.dict ? el('div', { class: 'dict' }, info.dict.translation) : null,
    ...info.senses.map((s) => el('div', { class: 'note' }, `义项：${s.meaning || '（待讲解）'}`)),
    ...phrases.map((p) => el('div', { class: 'note' }, `短语 ${p.text}：${p.meaning || '（待讲解）'}`)),
    el('div', { class: 'actions' },
      el('button', { onclick: act('unknown') }, '不会'),
      el('button', { onclick: act('known') }, '会了'),
      el('button', { onclick: act('ignored') }, '忽略'),
      el('button', { onclick: act('sense') }, '这个意思我不懂')));
  popup.style.top = ev.pageY + 14 + 'px';
  popup.style.left = Math.max(8, Math.min(ev.pageX - 20, window.innerWidth - 360)) + 'px';
  popup.hidden = false;
  const ids = [st && st.state === 'learning' ? st.id : null,
    ...phrases.filter((p) => p.state === 'learning').map((p) => p.id),
    sense ? sense.id : null].filter(Boolean);
  if (ids.length) api(`/api/articles/${slug}/clicked`, { method: 'POST', body: { entry_ids: ids }, quiet: true }).catch(() => {});
}

document.addEventListener('click', (ev) => { if (!popup.contains(ev.target)) popup.hidden = true; });

document.addEventListener('mouseup', (ev) => {
  if (ev.target === phraseBtn) return;
  if (mode !== 'read') { phraseBtn.hidden = true; return; }
  const sel = getSelection();
  phraseBtn.hidden = true;
  if (!sel.rangeCount || sel.isCollapsed) return;
  const range = sel.getRangeAt(0);
  const anchor = range.commonAncestorContainer;
  const para = (anchor.nodeType === 1 ? anchor : anchor.parentElement).closest('[data-para]');
  if (!para) return;
  const toks = [...para.querySelectorAll('.tok')].filter((s) => range.intersectsNode(s));
  if (toks.length < 2) return;
  phraseBtn.style.top = ev.pageY + 10 + 'px';
  phraseBtn.style.left = ev.pageX + 'px';
  phraseBtn.hidden = false;
  phraseBtn.onclick = async () => {
    await api(`/api/articles/${slug}/phrases`, { method: 'POST', body: {
      para: Number(para.dataset.para), start: Number(toks[0].dataset.s), end: Number(toks[toks.length - 1].dataset.e) } });
    phraseBtn.hidden = true;
    sel.removeAllRanges();
    renderRead();
  };
});

function showImage(path) {
  modal.innerHTML = '';
  modal.append(el('img', { src: `/api/articles/${slug}/file/${path}` }));
  modal.hidden = false;
  modal.onclick = () => { modal.hidden = true; };
}

async function finish() {
  const r = await api(`/api/articles/${slug}/done`, { method: 'POST' });
  alert(`已记录 ${r.reviewed} 个词条的阅读复习。读完的文章可以回首页删除。`);
}

load();
