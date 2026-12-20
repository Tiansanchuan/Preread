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
  if (meta.stage === 'needs_ocr' || meta.stage === 'needs_prep') return renderWaiting(meta);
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
  const hidden = new Set(c.hidden.map((w) => w.lemma));
  const proper = new Set(c.proper.map((w) => w.lemma));
  const picked = new Set(c.words.filter((w) => w.checked).map((w) => w.lemma));
  let view = 'article';
  main.innerHTML = '';
  const counter = el('b', {});
  const help = el('div', { class: 'select-help' });
  const body = el('div', {});
  const update = () => {
    counter.textContent = `已标 ${picked.size} 个生词`;
    body.querySelectorAll('[data-l]').forEach((n) => n.classList.toggle('picked', picked.has(n.dataset.l)));
  };
  const toggle = (l) => { picked.has(l) ? picked.delete(l) : picked.add(l); update(); };
  const submit = async () => {
    const selected = [...picked].filter((l) => words.has(l) || hidden.has(l));
    const proper_selected = [...picked].filter((l) => proper.has(l));
    const known = [...words].filter((l) => !picked.has(l)).length;
    const skipped = [...hidden].filter((l) => !picked.has(l)).length;
    if (!confirm(`你标了 ${picked.size} 个生词，它们会进入学习。\n列表里其余 ${known} 个词记为"会了"，以后不再问你。\n` +
      `另外 ${skipped} 个常见词这次不记录（程序推测你认识）。\n确定提交？`)) return;
    await api(`/api/articles/${slug}/selection`, { method: 'POST', body: { selected, proper_selected, shown: [...words] } });
    const meta = await api(`/api/articles/${slug}`);
    runAI(meta);
  };
  const viewBtn = el('button', { onclick: () => { view = view === 'article' ? 'list' : 'article'; draw(); window.scrollTo(0, 0); } });
  const submitBtn = () => el('button', { class: 'primary', onclick: submit }, '提交：标红的是生词，其余都会');

  const drawArticle = () => {
    for (const p of d.paragraphs) {
      if (['figure', 'table', 'formula'].includes(p.kind)) { body.append(figureNode(p)); continue; }
      const refs = d.refs_start !== null && p.id >= d.refs_start;
      const node = el(p.kind === 'heading' ? 'h2' : 'p', { class: `para ${p.kind}${refs ? ' refs' : ''}` });
      let pos = 0;
      for (const t of refs ? [] : (d.tokens[p.id] || [])) {
        const cls = words.has(t.l) || proper.has(t.l) ? 'tok cand' : hidden.has(t.l) ? 'tok cand faint' : null;
        if (!cls) continue;
        if (t.s > pos) node.append(p.text.slice(pos, t.s));
        node.append(el('span', { class: cls, 'data-l': t.l, onclick: () => toggle(t.l) }, p.text.slice(t.s, t.e)));
        pos = t.e;
      }
      if (pos < p.text.length) node.append(p.text.slice(pos));
      body.append(node);
    }
  };
  const chips = (items) => el('div', { class: 'chips' }, ...items.map((w) =>
    el('span', { class: 'chip', 'data-l': w.lemma, title: w.forms.join(', '), onclick: () => toggle(w.lemma) }, w.lemma)));
  const drawList = () => {
    body.append(el('h2', {}, `需要你确认的词（${c.words.length}）`), chips(c.words));
    if (c.proper.length) body.append(el('h2', {}, `人名、缩写等（${c.proper.length}）`), chips(c.proper));
    if (c.hidden.length) body.append(el('details', { class: 'hidden-words' },
      el('summary', {}, `已隐藏 ${c.hidden.length} 个常见词（程序推测你认识，点开检查）`), chips(c.hidden)));
  };
  const draw = () => {
    body.innerHTML = '';
    if (view === 'article') {
      viewBtn.textContent = '只看词表';
      help.textContent = '标红的是程序猜你不认识的词：认识就点一下取消，漏掉的生词点一下标红。' +
        '带虚线下划线的是程序推测你认识的常见词，这次不记录；不认识也可以点。';
      drawArticle();
    } else {
      viewBtn.textContent = '回到原文';
      help.textContent = '下面是需要你确认的词（越生僻越靠前），标红的是程序猜你不认识的，点一下切换。鼠标停在词上能看到它在文中的写法。';
      drawList();
    }
    update();
  };
  const calib = c.model.n < 30 ? el('p', { class: 'hint' },
    '程序对你的词汇量还不太了解，推测可能不准。', el('a', { href: '/calibrate' }, '先做个词汇测试'), '（几分钟，随时可以停）会准很多。') : null;
  main.append(el('div', { class: 'select-bar' }, help, counter, submitBtn(), viewBtn), ...(calib ? [calib] : []), body,
    el('p', { class: 'hint' }, '提交后：标红的词进入学习，接着生成讲解（一到几分钟）；列表里没标的词记为"会了"。标错了也没关系，阅读时点任何词都能改。'),
    el('p', { class: 'actions' }, submitBtn()));
  draw();
}

