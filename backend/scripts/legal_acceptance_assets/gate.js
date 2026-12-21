(() => {
  'use strict';

  const tokenMeta = document.querySelector('meta[name="acceptance-token"]');
  const TOKEN = tokenMeta ? tokenMeta.getAttribute('content') || '' : '';
  const form = document.getElementById('gate-form');
  const input = document.getElementById('gate-code');
  const button = document.getElementById('gate-submit');
  const errorBox = document.getElementById('gate-error');

  function showError(message) {
    if (!errorBox) return;
    if (!message) {
      errorBox.textContent = '';
      errorBox.classList.add('hidden');
      return;
    }
    errorBox.textContent = message;
    errorBox.classList.remove('hidden');
  }

  if (!form || !input || !button) return;

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    showError('');
    const code = input.value.trim();
    if (!code) {
      showError('Введите код доступа с экрана компьютера.');
      input.focus();
      return;
    }
    const previousLabel = button.textContent;
    button.disabled = true;
    button.textContent = 'Проверяю…';
    try {
      const response = await fetch('/api/unlock', {
        method: 'POST',
        cache: 'no-store',
        headers: {
          'Content-Type': 'application/json',
          'Accept': 'application/json',
          'X-Acceptance-Token': TOKEN
        },
        body: JSON.stringify({ code })
      });
      let data = {};
      try {
        data = await response.json();
      } catch (_error) {
        data = {};
      }
      if (response.ok && data.ok) {
        window.location.reload();
        return;
      }
      throw new Error(data.error || `Не удалось войти (HTTP ${response.status}).`);
    } catch (error) {
      const message = error && error.message ? error.message : String(error);
      showError(
        message.includes('Failed to fetch')
          ? 'Нет связи с порталом. Проверьте, что телефон в той же сети Wi-Fi, а портал запущен.'
          : message
      );
      input.select();
    } finally {
      button.disabled = false;
      button.textContent = previousLabel;
    }
  });

    if (document.readyState !== 'loading') input.focus();
    else window.addEventListener('DOMContentLoaded', () => input.focus());
})();
