(() => {
  const card = document.getElementById('welcome-card');
  const choiceKey = 'modelguard-welcome-choice-v1';
  if (!card) return;

  try {
    if (!localStorage.getItem(choiceKey)) card.hidden = false;
  } catch {
    card.hidden = false;
  }

  const remember = (choice) => {
    try { localStorage.setItem(choiceKey, choice); } catch { /* session can continue without storage */ }
    card.hidden = true;
  };
  document.getElementById('welcome-look')?.addEventListener('click', () => remember('look'));
  document.getElementById('welcome-start')?.addEventListener('click', () => remember('start'));
})();
