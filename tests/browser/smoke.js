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
const SURFACES = ['board', 'report', 'brain'];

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

async function boardSurface(page) {
  await page.waitForSelector('#board section.col');
  const columns = await page.locator('#board section.col').count();
  if (columns < 6) throw new Error(`only ${columns} status columns rendered`);
  const cards = await page.locator('#board article.card').count();
  const brainHref = await page.locator('#nav-brain').getAttribute('href');
  if (brainHref !== '#brain') throw new Error(`the Second Brain link points at ${brainHref}`);
  const preset = await checkPresetFields(page);
  return `${columns} columns, ${cards} cards, Second Brain link wired${preset ? `, ${preset}` : ''}`;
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
async function runSurface(browser, width, surface, url, check) {
  const problems = [];
  let detail = '';
  const context = await browser.newContext({ viewport: { width, height: VIEWPORT_HEIGHT } });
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
  const widths = WIDTHS.length ? WIDTHS : [390, 768, 1440];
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