// The AI step runs only from here: right after the selection is submitted, or with the button.
function renderWaiting(meta, error) {
  const ocr = meta.stage === 'needs_ocr';
  const what = ocr ? '识别图片文字' : '生成生词讲解、短语和熟词僻义';
  if (meta.ai_running) {
    main.replaceChildren(el('div', { class: 'card' }, el('p', {}, `AI 正在${what}，短文约一分钟，长文要几分钟…`)));
    setTimeout(load, 3000);
  } else {
    main.replaceChildren(el('div', { class: 'card' },
      error ? el('p', {}, `没有完成：${error}`) : null,
      el('p', { class: 'hint' }, `下一步由 AI ${what}，会用掉一些订阅额度。`, el('a', { href: '/settings' }, '换 AI 或登录')),
      el('button', { class: 'primary', onclick: () => runAI(meta) }, error ? '重试' : ocr ? '识别文字' : '生成讲解')));
  }
}

async function runAI(meta) {
  main.replaceChildren(el('div', { class: 'card' },
    el('p', {}, meta.stage === 'needs_ocr' ? 'AI 正在识别图片文字…' : 'AI 正在生成讲解，短文约一分钟，长文要几分钟，完成后会自动打开…')));
  try {
    await api(`/api/articles/${slug}/prep`, { method: 'POST', quiet: true });
  } catch (e) {
    const now = await api(`/api/articles/${slug}`);
    if (!now.ai_running && now.stage === meta.stage) return renderWaiting(now, e.message);
  }
  load();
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
    } }, `生词全部今天复习（${fresh.length}）`) : null));
  main.append(el('p', { class: 'hint' }, '生词、短语和僻义会自动排进复习，每天最多 20 个新的，最近读的文章优先。不用学的在这里点掉。'));
  main.append(el('h2', {}, `生词（${d.words.length}）`), ...d.words.map((w) => wordCard(w, showNote)));
  if (d.dropped.length) main.append(el('p', { class: 'hint' }, '已排除（名称、代码等，不进复习，也不算会了）：',
    ...d.dropped.map((l) => el('span', { class: 'chip' }, l, ' ', el('button', { class: 'link', onclick: async () => {
      await api(`/api/articles/${slug}/drop/${encodeURIComponent(l)}/undo`, { method: 'POST' }); renderStudy();
    } }, '撤销')))));
  if (d.learning.length) {
    main.append(el('h2', {}, `正在学的词（本文里又出现了，${d.learning.length}）`),
      el('p', { class: 'hint' }, '之前加入、还在复习中的词。读完点"读完了"会记一次阅读复习。'));
    main.append(...d.learning.map((x) => el('div', { class: 'card compact' },
      el('div', { class: 'head' },
        el('b', { class: 'word' }, x.text),
        x.type === 'phrase' ? el('span', { class: 'badge' }, '短语') : null,
        el('span', { class: `badge st-${x.state}` }, STATE_ZH[x.state]),
        el('button', { onclick: () => speak(x.text) }, '🔊')),
      el('div', { class: 'meaning' }, x.meaning || '（暂无讲解）'),
      x.example ? exampleNode(x.example, x.marks) : null,
      showNote && x.note ? el('div', { class: 'note' }, x.note) : null)));
  }
  if (d.phrases.length) main.append(el('h2', {}, `短语（${d.phrases.length}）`), ...d.phrases.map((p) => candCard('phrase', p, p.text, showNote)));
  if (d.senses.length) main.append(el('h2', {}, `熟词僻义（${d.senses.length}）`), ...d.senses.map((s) => candCard('sense', s, s.word, showNote)));
  main.append(moreNode());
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

function undoBtn(fn) {
  return el('button', { class: 'link', onclick: async () => { await fn(); renderStudy(); } }, '撤销');
}

function wordCard(w, showNote) {
  return el('div', { class: 'card' },
    el('div', { class: 'head' },
      el('b', { class: 'word' }, w.text),
      w.phonetic ? el('span', { class: 'phon' }, `/${w.phonetic}/`) : null,
      el('button', { onclick: () => speak(w.text) }, '🔊'),
      w.state === 'learning' ? el('span', { class: 'badge st-learning' }, '✓ 已进入复习') : null),
    el('div', { class: 'meaning' }, w.meaning || '（暂无讲解）'),
    w.example ? exampleNode(w.example, w.marks) : null,
    w.example_zh ? el('div', { class: 'ex-zh' }, w.example_zh) : null,
    showNote && w.note ? el('div', { class: 'note' }, w.note) : null,
    w.dict ? el('div', { class: 'dict' }, '词典：' + w.dict) : null,
    entryActions(w));
}

