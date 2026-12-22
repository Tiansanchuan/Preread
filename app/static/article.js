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
  const source = document.getElementById('source');
  source.hidden = !meta.url;
  if (meta.url) source.href = meta.url;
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
// One section at a time, chosen on the side; cards are one line until opened.
let section = sessionStorage.getItem('section:' + slug) || 'words';
const flipped = new Set(); // cards whose open state differs from "全部展开"
const takenBack = new Map(); // excluded words chosen to learn on this visit: word -> { item, created }
const expandAll = () => localStorage.getItem('expandAll') === '1';

async function renderStudy() {
  mode = 'study';
  const d = await api(`/api/articles/${slug}/study`);
  if (mode === 'study') drawStudy(d);
}

function drawStudy(d) {
  const sections = [['words', '生词', d.words.length], ['phrases', '短语和僻义', d.phrases.length + d.senses.length]];
  if (d.learning.length) sections.push(['learning', '正在学', d.learning.length]);
  if (!sections.some(([key]) => key === section)) section = 'words';
  const showNote = localStorage.getItem('showNote') !== '0';
  const option = (key, checked, label, after) => el('label', {}, el('input', { type: 'checkbox', checked, onchange: (e) => {
    localStorage.setItem(key, e.target.checked ? '1' : '0');
    if (after) after();
    drawStudy(d);
  } }), ' ' + label);
  const body = el('div', { class: `study-body${section === 'words' && (d.dropped.length || takenBack.size) ? ' dropped' : ''}` },
    el('div', { class: 'study-options' },
      option('expandAll', expandAll(), '全部展开', () => flipped.clear()),
      option('showNote', showNote, '显示词根 / 记忆提示')),
    ...{ words: wordsSection, phrases: phrasesSection, learning: learningSection }[section](d, showNote),
    el('p', {}, el('button', { class: 'primary', onclick: () => document.querySelector('[data-tab=read]').click() }, '去读原文 →')));
  main.replaceChildren(el('div', { class: 'study' },
    el('div', { class: 'study-side' }, ...sections.map(([key, label, count]) =>
      el('button', { class: key === section ? 'on' : null, onclick: () => {
        section = key;
        sessionStorage.setItem('section:' + slug, key);
        drawStudy(d);
        if (main.getBoundingClientRect().top < 0) main.scrollIntoView();
      } }, label, ' ', el('span', { class: 'count' }, count)))),
    body));
}

function wordsSection(d, showNote) {
  const fresh = d.words.filter((w) => w.state === 'new');
  return [
    el('p', { class: 'hint' }, '生词、短语和僻义会自动排进复习，每天最多 20 个新的，最近读的文章优先。不用学的在这里点掉。'),
    fresh.length ? el('p', {}, el('button', { onclick: async () => {
      for (const w of fresh) await api(`/api/entries/${w.id}/study`, { method: 'POST' });
      renderStudy();
    } }, `生词全部今天复习（${fresh.length}）`)) : null,
    ...d.words.map((w) => studyCard({ ...w, zh: w.example_zh }, showNote, entryActions(w))),
    droppedNode(d),
  ];
}

// A word chosen to learn keeps its place here, so that the click can be seen and taken back.
function droppedNode(d) {
  const items = [...d.dropped.map((item) => ({ item })),
    ...[...takenBack.values()].filter((x) => !d.dropped.some((y) => y.text === x.item.text))]
    .sort((a, b) => (a.item.text < b.item.text ? -1 : 1));
  if (!items.length) return null;
  return el('div', {}, el('p', { class: 'hint' }, '已排除（名称、代码等，不进复习，也不算会了）。鼠标停在词上（手机上点一下）看词典释义：'),
    el('div', { class: 'chips' }, ...items.map(({ item, created }) => droppedChip(item, created))));
}

