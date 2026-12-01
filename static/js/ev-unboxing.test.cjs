const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

test('video loads only on click, switches files, and releases media on close', async () => {
  const events = () => ({handlers: {}, addEventListener(name, fn) { this.handlers[name] = fn; }});
  const video = {...events(), src: '', loads: 0, pauses: 0,
    load() { this.loads++; }, pause() { this.pauses++; },
    play() { return Promise.resolve(); }, removeAttribute(name) { if (name === 'src') this.src = ''; }};
  const background = {pauses: 0, pause() { this.pauses++; }};
  const error = {hidden: true};
  const heading = {};
  const direct = {};
  const close = events();
  const properties = {};
  const dialog = {...events(), style: {setProperty(name, value) { properties[name] = value; }}, open: false, showModal() { this.open = true; },
    close() { this.open = false; this.handlers.close(); },
    querySelector(selector) { return ({'[data-unboxing-video]': video, '[data-unboxing-error]': error,
      '#unboxing-dialog-title': heading, '[data-unboxing-direct]': direct, '[data-unboxing-close]': close})[selector]; }};
  const links = [1, 2].map(i => ({...events(), href: `https://example.com/${i}.mp4`,
    dataset: {videoTitle: `Video ${i}`, videoRatio: String(480 / 848)}, focus() { this.focused = true; }}));
  const document = {...events(), getElementById() { return dialog; },
    querySelectorAll(selector) { return selector === 'video' ? [background, video] : selector === '[data-unboxing-open]' ? links : []; }};
  vm.runInNewContext(fs.readFileSync(`${__dirname}/ev-unboxing.js`, 'utf8'), {document, window: {}});
  assert.equal(video.loads, 0);
  assert.equal(video.src, '');
  let prevented = false;
  links[0].handlers.click({preventDefault() { prevented = true; }});
  assert.equal(prevented, true);
  assert.equal(video.src, links[0].href);
  assert.equal(heading.textContent, 'Video 1');
  assert.equal(Number(properties['--video-ratio']), 480 / 848);
  video.videoWidth = 1920;
  video.videoHeight = 1080;
  video.handlers.loadedmetadata();
  assert.equal(Number(properties['--video-ratio']), 1920 / 1080);
  assert.equal(background.pauses, 1);
  close.handlers.click();
  assert.equal(video.src, '');
  assert.equal(dialog.open, false);
  assert.equal(links[0].focused, true);
  links[1].handlers.click({preventDefault() {}});
  assert.equal(video.src, links[1].href);
  assert.equal(direct.href, links[1].href);
  document.hidden = true;
  document.handlers.visibilitychange();
  assert.ok(video.pauses >= 2);
  video.handlers.error();
  assert.equal(error.hidden, false);
});

test('product video plays inline on the first click without opening a dialog', async () => {
  const events = () => ({handlers: {}, addEventListener(name, fn) { this.handlers[name] = fn; }});
  const play = {...events(), hidden: true};
  const properties = {};
  const player = {...events(), plays: 0, pauses: 0, videoWidth: 480, videoHeight: 848,
    play() { this.plays++; this.handlers.play(); return Promise.resolve(); },
    pause() { this.pauses++; }};
  const other = {pauses: 0, pause() { this.pauses++; }};
  const shell = {style: {setProperty(key, value) { properties[key] = value; }},
    querySelector(selector) { return selector === '[data-inline-product-video]' ? player : play; }};
  const document = {...events(), getElementById() { return null; },
    querySelectorAll(selector) { return selector === '[data-inline-video-shell]' ? [shell] : selector === 'video' ? [player, other] : []; }};
  vm.runInNewContext(fs.readFileSync(`${__dirname}/ev-unboxing.js`, 'utf8'), {document, window: {}});
  assert.equal(player.plays, 0);
  assert.equal(play.hidden, false);
  play.handlers.click();
  assert.equal(player.plays, 1);
  assert.equal(play.hidden, true);
  assert.ok(other.pauses > 0);
  player.handlers.loadedmetadata();
  assert.equal(Number(properties['--video-ratio']), 480 / 848);
  document.hidden = true;
  document.handlers.visibilitychange();
  assert.equal(player.pauses, 1);
});
