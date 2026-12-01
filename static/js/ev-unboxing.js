(() => {
  const dialog = document.getElementById('unboxing-dialog');
  const video = dialog?.querySelector('[data-unboxing-video]');
  if (!video || typeof dialog.showModal !== 'function') return;
  const error = dialog.querySelector('[data-unboxing-error]');
  let opener;

  document.querySelectorAll('[data-unboxing-open]').forEach(link => {
    link.addEventListener('click', event => {
      // Preserve normal link behavior for opening in a new tab.
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      opener = link;
      dialog.querySelector('#unboxing-dialog-title').textContent = link.dataset.videoTitle;
      dialog.querySelector('[data-unboxing-direct]').href = link.href;
      dialog.showModal();
      document.querySelectorAll('video').forEach(other => {
        if (other !== video) other.pause();
      });
      if (video.src !== link.href) {
        video.poster = link.dataset.videoPoster || '';
        video.src = link.href;
        video.load();
      }
      error.hidden = true;
      video.play().catch(() => {
        // Native controls remain available if playback needs another tap.
        if (video.error) error.hidden = false;
      });
    });
  });
  dialog.querySelector('[data-unboxing-close]').addEventListener('click', () => dialog.close());
  dialog.addEventListener('click', event => {
    if (event.target !== dialog) return;
    const bounds = dialog.getBoundingClientRect();
    if (event.clientX < bounds.left || event.clientX > bounds.right ||
        event.clientY < bounds.top || event.clientY > bounds.bottom) dialog.close();
  });
  dialog.addEventListener('close', () => {
    video.pause();
    // Release the decoder and stop buffering when the dialog is dismissed.
    video.removeAttribute('src');
    video.load();
    opener?.focus();
  });
  video.addEventListener('error', () => { error.hidden = false; });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) video.pause();
  });
})();