// created: undefined while excluded; then whether the entry is new, as only a new one may be deleted again.
function droppedChip(item, created) {
  const path = `/api/articles/${slug}/drop/${encodeURIComponent(item.text)}`;
  const button = (label, title, fn) => el('button', { class: 'link', title, onclick: async (ev) => {
    ev.stopPropagation();
    popup.hidden = true;
    ev.target.disabled = true;
    try { await fn(); } catch (e) { ev.target.disabled = false; return; }
    renderStudy();
  } }, label);
  const chip = el('span', { class: 'chip' }, item.text, ' ', ...(created === undefined
    ? [button('要学', '加入生词', async () => {
      const r = await api(`${path}/undo`, { method: 'POST' });
      takenBack.set(item.text, { item, created: r.created });
    })]
    : [el('span', { class: 'ok' }, '✓ 已加入生词'), created ? button('撤回', '重新排除', async () => {
      await api(path, { method: 'POST' });
      takenBack.delete(item.text);
    }) : null]));
  const show = () => {
    const r = chip.getBoundingClientRect();
    placePopup({ top: r.bottom + window.scrollY + 4, left: Math.max(8, Math.min(r.left, window.innerWidth - 360)) },
      el('div', { class: 'head' }, el('b', { class: 'word' }, item.text),
        item.phonetic ? el('span', { class: 'phon' }, `/${item.phonetic}/`) : null),
      el('div', { class: 'dict' }, item.dict ? '词典：' + item.dict : '词典里没有这个词'),
      item.example ? exampleNode(item.example, item.marks) : null);
  };
  chip.onpointerenter = (ev) => { if (ev.pointerType === 'mouse') show(); };
  chip.onpointerleave = (ev) => { if (ev.pointerType === 'mouse') popup.hidden = true; };
  chip.onclick = (ev) => { ev.stopPropagation(); show(); };
  return chip;
}

function phrasesSection(d, showNote) {
  const card = (c, text, badge) => studyCard({ ...c, text, badge, zh: c.sentence_zh }, showNote, entryActions(c));
  return [
    ...(d.phrases.length ? [el('h2', {}, `短语（${d.phrases.length}）`),
      ...d.phrases.map((p) => card(p, p.text, PHRASE_KIND_ZH[p.kind] || p.kind))] : []),
    ...(d.senses.length ? [el('h2', {}, `熟词僻义（${d.senses.length}）`), ...d.senses.map((s) => card(s, s.word))] : []),
    moreNode(),
  ];
}

function learningSection(d, showNote) {
  return [
    el('p', { class: 'hint' }, '之前加入、还在复习中的词，本文里又出现了。读完点"读完了"会记一次阅读复习。'),
    ...d.learning.map((x) => studyCard({ ...x, badge: x.type === 'phrase' ? '短语' : null }, showNote,
      [el('span', { class: `badge st-${x.state}` }, STATE_ZH[x.state])])),
  ];
}

function studyCard(c, showNote, actions) {
  const key = c.id ?? `${c.type}:${c.text}`;
  const toggle = el('button', { class: 'toggle', title: '展开 / 收起' });
  const details = el('div', { class: 'details' },
    c.badge ? el('div', {}, el('span', { class: 'badge' }, c.badge)) : null,
    c.similar?.length ? el('div', { class: 'hint' }, `词库里还有相近的：${c.similar.join('；')}，可以到生词本删掉一条`) : null,
    c.example ? exampleNode(c.example, c.marks) : null,
    c.zh ? el('div', { class: 'ex-zh' }, c.zh) : null,
    showNote && c.note ? el('div', { class: 'note' }, c.note) : null,
    c.dict && c.meaning ? el('div', { class: 'dict' }, '词典：' + c.dict) : null,
    c.state === 'new' && actions.today ? el('div', { class: 'actions' }, actions.today) : null);
  const card = el('div', { class: 'card study-card' },
    el('div', { class: 'head', onclick: (e) => {
      if (e.target.closest('button:not(.toggle)')) return;
      if (!flipped.delete(key)) flipped.add(key);
      show();
    } },
      toggle, el('b', { class: 'word' }, c.text),
      c.phonetic ? el('span', { class: 'phon' }, `/${c.phonetic}/`) : null,
      el('button', { onclick: () => speak(c.text) }, '🔊'),
      el('div', { class: 'meaning' }, c.meaning || (c.dict ? '词典：' + c.dict : '（暂无讲解）')),
      el('div', { class: 'quick' }, ...(actions.quick || actions))),
    details);
  const show = () => {
    const open = flipped.has(key) !== expandAll();
    card.classList.toggle('open', open);
    details.hidden = !open;
    toggle.textContent = open ? '▾' : '▸';
    toggle.setAttribute('aria-expanded', open);
  };
  show();
  return card;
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

// quick: shown on the closed card; today: only on the open one.
function entryActions(w) {
  const set = (path, body) => async () => {
    await api(`/api/entries/${w.id}/${path}`, { method: 'POST', body }); renderStudy();
  };
  if (w.state === 'new') return {
    quick: [
      el('button', { title: '记为"会了"，不进复习', onclick: set('state', { state: 'known' }) }, '我会了'),
      el('button', { title: '不值得学，或是名称、代码：不复习，以后也不再标注；不算会了',
        onclick: set('state', { state: 'ignored' }) }, '不学')],
    today: el('button', { class: 'primary', onclick: set('study') }, '今天就复习'),
  };
  if (w.state === 'learning') return { quick: [
    el('span', { class: 'badge st-learning' }, '✓ 已进入复习'),
    undoBtn(() => api(`/api/entries/${w.id}/unstudy`, { method: 'POST' }))] };
  return { quick: [
    el('span', { class: 'badge' }, w.state === 'known' ? '已标为会了' : '不学'),
    undoBtn(() => api(`/api/entries/${w.id}/state`, { method: 'POST', body: { state: 'new' } }))] };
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

// ---------- read ----------
let readData = null;
const shownTr = new Set(); // sentence ids whose translation is open
const waitingTr = new Map(); // sentence id -> { error } (empty while the AI is working)
const phraseCards = []; // phrases added on this visit: { n, body, entry | error } (neither while the AI is working)
const finishBox = el('div', {}); // the result of "读完了"; stays when the page is drawn again

async function renderRead() {
  mode = 'read';
  const d = await api(`/api/articles/${slug}/read`);
  if (mode !== 'read') return;
  readData = d;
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
    main.append(node, el('div', { 'data-tr': p.id }));
  }
  drawTranslations();
  main.append(el('p', {}, el('button', { class: 'primary', onclick: finish }, '读完了'),
    el('span', { class: 'hint' }, ' 记一次阅读复习；你加入的词如果还没有讲解，会让 AI 一起补上')), finishBox);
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
    const span = el('span', { class: cls.join(' '), 'data-s': t.s, 'data-e': t.e, 'data-n': t.n }, text.slice(t.s, t.e));
    span.onclick = (ev) => openPopup(ev, t, st, ph, se);
    node.append(span);
    pos = t.e;
  }
  if (pos < text.length) node.append(text.slice(pos));
}

