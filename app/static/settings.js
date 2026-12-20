nav('settings');
const box = document.getElementById('box');
const failed = new URLSearchParams(location.search).get('error');
if (failed) history.replaceState(null, '', '/settings');
let signingIn = null; // provider id, while the user is signing in

const post = (path, body) => api(path, { method: 'POST', body });

async function choose(provider, model = '') {
  await api('/api/ai', { method: 'PUT', body: { provider, model } });
  load();
}

async function login(p, area) {
  const r = await post('/api/ai/login', { provider: p.id });
  signingIn = p.id;
  if (!r.url) return area.replaceChildren(el('p', { class: 'hint' }, '请在刚打开的浏览器页面里登录，完成后回到这里。'));
  const pasted = el('input', { placeholder: 'http://127.0.0.1:1455/auth/callback?…', size: 40 });
  area.replaceChildren(el('div', {},
    el('p', {}, el('a', { href: r.url, target: '_blank', rel: 'noopener' }, '打开 ChatGPT 授权页'),
      el('span', { class: 'hint' }, '（10 分钟内有效；想换账号登录，可以把链接复制到无痕窗口）')),
    r.paste ? el('p', { class: 'hint' }, '允许之后，浏览器会跳到一个打不开的页面，这是正常的：把它的完整网址复制到这里。') : null,
    r.paste ? el('p', {}, pasted, ' ', el('button', {
      onclick: async () => { await post('/api/ai/callback', { url: pasted.value }); signingIn = null; load(); },
    }, '完成登录')) : null));
}

async function logout(p) {
  if (!confirm('退出 ChatGPT 登录？')) return;
  await post('/api/ai/logout', { provider: p.id });
  load();
}

function card(p, current) {
  const area = el('div', {});
  const modelName = (m) => (m === 'auto' ? '自动（短语用 opus，其余用 sonnet）' : m);
  const state = p.ready ? `已登录 ${p.account}` : p.installed ? '未登录' : '这台机器没有安装 Claude Code';
  return el('div', { class: 'card' },
    el('label', {}, el('input', { type: 'radio', name: 'ai', checked: p.id === current, onchange: () => choose(p.id) }), ' ', el('b', {}, p.name)),
    el('p', { class: 'hint' }, state, p.error ? `。${p.error}` : ''),
    p.ready ? el('p', {}, '模型 ', el('select', { onchange: (e) => choose(p.id, e.target.value) },
      p.models.map((m) => el('option', { value: m, selected: m === p.model }, modelName(m))))) : null,
    el('p', { class: 'actions' },
      p.installed && !p.ready ? el('button', { class: 'primary', onclick: () => login(p, area) }, `登录 ${p.name}`) : null,
      p.ready && p.id === 'chatgpt' ? el('button', { onclick: () => logout(p) }, '退出登录') : null,
      p.ready && p.id === 'chatgpt' ? el('a', { href: 'https://chatgpt.com/settings/usage', target: '_blank', rel: 'noopener' }, '管理用量') : null),
    area);
}

async function load() {
  const d = await api('/api/ai', { quiet: true }).catch((e) => { box.textContent = e.message; });
  if (!d) return;
  if (d.providers.some((p) => p.id === signingIn && p.ready)) signingIn = null;
  box.replaceChildren(...(failed ? [el('p', {}, `登录没有完成：${failed}`)] : []), ...d.providers.map((p) => card(p, d.provider)));
}

async function showUser() {
  const { user } = await api('/api/me');
  if (!user) return; // no login on this server
  document.getElementById('me').append(`当前用户：${user} `, el('button', {
    onclick: async () => { await post('/logout'); location.href = '/login'; },
  }, '退出'));
}

// Back from the sign-in page: show the new state, but keep the link while it is still needed.
window.addEventListener('focus', async () => {
  if (!signingIn) return;
  const d = await api('/api/ai', { quiet: true }).catch(() => null);
  if (d && d.providers.some((p) => p.id === signingIn && p.ready)) load();
});
showUser();
load();
