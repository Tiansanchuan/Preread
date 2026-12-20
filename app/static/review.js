nav('review');
let queue = [], waiting = 0, cur = null, revealed = false, busy = false;
const box = document.getElementById('main');

const EXTRA = 10;
const RATING_ZH = { 1: '忘了', 2: '模糊', 3: '记得' };

// What is left of "我还要学" today, kept in the browser so that a refresh goes on with it.
const EXTRA_KEY = 'review-extra';
const today = () => new Date().toDateString();
let inExtra = false;

function savedExtra() {
  const s = JSON.parse(localStorage.getItem(EXTRA_KEY) || 'null');
  return s && s.day === today() ? s.left : 0;
}

function saveExtra(left) {
  if (left) localStorage.setItem(EXTRA_KEY, JSON.stringify({ day: today(), left }));
  else localStorage.removeItem(EXTRA_KEY);
}

async function load(extra = 0) {
  inExtra = extra > 0;
  const d = await api(`/api/review/due?extra=${extra}`);
  queue = d.cards;
  waiting = d.waiting;
  next();
}

const waitingText = () => (waiting ? `，还有 ${waiting} 个在排队` : '');

function next() {
  box.innerHTML = '';
  revealed = false;
  cur = queue.shift();
  if (inExtra) saveExtra(cur ? queue.length + 1 : 0);
  if (!cur) {
    box.append(el('p', {}, `今天的复习完成了 🎉${waitingText()}`));
    if (waiting) box.append(el('button', { class: 'primary', onclick: () => load(EXTRA) },
      `我还要学，再来 ${Math.min(EXTRA, waiting)} 个`));
    return;
  }
  const left = [cur, ...queue], fresh = left.filter((c) => c.is_new).length;
  box.append(el('p', { class: 'hint' }, `到期 ${left.length - fresh}，新的 ${fresh}${waitingText()}`));
  const card = el('div', { class: 'card' },
    el('div', { class: 'head' },
      el('b', { class: 'word big' }, cur.display),
      cur.is_new ? el('span', { class: 'badge st-new' }, '新') : null,
      cur.type !== 'word' ? el('span', { class: 'badge' }, TYPE_ZH[cur.type]) : null,
      el('button', { onclick: () => speak(cur.speak) }, '🔊')),
    cur.example ? el('div', { class: 'ex' }, cur.example) : null,
    cur.source ? el('div', { class: 'meta' }, '来自：' + cur.source) : null);
  const show = el('button', { class: 'primary', onclick: () => reveal(card, show) }, '显示答案');
  card.append(show);
  box.append(card, el('div', { class: 'actions', style: 'display:flex; gap:8px' },
    el('button', { title: '记为"会了"，不再复习', onclick: () => remove('known') }, '我本来就会'),
    el('button', { title: '不再复习，以后也不再标注', onclick: () => remove('ignored') }, '不学')));
  speak(cur.speak);
}

function reveal(card, show) {
  if (revealed) return;
  revealed = true;
  show.remove();
  card.append(...[
    cur.phonetic ? el('div', { class: 'phon' }, `/${cur.phonetic}/`) : null,
    el('div', { class: 'meaning' }, cur.meaning || '（暂无讲解）'),
    cur.example_zh ? el('div', { class: 'ex-zh' }, '句意：' + cur.example_zh) : null,
    cur.note ? el('div', { class: 'note' }, cur.note) : null,
    cur.dict ? el('div', { class: 'dict' }, '词典：' + cur.dict) : null,
    el('div', { class: 'actions' },
      ...[1, 2, 3].map((r) =>
        el('button', { class: r === 3 ? 'primary' : null, onclick: () => rate(r) }, `${r} ${RATING_ZH[r]}`))),
  ].filter(Boolean));
}

const nextReview = (e) => (e.state === 'learning'
  ? '下次 ' + new Date(e.due).toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' })
  : STATE_ZH[e.state]);

async function showDone() {
  const list = await api('/api/review/today', { quiet: true });
  const done = document.getElementById('done');
  done.hidden = !list.length;
  done.querySelector('summary').textContent = `今天复习过 ${list.length} 个`;
  done.querySelector('tbody').replaceChildren(...list.map((e) => el('tr', {},
    el('td', {}, el('b', {}, e.display), ' ', el('button', { class: 'link', onclick: () => speak(e.display) }, '🔊'),
      e.type !== 'word' ? el('span', { class: 'badge' }, TYPE_ZH[e.type]) : null),
    el('td', {}, e.meaning),
    el('td', { class: 'nowrap' }, RATING_ZH[e.rating]),
    el('td', { class: 'nowrap meta' }, nextReview(e)))));
}

async function remove(state) {
  if (!cur || busy) return;
  busy = true;
  try {
    await api(`/api/entries/${cur.id}/state`, { method: 'POST', body: { state } });
  } catch (e) {
    console.error(e);
    return;
  } finally {
    busy = false;
  }
  next();
}

async function rate(r) {
  if (!cur || !revealed || busy) return;
  busy = true;
  try {
    await api(`/api/review/${cur.id}`, { method: 'POST', body: { rating: r } });
    showDone().catch(console.error);
  } catch (e) {
    console.error(e);
  } finally {
    busy = false;
  }
  next();
}

document.addEventListener('keydown', (e) => {
  if (!cur) return;
  if (e.key === ' ') { e.preventDefault(); const b = box.querySelector('button.primary'); if (!revealed && b) b.click(); }
  if (['1', '2', '3'].includes(e.key)) rate(Number(e.key));
});

load(savedExtra());
showDone().catch(console.error);