// The cards stand under the paragraph of their sentence.
function drawTranslations() {
  if (mode !== 'read') return;
  main.querySelectorAll('[data-tr]').forEach((box) => {
    const sids = [...new Set((readData.tokens[box.dataset.tr] || []).map((t) => t.n))];
    const open = (n) => waitingTr.has(n) || (shownTr.has(n) && readData.translations[n]);
    box.replaceChildren(...phraseCards.filter((c) => sids.includes(c.n)).map(phraseCard), ...sids.filter(open).map(translationCard));
  });
}

function translationCard(n) {
  const close = el('button', { class: 'link', onclick: () => {
    shownTr.delete(n); waitingTr.delete(n); drawTranslations();
  } }, '收起');
  const wait = waitingTr.get(n);
  const t = readData.translations[n];
  const progress = !wait ? [] : wait.error
    ? [el('p', {}, `没有完成：${wait.error}`), el('button', { onclick: () => translate(n, true) }, '重试')]
    : [el('p', { class: 'hint' }, t ? 'AI 正在细讲这句…' : 'AI 正在翻译这句…')];
  if (!t) return el('div', { class: 'card translation' }, ...progress, wait.error ? close : null);
  const learn = (i) => async (ev) => {
    ev.target.disabled = true;
    try {
      await api(`/api/articles/${slug}/translate/learn`, { method: 'POST', body: { sentence: n, point: i } });
    } catch (e) { ev.target.disabled = false; return; }
    renderRead();
  };
  return el('div', { class: 'card translation' },
    el('div', { class: 'head' }, el('div', { class: 'meaning' }, t.zh), wait && !wait.error ? null : close),
    t.structure ? el('div', { class: 'hint' }, `句子结构：${t.structure}`) : null,
    // before the AI was asked: only what the user still learns; the index is the server's
    t.points.map((p, i) => !t.detailed && !['new', 'learning'].includes(p.state) ? null : el('div', { class: 'point' },
      el('div', {}, el('b', {}, p.text), ` ${p.meaning}`, p.note ? el('div', { class: 'note' }, p.note) : null,
        p.similar?.length ? el('div', { class: 'hint' }, `词库里已有相近的：${p.similar.join('；')}`) : null),
      p.state === 'learning' ? el('span', { class: 'badge st-learning' }, '✓ 正在学')
        : el('button', { title: p.state ? `词库里已有（${STATE_ZH[p.state]}），不会重复添加` : null, onclick: learn(i) }, '加入学习'))),
    ...(wait ? progress : t.detailed ? [] : [el('div', { class: 'actions' }, el('button', { class: 'link',
      title: '句子结构和其他难点；会用掉一点订阅额度', onclick: () => translate(n, true) }, '还是不懂？让 AI 细讲这句'))]));
}

