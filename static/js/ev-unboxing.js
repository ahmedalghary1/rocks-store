(() => {
  const pauseOthers = current => {
    document.querySelectorAll('video').forEach(other => {
      if (other !== current) other.pause();
    });
  };
  document.querySelectorAll('[data-inline-video-shell]').forEach(shell => {
    const player = shell.querySelector('[data-inline-product-video]');
    const play = shell.querySelector('[data-inline-product-play]');
    if (!player || !play) return;
    const card = shell.closest?.('article');
    const duration = card?.querySelector('[data-video-duration]');
    const status = card?.querySelector('[data-inline-video-status]');
    const error = card?.querySelector('[data-inline-video-error]');
    const isArabic = document.documentElement?.lang === 'ar';
    const clearStatus = () => { if (status) status.textContent = ''; };
    play.hidden = false;
    play.addEventListener('click', () => {
      if (error) error.hidden = true;
      pauseOthers(player);
      player.play().catch(() => {
        play.hidden = true;
        if (error && player.error) error.hidden = false;
        clearStatus();
      });
    });
    player.addEventListener('play', () => {
      play.hidden = true;
      pauseOthers(player);
    });
    const syncMetadata = () => {
      if (player.videoWidth && player.videoHeight) {
        shell.style.setProperty('--video-ratio', String(player.videoWidth / player.videoHeight));
      }
      if (duration && Number.isFinite(player.duration)) {
        const seconds = Math.ceil(player.duration);
        duration.textContent = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
        duration.hidden = false;
      }
    };
    player.addEventListener('loadedmetadata', syncMetadata);
    if (player.readyState >= 1) syncMetadata();
    player.addEventListener('waiting', () => {
      if (status && !player.paused) status.textContent = isArabic ? 'جارٍ تشغيل الفيديو…' : 'Loading video…';
    });
    player.addEventListener('playing', clearStatus);
    player.addEventListener('pause', clearStatus);
    player.addEventListener('error', () => {
      if (error) error.hidden = false;
      play.hidden = true;
      clearStatus();
    });
    if ('IntersectionObserver' in window) {
      const observer = new IntersectionObserver(entries => {
        if (!entries[0].isIntersecting) player.pause();
      }, {threshold: .05});
      observer.observe(player);
    }
    document.addEventListener('visibilitychange', () => {
      if (document.hidden) player.pause();
    });
  });
  const dialog = document.getElementById('unboxing-dialog');
  const video = dialog?.querySelector('[data-unboxing-video]');
  if (!video || typeof dialog.showModal !== 'function') return;
  const error = dialog.querySelector('[data-unboxing-error]');
  let opener;
  const fitVideo = ratio => {
    if (Number.isFinite(ratio) && ratio > 0) {
      dialog.style.setProperty('--video-ratio', String(ratio));
    }
  };

  document.querySelectorAll('[data-unboxing-open]').forEach(link => {
    link.addEventListener('click', event => {
      // Preserve normal link behavior for opening in a new tab.
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      opener = link;
      dialog.querySelector('#unboxing-dialog-title').textContent = link.dataset.videoTitle;
      dialog.querySelector('[data-unboxing-direct]').href = link.href;
      fitVideo(Number(link.dataset.videoRatio) || 9 / 16);
      dialog.showModal();
      pauseOthers(video);
      if (video.src !== link.href) {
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
  video.addEventListener('loadedmetadata', () => {
    fitVideo(video.videoWidth / video.videoHeight);
  });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) video.pause();
  });
})();
