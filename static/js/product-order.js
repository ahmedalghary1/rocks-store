'use strict';

const form = document.getElementById('product-order');
const list = form.querySelector('.cp-ranks');
const save = form.querySelector('[type=submit]');
const bar = form.querySelector('.cp-savebar');
let drag;

function updateOrder(moved) {
  const ids = Array.from(list.children, row => row.dataset.id);
  form.elements.order.value = ids.join(',');
  save.disabled = form.elements.order.value === form.elements.original.value;
  bar.querySelector('[role=status]').textContent = moved
    ? 'الموضع ' + (ids.indexOf(moved.dataset.id) + 1) + ' من ' + ids.length : '';
}

list.addEventListener('click', event => {
  const button = event.target.closest('[data-step]');
  if (!button || drag) return;
  const row = button.closest('li');
  const up = button.dataset.step === '-1';
  const neighbor = up ? row.previousElementSibling : row.nextElementSibling;
  if (!neighbor) return;
  if (up) row.after(neighbor);
  else row.before(neighbor);
  button.focus({preventScroll: true});
  row.scrollIntoView({block: 'nearest', behavior: 'instant'});
  updateOrder(row);
});

function placeRow() {
  const {row, y} = drag;
  const center = element => element.getBoundingClientRect().top + element.offsetHeight / 2;
  let next = row.nextElementSibling;
  let prev = row.previousElementSibling;
  if (next && y >= center(next)) {
    while (next.nextElementSibling && y >= center(next.nextElementSibling)) next = next.nextElementSibling;
    next.after(row);
  } else if (prev && y <= center(prev)) {
    while (prev.previousElementSibling && y <= center(prev.previousElementSibling)) prev = prev.previousElementSibling;
    prev.before(row);
  }
}

function moveRow() {
  drag.frame = null;
  placeRow();
  const {row, y} = drag;
  row.style.transform = '';
  const offset = y - drag.grab - row.getBoundingClientRect().top;
  row.style.transform = 'translateY(' + offset + 'px)';
  const top = document.querySelector('.cp-topbar').getBoundingClientRect().bottom;
  const bottom = bar.getBoundingClientRect().top;
  const speed = y < top + 45 ? -12 : y > bottom - 45 ? 12 : 0;
  if (speed) {
    const start = window.scrollY;
    window.scrollBy({top: speed, behavior: 'instant'});
    if (window.scrollY !== start) drag.frame = requestAnimationFrame(moveRow);
  }
}

list.addEventListener('pointerdown', event => {
  if (drag || event.button !== 0 || !event.target.closest('.cp-grip')) return;
  const row = event.target.closest('li');
  list.setPointerCapture(event.pointerId);
  drag = {row, id: event.pointerId, y: event.clientY, before: row.nextElementSibling,
    grab: event.clientY - row.getBoundingClientRect().top};
  row.classList.add('is-moving');
  moveRow();
});

list.addEventListener('pointermove', event => {
  if (drag?.id !== event.pointerId) return;
  drag.y = event.clientY;
  if (drag.frame === null) drag.frame = requestAnimationFrame(moveRow);
});

function finish(event) {
  if (!drag || drag.id !== event.pointerId) return;
  cancelAnimationFrame(drag.frame);
  drag.row.style.transform = '';
  if (event.type === 'pointerup') {
    drag.y = event.clientY;
    placeRow();
  } else list.insertBefore(drag.row, drag.before);
  drag.row.classList.remove('is-moving');
  updateOrder(drag.row);
  drag = null;
}

for (const type of ['pointerup', 'pointercancel', 'lostpointercapture']) {
  list.addEventListener(type, finish);
}