// An explained entry, as on the study page but always open.
function entryCard(c, badge, ...right) {
  return el('div', { class: 'card translation' },
    el('div', { class: 'head' }, el('b', { class: 'word' }, c.text),
      c.phonetic ? el('span', { class: 'phon' }, `/${c.phonetic}/`) : null,
      el('button', { onclick: () => speak(c.text) }, '🔊'),
      badge ? el('span', { class: 'badge' }, badge) : null, el('span', { class: 'space' }), ...right),
    el('div', { class: 'meaning' }, c.meaning || '（暂无讲解）'),
    c.note ? el('div', { class: 'note' }, c.note) : null,
    c.example ? el('div', { class: 'ex' }, c.example) : null,
    c.zh ? el('div', { class: 'ex-zh' }, c.zh) : null);
}

function phraseCard(c) {
  const remove = () => { phraseCards.splice(phraseCards.indexOf(c), 1); drawTranslations(); };
  const close = el('button', { class: 'link', onclick: remove }, '收起');
  if (c.error) return el('div', { class: 'card translation' }, el('p', {}, `短语没有加入：${c.error}`),
    el('div', { class: 'actions' }, el('button', { onclick: () => explainPhrase(c) }, '重试'),
      el('button', { title: '不用 AI；讲解在点"读完了"时再补', onclick: async () => {
        await api(`/api/articles/${slug}/phrases`, { method: 'POST', body: c.body });
        remove();
        renderRead();
      } }, '就按选中的词加入'), close));
  if (!c.entry) return el('div', { class: 'card translation' },
    el('p', { class: 'hint' }, 'AI 正在确认完整的短语并生成讲解…'));
  const { created, kind } = c.entry;
  return entryCard(c.entry, PHRASE_KIND_ZH[kind],
    el('span', { class: 'badge st-learning' }, created ? '✓ 已加入学习' : '✓ 词库里已有，正在学'),
    created ? el('button', { class: 'link', title: '从词库里删掉这个短语', onclick: async () => {
      await api(`/api/entries/${c.entry.id}`, { method: 'DELETE' });
      remove();
      renderRead();
    } }, '撤销') : null, close);
}

async function explainPhrase(c) {
  delete c.error;
  if (!phraseCards.includes(c)) phraseCards.push(c);
  drawTranslations();
  try {
    c.entry = await api(`/api/articles/${slug}/phrases/explained`, { method: 'POST', body: c.body, quiet: true });
  } catch (e) {
    c.error = e.message;
    return drawTranslations();
  }
  if (mode === 'read') renderRead();
}

// The AI is called for a sentence without a translation, or with `detail`.
async function translate(n, detail = false) {
  if (waitingTr.has(n) && !waitingTr.get(n).error) return;
  const have = readData.translations[n];
  if (!have || (detail && !have.detailed)) {
    waitingTr.set(n, {});
    drawTranslations();
    try {
      await api(`/api/articles/${slug}/translate`, { method: 'POST', body: { sentence: n }, quiet: true });
    } catch (e) {
      waitingTr.set(n, { error: e.message });
      return drawTranslations();
    }
    waitingTr.delete(n);
    shownTr.add(n);
    if (mode !== 'read') return;
    await renderRead();
  } else {
    shownTr.add(n);
    drawTranslations();
  }
  const t = readData.translations[n];
  if (t) recordClicks(t.points.filter((p) => p.state === 'learning'));
}

function translateBtn(t) {
  const have = readData.translations[t.n];
  return el('button', { class: 'link', title: have ? null : '让 AI 翻译整句，会用掉一点订阅额度', onclick: () => {
    popup.hidden = true;
    translate(t.n);
  } }, have ? '看这句的译文' : '翻译这句');
}

// Both last beyond this article, so the labels say what happens, not "understood".
const STOP_ACTIONS = [['known', '已掌握，不再复习', '记为"会了"：以后不复习，也不再标注'],
  ['ignored', '不学', '不值得学，或是名称、代码：不复习，以后也不再标注；不算会了']];

// A marked phrase or sense is explained itself; its single word is one more click away.
function openPopup(ev, t, st, phrases, sense) {
  ev.stopPropagation();
  if (!getSelection().isCollapsed) return;
  const at = { top: ev.pageY + 14, left: Math.max(8, Math.min(ev.pageX - 20, window.innerWidth - 360)) };
  if (phrases.length || sense) showMarked(at, t, st, phrases, sense);
  else showWord(at, t, st);
}

function placePopup(at, ...nodes) {
  popup.replaceChildren(...nodes.filter(Boolean));
  popup.style.top = at.top + 'px';
  popup.style.left = at.left + 'px';
  popup.hidden = false;
}

