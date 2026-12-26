#!/usr/bin/env node
/**
 * Optional browser smoke test for the board UI.
 *
 * It drives Chromium through Playwright over the board, a ticket report and the Second
 * Brain (note dialog plus graph canvas) at 390 / 768 / 1440 CSS pixels, and fails on a
 * console error, a page error, a CSP violation or horizontal page overflow.
 *
 * Nothing here is vendored and `make check` never runs it: Playwright is optional
 * tooling, installed outside the repository. See docs/browser-smoke.md for the exact
 * command, prerequisites and the meaning of every exit code.
 *
 *   T3_BASE_URL=http://127.0.0.1:8787 NODE_PATH="$(npm root -g)" node tests/browser/smoke.js
 *
 * A machine with a system Chrome but no Playwright browser build can name it explicitly:
 *
 *   T3_CHROME=/usr/bin/chromium node tests/browser/smoke.js
 */
'use strict';

const BASE_URL = (process.env.T3_BASE_URL || '').trim().replace(/\/+$/, '');
const CHROME = (process.env.T3_CHROME || '').trim();
const WIDTHS = (process.env.T3_SMOKE_WIDTHS || '')
  .split(',')
  .map((value) => Number(value.trim()))
  .filter((value) => Number.isInteger(value) && value > 0);
const TIMEOUT = Number(process.env.T3_SMOKE_TIMEOUT || 15000) || 15000;
const VIEWPORT_HEIGHT = 900;
const SURFACES = ['board', 'board-dark', 'report', 'brain'];

const failures = [];
const outcomes = [];

function record(status, surface, width, detail) {
  outcomes.push(status);
  console.log(`${status.padEnd(5)} ${surface.padEnd(6)} @ ${String(width).padStart(4)}px: ${detail}`);
}

/**
 * Launch options for Chromium. Unset, Playwright uses the browser build it installed;
 * `T3_CHROME` names an executable instead, for a machine that has Chrome but no
 * Playwright browser download.
 */
function launchOptions() {
  const options = { headless: process.env.T3_SMOKE_HEADED !== '1' };
  if (CHROME) options.executablePath = CHROME;
  return options;
}

function loadPlaywright() {
  try {
    return require('playwright');
  } catch (error) {
    console.error('This smoke test needs Playwright, which is optional tooling and is not vendored here.');
    console.error(`  require('playwright') failed: ${error.message.split('\n')[0]}`);
    console.error('  Install it once, outside the repository, then rerun:');
    console.error('    npm install --prefix "$HOME/.cache/t3-smoke" playwright');
    console.error('    "$HOME/.cache/t3-smoke/node_modules/.bin/playwright" install chromium');
    console.error('    NODE_PATH="$HOME/.cache/t3-smoke/node_modules" node tests/browser/smoke.js');
    process.exit(2);
  }
}

/** The ticket whose report is exercised: explicit, else the newest `done` ticket with one. */
async function findReportTicket() {
  const explicit = (process.env.T3_REPORT_TICKET || '').trim();
  if (explicit) return explicit;
  const response = await fetch(`${BASE_URL}/api/tickets`);
  if (!response.ok) return '';
  const payload = await response.json().catch(() => ({}));
  const tickets = Array.isArray(payload.tickets) ? payload.tickets.slice().reverse() : [];
  for (const ticket of tickets) {
    if (!ticket || !ticket.id || ticket.status !== 'done') continue;
    const report = await fetch(`${BASE_URL}/api/report/${encodeURIComponent(ticket.id)}?format=html`);
    if (report.ok) return ticket.id;
  }
  return '';
}

async function checkPresetFields(page) {
  const presets = await page.evaluate(async () => {
    const response = await fetch('/api/catalog');
    const data = response.ok ? await response.json() : {};
    return Array.isArray(data.presets) ? data.presets.length : 0;
  });
  if (!presets) return '';
  await page.click('#new-ticket');
  await page.waitForSelector('#dlg-ticket[open]');
  await page.waitForFunction(() => document.querySelectorAll('#form-ticket [name="profile"] option').length > 1);
  const read = () => page.evaluate(() => ({
    profile: document.querySelector('#form-ticket [name="profile"]').value,
    hidden: document.getElementById('manual-model-fields').hidden,
    provider: document.querySelector('#form-ticket [name="provider"]').value,
    model: document.querySelector('#form-ticket [name="model"]').value,
    providerRequired: document.querySelector('#form-ticket [name="provider"]').required,
    modelRequired: document.querySelector('#form-ticket [name="model"]').required,
  }));
  const waitHidden = (hidden) => page.waitForFunction(
    (want) => document.getElementById('manual-model-fields').hidden === want, hidden);
  const manual = await read();
  if (manual.profile !== '' || manual.hidden) throw new Error('manual preset must show harness/model');
  if (!manual.providerRequired || !manual.modelRequired) throw new Error('manual fields must be required');
  const preset = await page.locator('#form-ticket [name="profile"] option').nth(1).getAttribute('value');
  await page.selectOption('#form-ticket [name="profile"]', preset);
  await waitHidden(true);
  const selected = await read();
  if (!selected.hidden) throw new Error('a named preset must hide harness/model');
  if (!selected.provider || !selected.model) throw new Error('a named preset must fill harness/model');
  if (selected.providerRequired || selected.modelRequired) throw new Error('hidden fields must not be required');
  await page.selectOption('#form-ticket [name="profile"]', '');
  await waitHidden(false);
  if (!(await read()).providerRequired) throw new Error('manual fields must be required again');
  await page.keyboard.press('Escape');
  return 'preset toggle checked';
}

