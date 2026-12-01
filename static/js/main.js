const $ = (selector, scope = document) => scope.querySelector(selector);
const $$ = (selector, scope = document) => [...scope.querySelectorAll(selector)];
const isArabic = document.documentElement.lang === 'ar';
const t = (english, arabic) => isArabic ? arabic : english;
const csrf = () => {
  // WebViews can deny JavaScript access to cookies even when requests send them.
  try {
    const cookie = document.cookie.split(';').map(value => value.trim()).find(value => value.startsWith('csrftoken='));
    if (cookie) return decodeURIComponent(cookie.slice('csrftoken='.length));
  } catch { /* Use Django's masked token from the page instead. */ }
  return document.body.dataset.csrfToken || $('[name="csrfmiddlewaretoken"]')?.value || '';
};
const escapeHtml = value => String(value).replace(/[&<>'"]/g, char => ({ '&':'&amp;', '<':'&lt;', '>':'&gt;', "'":'&#39;', '"':'&quot;' })[char]);
const renderIcons = (root = document) => window.lucide?.createIcons({ root, attrs: { 'stroke-width': 1.8, 'aria-hidden': 'true' } });
const iconMarkup = (name) => `<i data-lucide="${name}" aria-hidden="true"></i>`;
const sendRequest = async (url, options = {}, format = 'json') => {
  const controller = typeof AbortController === 'function' ? new AbortController() : null;
  const timeout = controller ? setTimeout(() => controller.abort(), 15000) : null;
  try {
    const response = await fetch(url, {
      ...options, mode: 'same-origin', credentials: 'same-origin',
      ...(controller ? { signal: controller.signal } : {}),
    });
    let data;
    try {
      data = await response[format]();
    } catch {
      // A proxy/CSRF HTML error page must not appear as a JSON syntax error.
      throw new Error(t('The store could not process the request. Please try again.', 'تعذر تنفيذ الطلب. يرجى المحاولة مرة أخرى.'));
    }
    return { response, data };
  } catch (error) {
    if (controller?.signal.aborted) {
      throw new Error(t('The connection timed out. Please try again.', 'انتهت مهلة الاتصال. حاول مرة أخرى.'));
    }
    throw error;
  } finally {
    clearTimeout(timeout);
  }
};
let mutationPending = Promise.resolve();
const requestData = (url, options = {}, format = 'json') => {
  if (/^(GET|HEAD|OPTIONS)$/i.test(options.method || 'GET')) return sendRequest(url, options, format);
  const run = async () => {
    const send = token => {
      // Django checks the form field before the header. Refresh both so a
      // prefetched page or a back/forward restoration cannot submit an old token.
      if (options.body instanceof FormData) options.body.set('csrfmiddlewaretoken', token);
      return sendRequest(url, {
        ...options, cache: 'no-store',
        headers: { ...options.headers, 'X-CSRFToken': token },
      }, format);
    };
    let result = await send(csrf());
    const sessionUrl = document.body.dataset.sessionUrl;
    if (result.response.status === 403 && result.data.code === 'csrf_failed' && sessionUrl) {
      const fresh = await sendRequest(sessionUrl, { cache: 'no-store' });
      if (!fresh.response.ok || !fresh.data.csrfToken) throw new Error(fresh.data.message || t('Please reload the page and try again.', 'يرجى تحديث الصفحة والمحاولة مرة أخرى.'));
      const token = fresh.data.csrfToken;
      document.body.dataset.csrfToken = token;
      $$('[name="csrfmiddlewaretoken"]').forEach(input => { input.value = token; });
      // Only an explicit CSRF rejection is safe to retry: the view did not run.
      result = await send(token);
    }
    return result;
  };
  // Serialize session writes, including the first cart/wishlist click. Without
  // this, simultaneous first requests can create separate guest sessions.
  const pending = mutationPending.then(run);
  mutationPending = pending.catch(() => {});
  return pending;
};
const parseLocalizedNumber = value => {
  let normalized = String(value ?? '').trim()
    .replace(/[٠-٩]/g, digit => String('٠١٢٣٤٥٦٧٨٩'.indexOf(digit)))
    .replace(/٬/g, '')
    .replace(/٫/g, '.');
  normalized = normalized.includes('.') ? normalized.replace(/,/g, '') : normalized.replace(',', '.');
  return Number(normalized);
};
const upgradeLegacyIcons = () => {
  $$('.product-art span').forEach(el => { const name = el.textContent.trim(); if (!el.querySelector('[data-lucide]') && /^[a-z-]+$/.test(name)) el.innerHTML = iconMarkup(name); });
  $$('.zoom-btn').forEach(el => { el.innerHTML = iconMarkup('zoom-in'); });
  $$('.filter-toggle').forEach(el => { el.innerHTML = `${iconMarkup('sliders-horizontal')}<span>${t('Filters', 'الفلاتر')}</span>`; });
  $$('.filter-close,.modal-close').forEach(el => { el.innerHTML = iconMarkup('x'); });
  $$('.remove-item').forEach(el => { el.innerHTML = iconMarkup('trash-2'); });
  $$('.secondary-actions [data-wishlist]').forEach(el => { el.innerHTML = `${iconMarkup('heart')}<span>${t('Add to wishlist', 'أضف إلى المفضلة')}</span>`; });
  const trustIcons = ['shield-check', 'refresh-cw', 'badge-check'];
  $$('.purchase-trust span').forEach((el, index) => { el.textContent = el.textContent.replace(/^[◇↺▣]\s*/, ''); el.insertAdjacentHTML('afterbegin', iconMarkup(trustIcons[index] || 'check')); });
  $$('.empty-state>span').forEach(el => { el.innerHTML = iconMarkup(el.closest('.wishlist-page') ? 'heart' : 'package'); });
};
upgradeLegacyIcons();

// Lucide is a large, non-critical enhancement. Fetch it only after the page and
// its LCP image have finished loading so it cannot compete for mobile bandwidth.
const loadIconLibrary = () => {
  if (window.lucide) { renderIcons(); return; }
  const source = document.body.dataset.iconLibrary;
  if (!source || document.querySelector('script[data-lucide-library]')) return;
  const script = document.createElement('script');
  script.src = source;
  script.dataset.lucideLibrary = '';
  script.onload = () => renderIcons();
  document.head.append(script);
};
addEventListener('load', () => {
  if ('requestIdleCallback' in window) requestIdleCallback(loadIconLibrary, { timeout: 1200 });
  else setTimeout(loadIconLibrary, 1);
}, { once: true });

const header = $('#siteHeader');
const updateHeader = () => header?.classList.toggle('scrolled', scrollY > 24);
let headerUpdateQueued = false;
const queueHeaderUpdate = () => {
  if (headerUpdateQueued) return;
  headerUpdateQueued = true;
  requestAnimationFrame(() => { updateHeader(); headerUpdateQueued = false; });
};
addEventListener('scroll', queueHeaderUpdate, { passive: true });
queueHeaderUpdate();

const drawer = $('.mobile-drawer');
const toggleDrawer = open => {
  drawer?.classList.toggle('open', open); drawer?.setAttribute('aria-hidden', String(!open));
  $('.menu-toggle')?.setAttribute('aria-expanded', String(open)); document.body.style.overflow = open ? 'hidden' : '';
};
toggleDrawer(false);
$('.menu-toggle')?.addEventListener('click', () => toggleDrawer(true));
$('.drawer-close')?.addEventListener('click', () => toggleDrawer(false));

const searchOverlay = $('#searchOverlay');
const toggleSearch = open => {
  searchOverlay?.classList.toggle('open', open); searchOverlay?.setAttribute('aria-hidden', String(!open));
  document.body.style.overflow = open ? 'hidden' : '';
  if (open) setTimeout(() => $('#liveSearch')?.focus(), 100);
};
$$('[data-search-open]').forEach(button => button.addEventListener('click', () => toggleSearch(true)));
$$('[data-search-close]').forEach(button => button.addEventListener('click', () => toggleSearch(false)));

let searchTimer;
$('#liveSearch')?.addEventListener('input', event => {
  clearTimeout(searchTimer); const input = event.currentTarget; const target = $('#searchResults');
  searchTimer = setTimeout(async () => {
    if (input.value.trim().length < 2) { target.innerHTML = `<p>${t('Enter at least two characters to search.', 'أدخل حرفين على الأقل للبحث.')}</p>`; return; }
    target.innerHTML = `<p>${t('Searching the ROCKS collection…', 'جارٍ البحث في منتجات ROCKS…')}</p>`;
    try {
      const { response, data } = await requestData(`${input.dataset.url}?q=${encodeURIComponent(input.value)}`);
      if (!response.ok) throw new Error('Search request failed');
      target.innerHTML = data.results.length ? data.results.map(item => `<a class="search-result" href="${escapeHtml(item.url)}"><span><b>${escapeHtml(item.name)}</b><small>${escapeHtml(item.category)}</small></span><strong>${item.price ? Number(item.price).toLocaleString(isArabic ? 'ar-EG' : 'en-EG') : ''} ${item.price ? t('EGP', 'ج.م') : ''}</strong></a>`).join('') : `<div class="empty-search"><b>${t('No matching products', 'لا توجد منتجات مطابقة')}</b><p>${t('Try a shorter product name or search by SKU.', 'جرّب اسمًا أقصر أو ابحث برمز المنتج.')}</p></div>`;
    } catch { target.innerHTML = `<p>${t('Search is unavailable right now. Please try again.', 'البحث غير متاح حاليًا. يرجى المحاولة مرة أخرى.')}</p>`; }
  }, 280);
});

const toast = message => {
  const el = document.createElement('div'); el.className = 'toast'; el.textContent = message;
  $('#toastStack').append(el); setTimeout(() => el.remove(), 3200);
};
setTimeout(() => $$('.toast').forEach(el => el.remove()), 3800);

$$('.ajax-cart').forEach(form => form.addEventListener('submit', async event => {
  event.preventDefault(); const button = $('button[type=submit]', form); button.disabled = true;
  try {
    const { response, data } = await requestData(form.action, { method: 'POST', body: new FormData(form), headers: { 'X-Requested-With': 'XMLHttpRequest' } });
    if (!response.ok) throw new Error(data.message || 'Could not add this product.');
    $$('[data-cart-count]').forEach(el => el.textContent = data.count); toast(data.message);
    button.animate?.([{ transform: 'scale(.9)' }, { transform: 'scale(1.08)' }, { transform: 'scale(1)' }], { duration: 380 });
  } catch (error) { toast(error.message || 'Could not add this product. Please try again.'); } finally { button.disabled = false; }
}));

const formatMoney = value => `${Number(value).toLocaleString(isArabic ? 'ar-EG' : 'en-EG', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${t('EGP', 'ج.م')}`;
let cartUpdatePending = Promise.resolve();
const updateCartForm = form => {
  const runUpdate = async () => {
    const input = $('[data-cart-qty-input]', form);
    const buttons = $$('button', form);
    buttons.forEach(button => { button.disabled = true; });
    try {
      const { response, data } = await requestData(form.action, {
        method: 'POST', body: new FormData(form),
        headers: { 'X-Requested-With': 'XMLHttpRequest' },
      });
      if (!response.ok) throw new Error(data.message || 'Could not update the quantity.');
      input.value = data.quantity;
      const line = form.closest('.cart-item');
      const lineTotal = $('[data-cart-line-total]', line);
      if (lineTotal) lineTotal.textContent = formatMoney(data.item_total);
      $$('[data-cart-count]').forEach(el => { el.textContent = data.count; });
      const itemsCount = $('[data-cart-items-count]');
      if (itemsCount) itemsCount.textContent = data.count;
      const subtotal = $('[data-cart-subtotal]');
      const shipping = $('[data-cart-shipping]');
      const discount = $('[data-cart-discount]');
      const discountRow = $('[data-cart-discount-row]');
      const total = $('[data-cart-total]');
      const couponSaving = $('[data-coupon-saving]');
      if (subtotal) subtotal.textContent = formatMoney(data.subtotal);
      if (shipping) shipping.textContent = Number(data.shipping) ? formatMoney(data.shipping) : t('Free', 'مجانًا');
      if (discount) discount.textContent = `-${formatMoney(data.discount)}`;
      if (discountRow) discountRow.hidden = !Number(data.discount);
      if (couponSaving) couponSaving.textContent = formatMoney(data.discount);
      if (total) total.textContent = formatMoney(data.total);
    } catch (error) {
      toast(error.message || 'Could not update the quantity.');
    } finally {
      buttons.forEach(button => { button.disabled = false; });
    }
  };
  cartUpdatePending = cartUpdatePending.catch(() => {}).then(runUpdate);
  return cartUpdatePending;
};
$$('[data-cart-update]').forEach(form => {
  const input = $('[data-cart-qty-input]', form);
  form.addEventListener('submit', event => { event.preventDefault(); updateCartForm(form); });
  $('[data-cart-qty-minus]', form)?.addEventListener('click', () => {
    input.value = Math.max(Number(input.min || 1), Number(input.value || 1) - 1);
    updateCartForm(form);
  });
  $('[data-cart-qty-plus]', form)?.addEventListener('click', () => {
    input.value = Math.min(Number(input.max || Infinity), Number(input.value || 1) + 1);
    updateCartForm(form);
  });
  input?.addEventListener('change', () => {
    input.value = Math.min(Number(input.max || Infinity), Math.max(Number(input.min || 1), Number(input.value || 1)));
    updateCartForm(form);
  });
});
$('.cart-checkout-link')?.addEventListener('click', async event => {
  event.preventDefault();
  const target = event.currentTarget.href;
  await cartUpdatePending.catch(() => {});
  window.location.assign(target);
});

$$('[data-wishlist]').forEach(button => button.addEventListener('click', async () => {
  button.disabled = true;
  try {
    const { response, data } = await requestData(button.dataset.url, { method: 'POST', headers: { 'X-Requested-With': 'XMLHttpRequest' } });
    if (!response.ok) throw new Error(data.message || t('Could not update your wishlist.', 'تعذر تحديث المفضلة.'));
    button.classList.toggle('active', data.active); button.setAttribute('aria-pressed', String(data.active));
    toast(data.active ? t('Product added to wishlist.', 'تمت إضافة المنتج إلى المفضلة.') : t('Product removed from wishlist.', 'تمت إزالة المنتج من المفضلة.'));
  } catch (error) { toast(error.message || t('Could not update your wishlist.', 'تعذر تحديث المفضلة.')); }
  finally { button.disabled = false; }
}));

const modal = $('#quickModal');
const quickContent = $('#quickContent');
const toggleQuickModal = open => {
  if (!modal) return;
  modal.classList.toggle('open', open);
  modal.setAttribute('aria-hidden', String(!open));
};
$$('[data-quick]').forEach(button => button.addEventListener('click', async () => {
  if (!modal || !quickContent) return;
  quickContent.innerHTML = `<p>${t('Loading product details…', 'جارٍ تحميل تفاصيل المنتج…')}</p>`;
  toggleQuickModal(true);
  try {
    const { response, data: html } = await requestData(button.dataset.quick, { headers: { 'X-Requested-With': 'XMLHttpRequest' } }, 'text');
    if (!response.ok) throw new Error(`Quick view request failed: ${response.status}`);
    quickContent.innerHTML = html;
    renderIcons(quickContent);
    const form = $('.ajax-cart', quickContent);
    if (form) form.addEventListener('submit', async event => {
      event.preventDefault();
      try {
        const { response, data } = await requestData(form.action, { method:'POST', body:new FormData(form), headers:{'X-Requested-With':'XMLHttpRequest'} });
        if (!response.ok) throw new Error(`Cart request failed: ${response.status}`);
        $$('[data-cart-count]').forEach(el => el.textContent = data.count);
        toast(data.message);
        toggleQuickModal(false);
      } catch {
        toast(t('Could not add this product to the cart.', 'تعذر إضافة هذا المنتج إلى السلة.'));
      }
    });
  } catch {
    quickContent.innerHTML = `<div class="empty-state"><h2>${t('Unable to load product', 'تعذر تحميل المنتج')}</h2><p>${t('Please try again in a moment.', 'يرجى المحاولة مرة أخرى بعد قليل.')}</p></div>`;
  }
}));
$('.modal-close')?.addEventListener('click', () => toggleQuickModal(false));
modal?.addEventListener('click', event => { if (event.target === modal) toggleQuickModal(false); });

$('.filter-toggle')?.addEventListener('click', () => $('.filters')?.classList.add('open'));
$('.filter-close')?.addEventListener('click', () => $('.filters')?.classList.remove('open'));
const stepQuantity = (input, step) => {
  const minimum = Number(input.min) || 1;
  const maximum = input.max === '' ? Infinity : Number(input.max);
  const current = Number.parseInt(input.value, 10) || minimum;
  input.value = Math.max(minimum, Math.min(maximum, current + step));
};
$$('[data-qty-minus]').forEach(button => button.addEventListener('click', () => stepQuantity(button.nextElementSibling, -1)));
$$('[data-qty-plus]').forEach(button => button.addEventListener('click', () => stepQuantity(button.previousElementSibling, 1)));
$$('[data-tab]').forEach(button => button.addEventListener('click', () => { $$('.tab-buttons button,.tab-panel').forEach(el => el.classList.remove('active')); button.classList.add('active'); $(`#${button.dataset.tab}`).classList.add('active'); }));
const variantControls = $$('[data-variant-select], [data-variant-option]');
variantControls.forEach(control => control.addEventListener('change', event => {
  const option = event.currentTarget.matches('select') ? event.currentTarget.selectedOptions[0] : event.currentTarget;
  const form = $('#detail-cart-form'); const quantity = $('input[name=quantity]', form); const submit = $('button[type=submit]', form);
  const selected = Boolean(option?.value); const stock = parseLocalizedNumber(option?.dataset.stock || 0);
  if (quantity && selected) { quantity.max = stock; quantity.value = Math.min(Number(quantity.value), stock); }
  const price = parseLocalizedNumber(option?.dataset.price);
  if ($('[data-product-price]') && selected) $('[data-product-price]').textContent = price.toLocaleString(isArabic ? 'ar-EG' : 'en-EG', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  if ($('[data-product-sku]') && selected) $('[data-product-sku]').textContent = option.dataset.sku;
  if ($('[data-mobile-price]') && selected) $('[data-mobile-price]').textContent = price.toLocaleString(isArabic ? 'ar-EG' : 'en-EG', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  if (selected) {
    $$('[data-variant-price-reveal]').forEach(element => { element.hidden = false; });
    $$('[data-variant-price-prompt]').forEach(element => { element.hidden = true; });
  }
  if ($('[data-mobile-variant]')) $('[data-mobile-variant]').value = option?.value || '';
  if (submit) submit.disabled = !selected || stock < 1;
  const mobileSubmit = $('.mobile-add button[type=submit]'); if (mobileSubmit) mobileSubmit.disabled = !selected || stock < 1;
  $$('.price--hero del, .price--hero em').forEach(element => { element.hidden = selected; });
}));
const galleryButtons = $$('[data-gallery-image]');
galleryButtons.forEach((button, index) => {
  button.setAttribute('aria-pressed', String(index === 0));
  button.addEventListener('click', () => {
  const image = $('[data-main-image] img'); if (!image) return;
  image.src = button.dataset.galleryImage; image.alt = button.dataset.galleryAlt || image.alt;
  galleryButtons.forEach(item => item.setAttribute('aria-pressed', String(item === button)));
  if ($('[data-gallery-index]')) $('[data-gallery-index]').textContent = String(index + 1);
  $('[data-main-image]')?.classList.remove('zoomed');
  $('.zoom-btn')?.setAttribute('aria-pressed', 'false');
  });
});
const galleryExpand = $('[data-gallery-expand]');
if (galleryExpand && galleryButtons.length > 4) {
  const setExpanded = expanded => {
    const selected = galleryButtons.findIndex(button => button.getAttribute('aria-pressed') === 'true');
    const visible = new Set([0, 1, 2, selected >= 4 ? selected : 3]);
    galleryButtons.forEach((button, index) => { button.hidden = !expanded && !visible.has(index); });
    galleryExpand.setAttribute('aria-expanded', String(expanded));
    galleryExpand.textContent = expanded ? galleryExpand.dataset.collapseLabel : `${galleryExpand.dataset.expandLabel} (${galleryButtons.length})`;
  };
  setExpanded(false);
  galleryExpand.hidden = false;
  galleryExpand.addEventListener('click', () => setExpanded(galleryExpand.getAttribute('aria-expanded') !== 'true'));
}
const purchaseForm = $('#detail-cart-form');
const mobilePurchase = $('.mobile-add');
if (purchaseForm && mobilePurchase && 'IntersectionObserver' in window) {
  const purchaseObserver = new IntersectionObserver(entries => {
    mobilePurchase.hidden = entries[0].isIntersecting;
  }, {threshold: .25});
  purchaseObserver.observe(purchaseForm);
}
$('.zoom-btn')?.addEventListener('click', event => {
  const target = $('[data-main-image]'); const zoomed = target?.classList.toggle('zoomed');
  event.currentTarget.setAttribute('aria-pressed', String(Boolean(zoomed)));
});
const submitOnceButtons = $$('[data-submit-once]');
submitOnceButtons.forEach(button => {
  button.dataset.originalMarkup = button.innerHTML;
  button.closest('form')?.addEventListener('submit', () => {
    button.disabled = true;
    button.setAttribute('aria-busy', 'true');
    button.textContent = t('Confirming order…', 'جارٍ تأكيد الطلب…');
  });
});
// Back/forward cache can restore the checkout DOM exactly as it was while the
// request was leaving, including a disabled submit button.
addEventListener('pageshow', () => submitOnceButtons.forEach(button => {
  button.disabled = false;
  button.removeAttribute('aria-busy');
  if (button.dataset.originalMarkup) button.innerHTML = button.dataset.originalMarkup;
  renderIcons(button);
}));

// Motion is progressive enhancement in motion.js without external engines.
// Keep legacy reveal-marked content visible if that enhancement cannot load.
$$('.reveal').forEach(element => element.classList.add('visible'));
document.documentElement.classList.add('page-ready');
addEventListener('keydown', event => { if (event.key === 'Escape') { toggleSearch(false); toggleDrawer(false); toggleQuickModal(false); } });