function recordClicks(entries) {
  const ids = entries.map((x) => x.id);
  if (ids.length) api(`/api/articles/${slug}/clicked`, { method: 'POST', body: { entry_ids: ids }, quiet: true }).catch(() => {});
}

function showMarked(at, t, st, phrases, sense) {
  const card = (x, text, label) => el('div', { class: 'marked' },
    el('div', { class: 'head' },
      el('b', { class: 'word' }, text),
      el('button', { onclick: () => speak(text) }, '🔊'),
      el('span', { class: `badge st-${x.state}` }, label)),
    el('div', { class: 'meaning' }, x.meaning || '（待讲解）'),
    el('div', { class: 'actions' }, ...STOP_ACTIONS.map(([state, name, title]) =>
      el('button', { title, onclick: async () => {
        await api(`/api/entries/${x.id}/state`, { method: 'POST', body: { state } });
        popup.hidden = true;
        renderRead();
      } }, name))));
  placePopup(at,
    ...phrases.map((p) => card(p, p.text, '短语')),
    sense ? card(sense, t.l, '熟词僻义') : null,
    el('div', { class: 'actions' }, el('button', { class: 'link', onclick: (ev) => {
      ev.stopPropagation();
      showWord(at, t, st);
    } }, `查看单词 ${t.l}`), translateBtn(t)));
  recordClicks([...phrases.filter((p) => p.state === 'learning'), ...(sense ? [sense] : [])]);
}

async function showWord(at, t, st) {
  const info = await api(`/api/dict/${encodeURIComponent(t.l)}`);
  const e = info.entry;
  const act = (action) => async () => {
    await api(`/api/articles/${slug}/mark`, { method: 'POST', body: { lemma: t.l, sentence: t.n, action } });
    popup.hidden = true;
    renderRead();
  };
  placePopup(at,
    el('div', { class: 'head' },
      el('b', { class: 'word' }, t.l),
      info.dict && info.dict.phonetic ? el('span', { class: 'phon' }, `/${info.dict.phonetic}/`) : null,
      el('button', { onclick: () => speak(t.l) }, '🔊'),
      e ? el('span', { class: `badge st-${e.state}` }, STATE_ZH[e.state]) : null),
    e && e.meaning ? el('div', { class: 'meaning' }, e.meaning) : null,
    info.dict ? el('div', { class: 'dict' }, info.dict.translation) : null,
    ...info.senses.map((s) => el('div', { class: 'note' }, `义项：${s.meaning || '（待讲解）'}`)),
    el('div', { class: 'actions' },
      ...(e && ['new', 'learning'].includes(e.state)
        ? STOP_ACTIONS.map(([state, name, title]) => el('button', { title, onclick: act(state) }, name))
        : [el('button', { onclick: act('unknown') }, '不认识，加入复习')]),
      translateBtn(t)));
  recordClicks(st && st.state === 'learning' ? [st] : []);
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
  phraseBtn.onclick = () => {
    phraseBtn.hidden = true;
    sel.removeAllRanges();
    explainPhrase({ n: Number(toks[0].dataset.n), body: {
      para: Number(para.dataset.para), start: Number(toks[0].dataset.s), end: Number(toks[toks.length - 1].dataset.e) } });
  };
});

function showImage(path) {
  modal.innerHTML = '';
  modal.append(el('img', { src: `/api/articles/${slug}/file/${path}` }));
  modal.hidden = false;
  modal.onclick = () => { modal.hidden = true; };
}

async function finish(ev) {
  const btn = ev.target;
  btn.disabled = true;
  try {
    const r = await api(`/api/articles/${slug}/done`, { method: 'POST' });
    const done = el('p', {}, `已记录 ${r.reviewed} 个词条的阅读复习。读完的文章可以回首页删除。`);
    finishBox.replaceChildren(done);
    if (r.to_explain) await explainAdded(done, r.to_explain);
  } finally {
    btn.disabled = false;
  }
}

async function explainAdded(done, count) {
  finishBox.replaceChildren(done, el('p', { class: 'hint' }, `AI 正在整理 ${count} 个词条的释义和例句翻译…`));
  try {
    const cards = await api(`/api/articles/${slug}/explain`, { method: 'POST', quiet: true });
    finishBox.replaceChildren(done, el('h2', {}, `整理好的词条（${cards.length}）`),
      ...cards.map((c) => entryCard(c, TYPE_ZH[c.type])));
  } catch (e) {
    finishBox.replaceChildren(done, el('p', {}, `没有整理完：${e.message}`),
      el('button', { onclick: () => explainAdded(done, count) }, '重试'));
  }
}

load();