function expect(condition, message) {
  if (!condition) throw new Error(message);
}

async function boardSurface(page) {
  const width = page.viewportSize().width;
  const mobile = width <= 660;
  const activeStatuses = ['ready', 'in-progress', 'testing', 'review', 'blocked'];
  const labels = new Set(['Backlog', 'Ready', 'In progress', 'Testing', 'Review', 'Done', 'Blocked']);
  const selectStage = async (status) => {
    if (!mobile) return;
    await page.click(`#gate-rail .gate-btn[data-stage="${status}"]`);
    await page.waitForSelector(`#board section.col[data-status="${status}"]:not([hidden])`);
  };
  const columns = () => page.$$eval('#board section.col', (cols) => cols.map((col) => ({
    status: col.dataset.status, hidden: col.hidden, cards: col.querySelectorAll('article.card').length,
  })));
  const waitBoardOrState = () => page.waitForSelector(
    '#board section.col:not([hidden]), #active-empty:not([hidden]), #shelf-band-backlog:not([hidden]), #shelf-band-done:not([hidden])',
  );
  const scrollMetrics = () => page.evaluate(() => {
    const scroll = document.getElementById('board-scroll');
    return {
      doc: document.documentElement.scrollWidth,
      inner: window.innerWidth,
      scroll: scroll ? scroll.scrollWidth : 0,
      client: scroll ? scroll.clientWidth : 0,
    };
  });
  const internalOverflow = async (where) => {
    const metric = await scrollMetrics();
    expect(metric.scroll <= metric.client + 1 && metric.doc <= metric.inner + 1,
      `inner overflow at ${where}: scroll ${metric.scroll}/${metric.client}, document ${metric.doc}/${metric.inner}`);
  };

  await page.waitForSelector('#board section.col, #active-empty:not([hidden])');
  const data = await page.evaluate(async () => {
    const response = await fetch('/api/tickets');
    return response.ok ? response.json() : { tickets: [] };
  });
  const tickets = Array.isArray(data.tickets) ? data.tickets : [];
  const hasActiveTickets = tickets.some((ticket) => activeStatuses.includes(ticket.status));
  const activeEmptyInitially = await page.locator('#active-empty').isVisible();
  const hiddenTicket = tickets.find((ticket) => ticket.status === 'backlog' || ticket.status === 'done');
  const dark = await page.evaluate(() => matchMedia('(prefers-color-scheme: dark)').matches);
  const layout = await page.evaluate(() => {
    const rect = (selector) => {
      const element = document.querySelector(selector);
      if (!element) return null;
      const box = element.getBoundingClientRect();
      return { top: Math.round(box.top), height: Math.round(box.height), width: Math.round(box.width), left: Math.round(box.left), right: Math.round(box.right) };
    };
    return {
      header: rect('header.top'),
      topWrap: rect('.top-wrap'),
      board: rect('#board'),
      activeEmpty: rect('#active-empty'),
      backlogBand: rect('#shelf-band-backlog'),
      doneBand: rect('#shelf-band-done'),
      toolbar: rect('#board-toolbar'),
      gate: rect('#gate-rail'),
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
      bg: getComputedStyle(document.documentElement).getPropertyValue('--bg').trim(),
    };
  });

  let rendered = await columns();
  if (activeEmptyInitially) {
    expect(!hasActiveTickets, 'Active-empty panel is shown while active tickets exist');
    expect(rendered.length === 0, 'Active-empty panel still rendered active board columns');
    const emptyText = await page.locator('#active-empty-text').innerText();
    expect(emptyText.includes('Backlog has') && emptyText.includes('Done has'),
      `Active-empty copy is missing counts: ${emptyText}`);
    const action = await page.locator('#active-empty-backlog').isVisible() ? 'backlog' : 'done';
    await page.click(`#active-empty-${action}`);
    await page.waitForSelector(`#shelf-band-${action}:not([hidden])`);
    expect(await page.locator('#active-empty').isHidden(), 'Active-empty panel stayed visible after showing a shelf');
    expect(new URL(page.url()).searchParams.get('show') === action, 'Active-empty shelf action did not update ?show');
    await internalOverflow(`active-empty shelf ${action}`);
    await page.click(`#toggle-${action}`);
    await page.waitForSelector('#active-empty:not([hidden])');
  } else {
    expect(hasActiveTickets, 'no active tickets exist but Active-empty panel is hidden');
    expect(!rendered.some((col) => col.status === 'backlog' || col.status === 'done'),
      `default Active scope leaked parked columns: ${rendered.map((col) => col.status).join(', ')}`);
    expect(rendered.every((col) => activeStatuses.includes(col.status)),
      `unexpected active columns: ${rendered.map((col) => col.status).join(', ')}`);
    expect(await page.locator('#gate-rail .gate-btn').count() === activeStatuses.length,
      'desktop/tablet flow rail does not expose all active stages');
    if (mobile) {
      const visible = rendered.filter((col) => !col.hidden);
      expect(visible.length === 1, `mobile should show one active stage, got ${visible.map((col) => col.status).join(', ')}`);
    } else {
      await internalOverflow('default active board');
    }
  }

  expect(await page.locator('#toggle-backlog').count() && await page.locator('#toggle-done').count(),
    'Backlog and Done shelves are not discoverable');
  expect(!(await page.locator('#toggle-backlog').getAttribute('aria-expanded') !== 'false') &&
    !(await page.locator('#toggle-done').getAttribute('aria-expanded') !== 'false'),
  'shelves start pressed');
  for (const selector of ['#new-ticket', '#q', '#project', '#view-toggle', '#board-menu', '#toggle-backlog', '#toggle-done', '#theme-toggle', '#result-count', '#sort', '#risk-filter', '#priority-filter']) {
    expect(await page.locator(selector).isVisible(), `primary control hidden: ${selector}`);
  }
  for (const selector of ['#adopt-thread', '#new-project', '#check-now', '#toggle-archived', '#watcher', '#timezone', '#legend', 'a[href="/guide"]']) {
    expect(await page.locator(selector).count(), `secondary control missing: ${selector}`);
  }
  // Queue scale controls round-trip through the URL without changing ticket data.
  await page.selectOption('#sort', 'priority');
  expect(new URL(page.url()).searchParams.get('sort') === 'priority', 'sort did not update ?sort');
  await page.selectOption('#risk-filter', 'high');
  expect(new URL(page.url()).searchParams.get('risk') === 'high', 'risk filter did not update ?risk');
  await page.selectOption('#priority-filter', '2');
  expect(new URL(page.url()).searchParams.get('priority') === '2', 'priority filter did not update ?priority');
  await page.selectOption('#sort', 'newest');
  await page.selectOption('#risk-filter', '');
  await page.selectOption('#priority-filter', '');
  expect(!new URL(page.url()).searchParams.get('sort') &&
    !new URL(page.url()).searchParams.get('risk') &&
    !new URL(page.url()).searchParams.get('priority'), 'clearing queue controls left URL params');
  expect(layout.scrollWidth <= layout.innerWidth + 1,
    `horizontal page overflow: ${layout.scrollWidth}px in ${layout.innerWidth}px`);
  expect(layout.bg === (dark ? '#0f1115' : '#f3f5f4'),
    `theme tokens wrong: ${layout.bg} (${dark ? 'dark' : 'light'})`);
  if (mobile) {
    expect(layout.header.height <= 56, `mobile header is ${layout.header.height}px (max 56)`);
    const contentTop = activeEmptyInitially ? layout.activeEmpty.top : layout.board.top;
    expect(contentTop <= 160, `mobile board starts at ${contentTop}px (max 160)`);
  } else if (width > 1100) {
    expect(layout.topWrap.height <= 64, `desktop header row is ${layout.topWrap.height}px (max 64)`);
  }

  // Header menu is discoverable, keyboard-closable and does not leak layout.
  await page.click('#board-menu summary');
  await page.waitForSelector('#board-menu[open]');
  await page.keyboard.press('Escape');
  await page.waitForFunction(() => !document.getElementById('board-menu').open);

  if (hiddenTicket) {
    await page.fill('#q', hiddenTicket.id);
    await page.waitForSelector('#hidden-match-hint:not([hidden])');
    await page.waitForSelector('#no-match:not([hidden])');
    expect((await page.locator('#hidden-match-hint').innerText()).includes('hidden'), 'hidden-match copy is missing');
    expect((await page.locator('#no-match-title').innerText()).includes('current view'), 'hidden-match no-match copy contradicts the hint');
    await page.click('#hidden-match-hint button');
    await page.waitForSelector(`#shelf-band-${hiddenTicket.status}:not([hidden])`);
    expect(!(await page.locator('#no-match').isVisible()), 'no-match state stayed visible after showing a shelf');
    expect(new URL(page.url()).searchParams.get('show') === hiddenTicket.status,
      'hidden-match action did not update ?show');
    await page.click('#q-clear');
    await page.waitForFunction(() => document.getElementById('q').value === '');
    await page.click(`#toggle-${hiddenTicket.status}`);
    await page.waitForFunction((status) => {
      const band = document.getElementById(`shelf-band-${status}`);
      return !band || band.hidden;
    }, hiddenTicket.status);
  }

  // No-match -> Clear filters.
  await page.fill('#q', 'zzz-no-such-ticket');
  await page.waitForSelector('#no-match:not([hidden])');
  expect(await page.locator('#board').isHidden(), 'board stayed visible on no-match');
  await page.click('#clear-filters');
  await waitBoardOrState();
  expect(await page.inputValue('#q') === '', 'Clear filters did not empty the search');
  expect(await page.locator('#no-match').isHidden(), 'no-match stayed visible after clearing');

  // Shelf bands + both shelves + URL/localStorage/reload + responsive layout.
  const shelf = Number(await page.locator('#shelf-backlog-count').innerText()) > 0 ? 'backlog' : 'done';
  const other = shelf === 'backlog' ? 'done' : 'backlog';
  await page.click(`#toggle-${shelf}`);
  await page.waitForSelector(`#shelf-band-${shelf}:not([hidden])`);
  expect(new URL(page.url()).searchParams.get('show') === shelf, `shelf toggle did not update ?show: ${page.url()}`);
  expect(await page.evaluate((key) => localStorage.getItem('boardShow'), shelf) !== null, 'boardShow was not stored');
  expect(await page.locator(`#shelf-band-${shelf} article.card`).count() >= 1, 'shelf band did not show real cards');
  expect(await page.locator(`#board section.col[data-status="${shelf}"]`).count() === 0, 'shelf was rendered as a board column');
  await page.click(`#toggle-${other}`);
  await page.waitForSelector(`#shelf-band-${other}:not([hidden])`);
  await internalOverflow('both shelves shown');
  const shelfMetrics = await page.evaluate(() => ({
    backlog: document.querySelector('#shelf-grid-backlog article.card')?.getBoundingClientRect().width || 0,
    done: document.querySelector('#shelf-grid-done article.card')?.getBoundingClientRect().width || 0,
    scroll: document.getElementById('board-scroll').scrollWidth,
    client: document.getElementById('board-scroll').clientWidth,
  }));
  expect(shelfMetrics.backlog >= 300 || await page.locator('#shelf-grid-backlog article.card').count() === 0,
    `backlog band card is ${Math.round(shelfMetrics.backlog)}px wide`);
  expect(shelfMetrics.done >= 300 || await page.locator('#shelf-grid-done article.card').count() === 0,
    `done band card is ${Math.round(shelfMetrics.done)}px wide`);
  await page.click(`#toggle-${other}`);
  await page.waitForFunction((status) => document.getElementById(`shelf-band-${status}`).hidden, other);
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.waitForSelector(`#shelf-band-${shelf}:not([hidden])`);
  expect(await page.locator(`#toggle-${shelf}`).getAttribute('aria-expanded') === 'true', 'shelf did not restore after reload');

  // Shared URL wins over stored boardShow.
  await page.goto(new URL('/?show=done', page.url()).href, { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('#shelf-band-done:not([hidden])');
  expect(await page.locator('#toggle-done').getAttribute('aria-expanded') === 'true', 'URL show=done lost to storage');
  expect(await page.locator('#toggle-backlog').getAttribute('aria-expanded') === 'false', 'URL show=done leaked stored backlog');

  // List shares the filtered scope and survives reload.
  await page.goto(new URL(`/?show=${shelf}`, page.url()).href, { waitUntil: 'domcontentloaded' });
  await page.waitForSelector(`#shelf-band-${shelf}:not([hidden])`);
  const shelfTicket = await page.evaluate((status) => {
    const card = document.querySelector(`#shelf-band-${status} article.card`);
    return card ? card.dataset.id : '';
  }, shelf);
  expect(Boolean(shelfTicket), `no ${shelf} ticket available for card checks`);
  await page.fill('#q', shelfTicket);
  await page.click('#view-toggle');
  await page.waitForSelector('#list-view:not([hidden])');
  expect(await page.locator('#list-view tbody tr').count() >= 1, 'List did not follow the search filter');
  const listHeaders = await page.locator('#list-view thead th').allTextContents();
  expect(listHeaders.includes('State') && listHeaders.includes('Next step'),
    `List headers lack State/Next step: ${listHeaders.join(', ')}`);
  expect(new URL(page.url()).searchParams.get('view') === 'list', 'List view did not update ?view');
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.waitForSelector('#list-view:not([hidden])');
  expect(await page.locator('#list-view tbody tr').count() >= 1, 'List search did not survive reload');
  expect(await page.inputValue('#q') === shelfTicket, 'search did not survive reload');
  await page.click('#view-toggle');
  await page.waitForSelector(`#shelf-band-${shelf}:not([hidden])`);
  await page.click('#q-clear');
  await page.waitForFunction(() => document.getElementById('q').value === '');

  // Card density, accessible actions, overflow bounds and report dialog.
  const cardInfo = await page.evaluate((status) => {
    const cards = [...document.querySelectorAll(`#shelf-band-${status} article.card`)];
    const card = cards.find((item) => !item.querySelector('.card-exception, .approval, .tag.verdict, .tag.missing')) || cards[0];
    if (!card) return null;
    const title = card.querySelector('.card-title-btn');
    const original = title.textContent;
    title.textContent = 'W'.repeat(120);
    const height = Math.round(card.getBoundingClientRect().height);
    title.textContent = original;
    const focusables = [...card.querySelectorAll('a, button, input, select, summary')]
      .filter((element) => element.getClientRects().length).length;
    return {
      height,
      focusables,
      tabindex: card.tabIndex,
      hasFaceDelete: Boolean(card.querySelector('.card-actions > button.act, .card-actions > select')),
      faceText: card.innerText,
      titleLabel: title.getAttribute('aria-label') || '',
      titleDraggable: title.draggable,
      moreLabel: card.querySelector('.card-more > summary')?.getAttribute('aria-label') || '',
    };
  }, shelf);
  expect(Boolean(cardInfo), 'no card rendered for card checks');
  expect(cardInfo.height <= 120.5, `normal card is ${cardInfo.height}px tall with a 120-character title`);
  expect(cardInfo.tabindex < 0, 'ticket card still has a no-action tab stop');
  expect(cardInfo.focusables <= 3, `normal card has ${cardInfo.focusables} focusable controls`);
  expect(!cardInfo.hasFaceDelete, 'Delete or Move select is back on the card face');
  expect(!/\brisk (low|medium|high)\b/.test(cardInfo.faceText), 'risk repeats on the card face');
  expect(cardInfo.titleLabel.includes('Open') && cardInfo.moreLabel.includes('More actions'),
    'card controls lack accessible names');
  expect(cardInfo.titleDraggable, 'the full-width card title must remain a drag handle');

  const firstCard = page.locator(`#shelf-band-${shelf} article.card`).first();
  const more = firstCard.locator('.card-more > summary');
  await more.click();
  const morePanel = firstCard.locator('.card-more .menu-panel');
  await morePanel.waitFor();
  const panelBox = await morePanel.boundingBox();
  expect(panelBox && panelBox.x >= -1 && panelBox.x + panelBox.width <= width + 1,
    'card overflow menu leaves the viewport');
  const moreText = await morePanel.innerText();
  expect(moreText.includes('Open') && moreText.includes('report'), 'card overflow lacks the report action');
  expect(moreText.includes('Delete ticket') || moreText.includes('Edit'), 'card overflow lacks ticket actions');
  if (await firstCard.locator('.force-move > summary').count()) {
    expect(moreText.includes('Force move'), 'card overflow lacks Force move');
  }
  await page.keyboard.press('Escape');
  await page.waitForFunction(() => !document.querySelector('#board article.card .card-more[open], .shelf-band article.card .card-more[open]'));
  expect(await page.evaluate(() => document.activeElement?.matches('.card-more > summary')), 'Escape did not return focus to More');

  if (await firstCard.locator('.move-menu > summary').count()) {
    await firstCard.locator('.move-menu > summary').click();
    await firstCard.locator('.move-menu[open] .menu-panel').waitFor();
    const allowed = await firstCard.locator('.move-menu[open] .menu-action').allTextContents();
    expect(allowed.length > 0 && allowed.every((label) => labels.has(label)),
      `Move menu does not list only allowed statuses: ${allowed.join(', ')}`);
    await page.keyboard.press('Escape');
    await page.waitForFunction(() => !document.querySelector('.shelf-band article.card .move-menu[open], #board article.card .move-menu[open]'));
  }

  await firstCard.locator('.card-title-btn').click();
  await page.waitForSelector('#dlg-report[open]');
  await page.keyboard.press('Escape');
  await page.waitForFunction(() => !document.getElementById('dlg-report').open);

  // Done card state/action contract: every Done card shows outcome + Next-step rows,
  // no stale thread stage line, and a deterministic primary/More menu.
  const doneTickets = tickets.filter((ticket) => ticket.status === 'done');
  if (doneTickets.length) {
    const doneOpen = await page.locator('#toggle-done').getAttribute('aria-expanded') === 'true';
    if (!doneOpen) await page.click('#toggle-done');
    await page.waitForSelector('#shelf-band-done:not([hidden]) article.card');
    if (doneTickets.length > 6) {
      const shown = await page.locator('#shelf-band-done article.card').count();
      expect(shown === 6, `Done cap rendered ${shown} instead of 6 recent cards`);
      expect(await page.locator('#done-show-all').isVisible(), 'Done cap lacks Show all control');
      await page.click('#done-show-all');
      await page.waitForFunction((count) =>
        document.querySelectorAll('#shelf-band-done article.card').length === count, doneTickets.length);
      expect(await page.evaluate(() => sessionStorage.getItem('boardDoneAll')) === '1',
        'Show all Done was not remembered for the session');
      await page.click('#done-show-all');
      await page.waitForFunction(() => document.querySelectorAll('#shelf-band-done article.card').length === 6);
    }
    const byId = new Map(tickets.map((ticket) => [ticket.id, ticket]));
    const doneShapes = await page.evaluate(() => [...document.querySelectorAll('#shelf-band-done article.card')].map((card) => ({
      id: card.dataset.id,
      outcome: card.querySelector('.outcome-line')?.textContent || '',
      nextStep: card.querySelector('.next-step-line')?.textContent || '',
      ship: card.querySelector('.ship-line')?.textContent || '',
      primary: card.querySelector('.card-actions .primary-action')?.textContent || '',
      stateLine: card.querySelector('.state-line')?.textContent || '',
    })));
    for (const shape of doneShapes) {
      const ticket = byId.get(shape.id) || {};
      expect(shape.outcome.includes('review:') && shape.outcome.includes('verify:'),
        `done card ${shape.id} lacks outcome provenance: ${shape.outcome}`);
      expect(shape.nextStep.includes('Next step'),
        `done card ${shape.id} lacks Next-step row: ${shape.nextStep}`);
      expect(shape.stateLine === '', `done card ${shape.id} leaks stale stage line: ${shape.stateLine}`);
      expect(shape.primary.trim().length > 0, `done card ${shape.id} has no primary action`);
      if (ticket.merge_state || ticket.deploy_state) {
        expect(shape.ship.includes('merge:') || shape.ship.includes('deploy:'),
          `done card ${shape.id} lacks the merge/deploy ship line: ${shape.ship}`);
      }
      if (!ticket.thread_id) {
        expect(shape.outcome.includes('no thread recorded'), `legacy done ${shape.id} lacks no-thread copy`);
        if (!ticket.next_step_available) {
          expect(shape.primary.trim() === 'Report', `legacy done ${shape.id} primary is ${shape.primary}`);
        }
      } else if (!ticket.next_step_available) {
        expect(shape.primary.trim() === 'History', `done ${shape.id} primary is ${shape.primary}`);
      }
      if (ticket.next_step_available) {
        expect(shape.primary.includes('Next step'), `candidate done ${shape.id} lacks Next step primary`);
      }
    }
    const doneCard = page.locator('#shelf-band-done article.card').first();
    await doneCard.locator('.card-more > summary').click();
    const doneMore = await doneCard.locator('.card-more .menu-panel').innerText();
    expect(doneMore.includes('Open final report') && doneMore.includes('Force move'),
      `done More menu lacks report/Force move: ${doneMore.slice(0, 120)}`);
    expect(doneMore.includes('Archive ticket') || doneMore.includes('Unarchive ticket'),
      `done More menu lacks archive action: ${doneMore.slice(0, 140)}`);
    expect(!doneMore.includes('Edit'), 'done More menu must not offer Edit (Done is final)');
    await page.keyboard.press('Escape');
    await page.waitForFunction(() => !document.querySelector('#shelf-band-done .card-more[open]'));
    if (!doneOpen) await page.click('#toggle-done');
  }

  let nextStepDetail = '';
  const nextStepTicket = tickets.find((ticket) => ticket.status === 'done' && ticket.next_step_available);
  if (nextStepTicket) {
    const doneWasOpen = await page.locator('#toggle-done').getAttribute('aria-expanded') === 'true';
    if (!doneWasOpen) await page.click('#toggle-done');
    await page.waitForSelector('#shelf-band-done:not([hidden])');
    const nextStepCard = page.locator(`#shelf-band-done article.card[data-id="${nextStepTicket.id}"]`);
    if (!(await nextStepCard.count()) && await page.locator('#done-show-all').isVisible()) {
      await page.click('#done-show-all');
      await page.waitForFunction((count) =>
        document.querySelectorAll('#shelf-band-done article.card').length === count, tickets.filter((ticket) => ticket.status === 'done').length);
    }
    await nextStepCard.waitFor();
    const primary = nextStepCard.locator('.primary-action');
    expect((await primary.innerText()).includes('Next step'), 'done candidate card lacks Next step primary');
    await primary.click();
    await page.waitForSelector('#dlg-next-step[open]');
    await page.waitForFunction(() => {
      const body = document.getElementById('next-step-body');
      const status = document.getElementById('next-step-status');
      return body && status && body.textContent.trim().length > 0 &&
        !/Reading the real/.test(status.textContent);
    });
    const dialogText = await page.locator('#next-step-body').innerText();
    expect(dialogText.includes('Base:') || dialogText.includes('branch'),
      `Next step dialog lacks a real preview: ${dialogText.slice(0, 160)}`);
    expect(await page.locator('#next-step-run').isVisible(), 'Next step run button is missing');
    await page.keyboard.press('Escape');
    await page.waitForFunction(() => !document.getElementById('dlg-next-step').open);
    if (!doneWasOpen) await page.click('#toggle-done');
    nextStepDetail = `next-step preview for ${nextStepTicket.id}`;
  }

  const preset = await checkPresetFields(page);

  // Error state + Retry without a network console error: a 200 non-ticket payload triggers the
  // local validation path, which must show the banner instead of a blank board.
  await page.route('**/api/tickets', (route) => route.fulfill({
    status: 200, contentType: 'application/json', body: '{}',
  }));
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.waitForSelector('#load-error:not([hidden])');
  expect(await page.locator('#board').isHidden(), 'error state showed a board');
  expect(await page.locator('#empty-state').isHidden(), 'error state showed the empty-board invitation');
  await page.unroute('**/api/tickets');
  await page.click('#retry-load');
  await waitBoardOrState();
  expect(await page.locator('#load-error').isHidden(), 'Retry did not clear the error banner');

  const renderedAgain = (await columns()).length;
  const contentTop = activeEmptyInitially ? layout.activeEmpty.top : layout.board.top;
  return `Active-first board, shelves/URL/List state, bands (${Math.round(shelfMetrics.backlog)}/${Math.round(shelfMetrics.done)}px cards), card density (${cardInfo.height}px, ${cardInfo.focusables} stops), overflow/Move/report, error Retry, dark=${dark}, header=${layout.header.height}px, boardTop=${contentTop}px, columns=${renderedAgain}${activeEmptyInitially ? ', active-empty panel' : ''}${nextStepDetail ? `, ${nextStepDetail}` : ''}${preset ? `, ${preset}` : ''}`;
}

/** `''` when the current document fits, else the measured horizontal overflow. */
async function horizontalOverflow(page) {
  const { scroll, viewport } = await page.evaluate(() => ({
    scroll: document.documentElement.scrollWidth,
    viewport: window.innerWidth,
  }));
  return scroll > viewport + 1
    ? `horizontal overflow: ${scroll}px wide in a ${viewport}px viewport`
    : '';
}

function reportSurface(ticket) {
  return async (page, response) => {
    if (!response || response.status() !== 200) {
      throw new Error(`the report page answered ${response ? response.status() : 'nothing'}`);
    }
    const characters = await page.evaluate(() => document.body.innerText.trim().length);
    if (characters < 40) throw new Error(`the report page rendered ${characters} characters`);
    // Measured here, on the standalone page: the hash navigation below replaces it with the board.
    const overflow = await horizontalOverflow(page);
    if (overflow) throw new Error(`the standalone report page has ${overflow}`);
    // The board's report dialog reads the same server-rendered sections.
    await page.goto(`${BASE_URL}/#report-${encodeURIComponent(ticket)}`, { waitUntil: 'domcontentloaded' });
    await page.waitForSelector('#dlg-report[open]');
    await page.waitForFunction(() => {
      const body = document.querySelector('#report-body');
      const status = document.querySelector('#report-status');
      const text = status ? status.textContent.trim() : '';
      return Boolean(body) && body.textContent.trim().length > 0 && !/^Loading the report/.test(text);
    });
    const tabs = await page.locator('#report-tabs [role="tab"]').count();
    return `page (${characters} characters) and dialog (${tabs} tabs) rendered`;
  };
}

async function brainSurface(page) {
  await page.waitForSelector('#brain-view:not([hidden])');
  await page.waitForFunction(() => {
    const status = document.querySelector('#brain-status');
    return Boolean(status) && /^Loaded \d+ notes/.test(status.textContent.trim());
  });
  const rows = await page.locator('#brain-rows tr').count();
  let note = 'the vault is empty, so no note was opened';
  if (rows > 0) {
    await page.locator('#brain-rows tr .brain-note-title').first().click();
    await page.waitForSelector('#dlg-note[open]');
    await page.waitForFunction(() => {
      const preview = document.querySelector('#note-preview');
      return Boolean(preview) && preview.textContent.trim().length > 0;
    });
    note = 'note dialog rendered';
    await page.locator('#note-close').click();
    await page.waitForFunction(() => !document.querySelector('#dlg-note').open);
  }
  // Below 1000px only one pane is shown; the tabs switch to the graph.
  const graphTab = page.locator('#brain-tab-graph');
  if (await graphTab.isVisible()) await graphTab.click();
  await page.waitForFunction(() => {
    const graph = document.querySelector('#brain-graph');
    return Boolean(graph) &&
      /^Note graph with \d+ notes and \d+ links/.test(graph.getAttribute('aria-label') || '');
  });
  if (!(await page.locator('#brain-graph canvas').count())) {
    throw new Error('the graph canvas did not render');
  }
  const label = await page.locator('#brain-graph').getAttribute('aria-label');
  return `${note}, graph canvas drawn (${label})`;
}

/**
 * One page, one width, one surface. Console, page and CSP errors plus horizontal
 * overflow are collected for the whole run and reported together.
 */
async function runSurface(browser, width, surface, url, check, options = {}) {
  const problems = [];
  let detail = '';
  const context = await browser.newContext({
    viewport: { width, height: VIEWPORT_HEIGHT },
    colorScheme: options.colorScheme || 'light',
  });
  try {
    await context.exposeBinding('__smokeCsp', (_source, text) => problems.push(`CSP violation: ${text}`));
    await context.addInitScript(() => {
      document.addEventListener('securitypolicyviolation', (event) => {
        const directive = event.effectiveDirective || event.violatedDirective || 'unknown directive';
        window.__smokeCsp(`${directive} blocked ${event.blockedURI || '(inline)'}`);
      });
    });
    const page = await context.newPage();
    page.setDefaultTimeout(TIMEOUT);
    page.on('console', (message) => {
      if (message.type() === 'error') problems.push(`console error: ${message.text()}`);
    });
    page.on('pageerror', (error) => problems.push(
      `page error: ${String(error.message || error).split('\n')[0]}`,
    ));
    const response = await page.goto(url, { waitUntil: 'domcontentloaded' });
    detail = await check(page, response);
    const overflow = await horizontalOverflow(page);
    if (overflow) problems.push(overflow);
  } catch (error) {
    problems.push(`failed: ${String(error.message || error).split('\n')[0]}`);
  } finally {
    await context.close().catch(() => {});
  }
  if (problems.length) {
    record('FAIL', surface, width, problems.join('; '));
    problems.forEach((problem) => failures.push(`${surface} @ ${width}px: ${problem}`));
    return;
  }
  record('ok', surface, width, detail);
}

async function main() {
  if (!/^https?:\/\/[^/]/.test(BASE_URL)) {
    console.error('T3_BASE_URL is required, for example T3_BASE_URL=http://127.0.0.1:8787');
    process.exit(2);
  }
  if (typeof fetch !== 'function') {
    console.error(`Node 18 or newer is required (this is ${process.version}).`);
    process.exit(2);
  }
  const { chromium } = loadPlaywright();
  const widths = WIDTHS.length ? WIDTHS : [390, 768, 1280, 1366, 1440];
  let reportTicket = '';
  try {
    reportTicket = await findReportTicket();
  } catch (error) {
    console.error(`could not look for a report ticket: ${String(error.message || error).split('\n')[0]}`);
  }
  console.log(`board ${BASE_URL} · widths ${widths.join(', ')} · surfaces ${SURFACES.join(', ')}`);
  if (CHROME) console.log(`using the Chrome at ${CHROME} (T3_CHROME)`);
  let browser;
  try {
    browser = await chromium.launch(launchOptions());
  } catch (error) {
    console.error('Chromium could not be launched, so nothing was checked.');
    console.error(`  launch failed: ${String(error.message || error).split('\n')[0]}`);
    console.error('  Install the browser build Playwright expects, then rerun:');
    console.error('    "$HOME/.cache/t3-smoke/node_modules/.bin/playwright" install chromium');
    console.error('  Or point T3_CHROME at a Chrome/Chromium executable you already have:');
    console.error('    T3_CHROME=/usr/bin/chromium node tests/browser/smoke.js');
    process.exit(2);
  }
  try {
    for (const width of widths) {
      await runSurface(browser, width, 'board', `${BASE_URL}/`, boardSurface);
      await runSurface(browser, width, 'board-dark', `${BASE_URL}/`, boardSurface, { colorScheme: 'dark' });
      if (reportTicket) {
        await runSurface(
          browser, width, 'report',
          `${BASE_URL}/api/report/${encodeURIComponent(reportTicket)}?format=html`,
          reportSurface(reportTicket),
        );
      } else {
        record('SKIP', 'report', width,
          'no done ticket has a saved report; set T3_REPORT_TICKET to cover it');
      }
      await runSurface(browser, width, 'brain', `${BASE_URL}/#brain`, brainSurface);
    }
  } finally {
    await browser.close();
  }
  const passed = outcomes.filter((status) => status === 'ok').length;
  const skipped = outcomes.filter((status) => status === 'SKIP').length;
  if (failures.length) {
    console.log(`\nFAILED: ${failures.length} problem(s) across ${outcomes.length} checks.`);
    process.exit(1);
  }
  console.log(`\nOK: ${passed} checks passed${skipped ? `, ${skipped} skipped` : ''}.`);
}

main().catch((error) => {
  console.error(`smoke test crashed: ${String(error.message || error)}`);
  process.exit(1);
});
