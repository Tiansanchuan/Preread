document.getElementById('form').onsubmit = async (e) => {
  e.preventDefault();
  const hint = document.getElementById('hint');
  hint.textContent = '';
  try {
    const r = await api('/oauth/authorize' + location.search,
      { method: 'POST', body: { username: document.getElementById('username').value, password: document.getElementById('password').value }, quiet: true });
    location.replace(r.redirect);
  } catch (err) {
    hint.textContent = err.message;
  }
};
