document.getElementById('form').onsubmit = async (e) => {
  e.preventDefault();
  const hint = document.getElementById('hint');
  hint.textContent = '';
  try {
    await api('/login', { method: 'POST', body: { username: document.getElementById('username').value, password: document.getElementById('password').value }, quiet: true });
  } catch (err) {
    hint.textContent = err.message;
    return;
  }
  const next = new URL(new URLSearchParams(location.search).get('next') || '/', location.origin);
  location.replace(next.origin === location.origin ? next.href : '/');
};