function entryActions(w) {
  const set = (path, body) => async () => {
    await api(`/api/entries/${w.id}/${path}`, { method: 'POST', body }); renderStudy();
  };
  if (w.state === 'new') return el('div', { class: 'actions' },
    el('button', { class: 'primary', onclick: set('study') }, '今天就复习'),
    el('button', { title: '记为"会了"，不进复习', onclick: set('state', { state: 'known' }) }, '我会了'),
    el('button', { title: '不值得学，或是名称、代码：不复习，以后也不再标注；不算会了',
      onclick: set('state', { state: 'ignored' }) }, '不学'));
  if (w.state === 'learning') return el('div', { class: 'actions' },
    undoBtn(() => api(`/api/entries/${w.id}/unstudy`, { method: 'POST' })));
  return el('div', { class: 'actions' },
    el('span', { class: 'badge' }, w.state === 'known' ? '已标为会了' : '不学'),
    undoBtn(() => api(`/api/entries/${w.id}/state`, { method: 'POST', body: { state: 'new' } })));
}

// Calls the AI once per click.
function moreNode() {
  const hint = el('span', { class: 'hint' }, ' AI 先挑最容易误解的；不够可以再找，会用掉一些订阅额度。');
  const btn = el('button', { onclick: async () => {
    btn.disabled = true;
    hint.textContent = ' 正在找，可能要一分钟左右…';
    try {
      const { added } = await api(`/api/articles/${slug}/more`, { method: 'POST', quiet: true });
      if (added && mode === 'study') await renderStudy();
      else hint.textContent = added ? ` 加了 ${added} 个` : ' 没有更多值得学的了';
    } catch (e) {
      hint.textContent = ` 没有完成：${e.message}`;
    }
    btn.disabled = false;
  } }, '再找一批短语和僻义');
  return el('p', {}, btn, hint);
}

function candCard(kind, c, title, showNote) {
  return el('div', { class: 'card' },
    el('div', { class: 'head' },
      el('b', { class: 'word' }, title),
      kind === 'phrase' ? el('span', { class: 'badge' }, PHRASE_KIND_ZH[c.kind] || c.kind) : null,
      el('button', { onclick: () => speak(title) }, '🔊'),
      c.state === 'learning' ? el('span', { class: 'badge st-learning' }, '✓ 已进入复习') : null),
    el('div', { class: 'meaning' }, c.meaning),
    c.example ? exampleNode(c.example, c.marks) : null,
    c.sentence_zh ? el('div', { class: 'ex-zh' }, c.sentence_zh) : null,
    showNote && c.note ? el('div', { class: 'note' }, c.note) : null,
    entryActions(c));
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
    if (st && ['new', 'learning'].includes(st.state)) cls.push('st-' + st.state);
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
  popup.append(...[
    el('div', { class: 'head' },
      el('b', { class: 'word' }, t.l),
      info.dict && info.dict.phonetic ? el('span', { class: 'phon' }, `/${info.dict.phonetic}/`) : null,
      el('button', { onclick: () => speak(t.l) }, '🔊'),
      e ? el('span', { class: `badge st-${e.state}` }, STATE_ZH[e.state]) : null),
    e && e.meaning ? el('div', { class: 'meaning' }, e.meaning) : null,
    info.dict ? el('div', { class: 'dict' }, info.dict.translation) : null,
    ...info.senses.map((s) => el('div', { class: 'note' }, `义项：${s.meaning || '（待讲解）'}`)),
    ...phrases.map((p) => el('div', { class: 'note' }, `短语 ${p.text}：${p.meaning || '（待讲解）'} `,
      ...[['known', '我会了'], ['ignored', '不学']].map(([state, label]) =>
        el('button', { class: 'link', onclick: async () => {
          await api(`/api/entries/${p.id}/state`, { method: 'POST', body: { state } });
          popup.hidden = true;
          renderRead();
        } }, label)))),
    el('div', { class: 'actions' },
      el('button', { onclick: act('unknown') }, '不会'),
      el('button', { onclick: act('known') }, '会了'),
      el('button', { onclick: act('ignored') }, '不学'),
      el('button', { onclick: act('sense') }, '这个意思我不懂')),
  ].filter(Boolean));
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
