const bookDialog = document.querySelector('#book-detail');

document.querySelectorAll('[data-book]').forEach((button) => {
  button.addEventListener('click', () => {
    const { title, author, cover, description } = button.dataset;
    bookDialog.querySelector('#modal-title').textContent = title;
    bookDialog.querySelector('#modal-author').textContent = author || 'Autor unbekannt';
    bookDialog.querySelector('#modal-description').textContent = description || 'Kein Klappentext vorhanden.';
    const image = bookDialog.querySelector('#modal-cover');
    image.hidden = !cover;
    if (cover) image.src = cover;
    else image.removeAttribute('src');
    bookDialog.showModal();
  });
});

bookDialog.addEventListener('click', (event) => {
  if (event.target === bookDialog) bookDialog.close();
});

document.querySelectorAll('[data-toggle-details]').forEach((button) => {
  button.addEventListener('click', () => {
    const section = document.getElementById(button.getAttribute('aria-controls'));
    section.hidden = !section.hidden;
    button.setAttribute('aria-expanded', String(!section.hidden));
    button.textContent = section.hidden ? 'Details anzeigen' : 'Details ausblenden';
  });
});

const copyButton = document.querySelector('[data-copy]');
copyButton?.addEventListener('click', async () => {
  const input = document.querySelector('[data-share]');
  const status = document.querySelector('[data-copy-status]');
  try {
    await navigator.clipboard.writeText(input.value);
    status.textContent = 'Kopiert.';
  } catch {
    input.select();
    status.textContent = 'Der Link ist zum Kopieren markiert.';
  }
});

document.querySelectorAll('[data-cover-image]').forEach((image) => {
  const showFallback = () => {
    image.hidden = true;
    image.nextElementSibling.hidden = false;
  };
  image.addEventListener('error', showFallback);
  if (image.complete && !image.naturalWidth) showFallback();
});
bookDialog.querySelector('#modal-cover').addEventListener('error', (event) => {
  event.currentTarget.hidden = true;
});
