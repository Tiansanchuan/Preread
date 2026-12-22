const STATE_ZH = { new: '新词', learning: '正在学', known: '会了', ignored: '不学' };
const TYPE_ZH = { word: '单词', phrase: '短语', sense: '义项' };

async function api(path, opts = {}) {
  const { quiet, ...init } = opts;
  if (opts.body && !(opts.body instanceof FormData)) {
    init.body = JSON.stringify(opts.body);
    init.headers = { 'Content-Type': 'application/json' };
  }
  const r = await fetch(path, init);
  if (r.status === 401 && !['/login', '/oauth/authorize'].includes(location.pathname)) {
    location.href = '/login?next=' + encodeURIComponent(location.pathname + location.search);
    throw new Error('请先登录');
  }
  if (!r.ok) {
    let msg = await r.text();
    try { msg = JSON.parse(msg).detail || msg; } catch (_) {}
    if (!quiet) alert('出错了：' + msg);
    throw new Error(msg);
  }
  return r.json();
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith('on')) node[k] = v; else node.setAttribute(k, v === true ? '' : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

// iOS Safari sometimes stays silent: a speak() right after cancel() can be dropped, the synthesizer can stay
// stuck "speaking" or paused after the page was in the background, and an utterance nothing holds can be
// collected. So: cancel only what is playing, resume, keep a reference, and if it has not started within
// a second, reset and say it once more (mcp_card.html has the same code).
let speaking = null;
function speak(text) {
  const s = window.speechSynthesis;
  if (!s) return;
  const say = (retry) => {
    const u = new SpeechSynthesisUtterance(text);
    u.lang = 'en-US';
    speaking = u;
    if (retry || s.speaking || s.pending) s.cancel();
    s.resume();
    s.speak(u);
    if (!retry) {
      let started = false;
      u.onstart = () => { started = true; };
      setTimeout(() => { if (!started && speaking === u) say(true); }, 1000);
    }
  };
  try { say(false); } catch (_) {}
}

function nav(active) {
  const links = [['/', '文章', 'index'], ['/review', '复习', 'review'], ['/vocab', '词库', 'vocab'], ['/calibrate', '词汇测试', 'calibrate'], ['/settings', '设置', 'settings']];
  document.getElementById('nav').append(...links.map(([href, label, key]) =>
    el('a', { href, class: key === active ? 'on' : null }, label)));
}
