nav('review');
let queue = [], cur = null, revealed = false, busy = false;
const box = document.getElementById('main');

async function load() { queue = await api('/api/review/due'); next(); }

function next() {
  box.innerHTML = '';
  revealed = false;
  cur = queue.shift();
  if (!cur) { box.append(el('p', {}, '今天没有要复习的了 🎉')); return; }
  box.append(el('p', { class: 'hint' }, `剩余 ${queue.length + 1}`));
  const card = el('div', { class: 'card' },
    el('div', { class: 'head' },
      el('b', { class: 'word big' }, cur.display),
      cur.type !== 'word' ? el('span', { class: 'badge' }, TYPE_ZH[cur.type]) : null,
      el('button', { onclick: () => speak(cur.speak) }, '🔊')),
    cur.example ? el('div', { class: 'ex' }, cur.example) : null,
    cur.source ? el('div', { class: 'meta' }, '来自：' + cur.source) : null);
  const show = el('button', { class: 'primary', onclick: () => reveal(card, show) }, '显示答案');
  card.append(show);
  box.append(card);
  speak(cur.speak);
}

function reveal(card, show) {
  if (revealed) return;
  revealed = true;
  show.remove();
  card.append(
    cur.phonetic ? el('div', { class: 'phon' }, `/${cur.phonetic}/`) : null,
    el('div', { class: 'meaning' }, cur.meaning || '（暂无讲解）'),
    cur.example_zh ? el('div', { class: 'ex-zh' }, '句意：' + cur.example_zh) : null,
    cur.note ? el('div', { class: 'note' }, cur.note) : null,
    cur.dict ? el('div', { class: 'dict' }, '词典：' + cur.dict) : null,
    el('div', { class: 'actions' },
      ...[[1, '忘了'], [2, '模糊'], [3, '记得']].map(([r, label]) =>
        el('button', { class: r === 3 ? 'primary' : null, onclick: () => rate(r) }, `${r} ${label}`))));
}

async function rate(r) {
  if (!cur || !revealed || busy) return;
  busy = true;
  try {
    await api(`/api/review/${cur.id}`, { method: 'POST', body: { rating: r } });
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

load();
