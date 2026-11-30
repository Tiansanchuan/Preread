nav('calibrate');
const box = document.getElementById('box');
const summary = document.getElementById('summary');
let busy = false;

function show(d) {
  const s = d.summary;
  summary.textContent = `已判断 ${s.n} 个词 · 曲线中点：COCA 第 ${s.mid} 名（这附近的词你大约认识一半） · 估计词汇量约 ${s.vocab}`;
  box.innerHTML = '';
  if (!d.word) { box.append(el('p', {}, '词都测完了。')); return; }
  const w = d.word;
  const meaning = el('div', { class: 'dict', hidden: true }, w.translation || '（词典无释义）');
  const answer = (known) => async () => {
    if (busy) return;
    busy = true;
    try { show(await api('/api/calibrate/answer', { method: 'POST', body: { word: w.word, known } })); }
    finally { busy = false; }
  };
  box.append(
    el('div', { class: 'calib-word' }, w.word),
    el('p', { class: 'hint', style: 'text-align:center' },
      w.phonetic ? `/${w.phonetic}/ ` : '', el('button', { onclick: () => speak(w.word) }, '🔊'),
      ` COCA 第 ${w.rank} 名`),
    el('div', { class: 'calib-actions' },
      el('button', { class: 'primary', onclick: answer(true) }, '认识'),
      el('button', { onclick: answer(false) }, '不认识')),
    el('p', { style: 'text-align:center' },
      el('button', { class: 'link', onclick: () => { meaning.hidden = !meaning.hidden; } }, '看释义（不算作答）')),
    meaning);
}

document.addEventListener('keydown', (ev) => {
  const btns = box.querySelectorAll('.calib-actions button');
  if (!btns.length) return;
  if (ev.key === 'ArrowLeft') btns[0].click();
  if (ev.key === 'ArrowRight') btns[1].click();
});

api('/api/calibrate/next').then(show);
