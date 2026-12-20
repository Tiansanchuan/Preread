nav('index');
const STAGE_ZH = {
  new: '处理中', needs_ocr: '待识别文字', select: '待选词',
  needs_prep: '待讲解', study: '可预习 / 阅读',
};

async function load() {
  const list = document.getElementById('list');
  const arts = await api('/api/articles');
  list.innerHTML = '';
  if (!arts.length) list.append(el('p', { class: 'hint' }, '还没有文章，先添加一篇吧。'));
  for (const a of arts) {
    list.append(el('div', { class: 'card' },
      el('div', { class: 'head' },
        el('a', { href: `/article?slug=${a.slug}`, class: 'word' }, a.title),
        el('span', { class: 'badge' }, a.ai_running ? '正在处理…' : STAGE_ZH[a.stage] || a.stage),
        a.finished ? el('span', { class: 'badge' }, '已读完') : null,
        el('span', { style: 'flex:1' }),
        el('button', { onclick: async () => {
          if (!confirm(`删除《${a.title}》？词库里的单词和复习进度会保留。`)) return;
          await api(`/api/articles/${a.slug}`, { method: 'DELETE' });
          load();
        } }, '删除'))));
  }
}

document.getElementById('url-form').onsubmit = async (e) => {
  e.preventDefault();
  const url = document.getElementById('url').value.trim();
  if (!url) return alert('先粘贴网址');
  const hint = document.getElementById('upload-hint');
  const button = document.getElementById('add-url');
  hint.textContent = '正在读取网页…';
  button.disabled = true;
  try {
    const meta = await api('/api/articles/url', { method: 'POST', body: { url } });
    location.href = `/article?slug=${meta.slug}`;
  } finally { hint.textContent = ''; button.disabled = false; }
};

document.getElementById('upload').onclick = async () => {
  const f = document.getElementById('file').files[0];
  if (!f) return alert('先选择文件');
  const hint = document.getElementById('upload-hint');
  hint.textContent = '解析中…（论文可能需要几十秒）';
  const fd = new FormData();
  fd.append('file', f);
  try {
    const meta = await api('/api/articles', { method: 'POST', body: fd });
    location.href = `/article?slug=${meta.slug}`;
  } finally { hint.textContent = ''; }
};

load();
