#!/usr/bin/env node
/**
 * Optional live screenshot refresher for the board guide.
 *
 * Not part of `make check` (Playwright is external tooling). It captures the current live board
 * with real tickets and updates `board/static/shots/manifest.json` timestamps for the images it
 * replaces. Captions in `board/static/guide.html` are intentionally generic: live tickets and
 * SHAs change, while the canonical state/action matrix is the stable contract.
 *
 *   T3_BASE_URL=http://127.0.0.1:8787 T3_CHROME=/path/to/chrome \
 *     NODE_PATH=/path/to/node_modules node tests/browser/capture_shots.js
 */
'use strict';

const fs = require('fs');
const path = require('path');

const BASE_URL = (process.env.T3_BASE_URL || '').trim().replace(/\/+$/, '');
const CHROME = (process.env.T3_CHROME || '').trim();
const OUT_DIR = path.resolve(process.env.T3_SHOTS_DIR || path.join(__dirname, '..', '..', 'board', 'static', 'shots'));
const MANIFEST = path.join(OUT_DIR, 'manifest.json');

function loadPlaywright() {
  try {
    return require('playwright');
  } catch (error) {
    console.error('This capture script needs Playwright, which is optional tooling and not vendored.');
    console.error(`  ${error.message.split('\n')[0]}`);
    console.error('    npm install --prefix "$HOME/.cache/t3-smoke" playwright');
    console.error('    NODE_PATH="$HOME/.cache/t3-smoke/node_modules" node tests/browser/capture_shots.js');
    process.exit(2);
  }
}

if (!BASE_URL) {
  console.error('Set T3_BASE_URL to a running board, e.g. http://127.0.0.1:8787');
  process.exit(2);
}

function launchOptions() {
  const options = { headless: process.env.T3_SMOKE_HEADED !== '1' };
  if (CHROME) options.executablePath = CHROME;
  return options;
}

async function waitForBoard(page) {
  await page.waitForSelector('#board section.col:not([hidden]), #active-empty:not([hidden]), #shelf-band-backlog:not([hidden]), #shelf-band-done:not([hidden])');
  await page.waitForTimeout(400);
}

async function capture(page, pathname, filename, prepare) {
  await page.goto(`${BASE_URL}${pathname}`, { waitUntil: 'domcontentloaded' });
  await waitForBoard(page);
  if (prepare) await prepare();
  const target = path.join(OUT_DIR, filename);
  await page.screenshot({ path: target, fullPage: false });
  console.log(`captured ${filename}`);
}

(async () => {
  const { chromium } = loadPlaywright();
  const browser = await chromium.launch(launchOptions());
  const captured = [];
  try {
    const desktop = await browser.newContext({ viewport: { width: 1366, height: 900 }, colorScheme: 'light' });
    const page = await desktop.newPage();
    await capture(page, '/?show=backlog,done', 'board.png', async () => {
      await page.waitForSelector('#shelf-band-done:not([hidden])');
    });
    captured.push('board.png');
    await capture(page, '/?show=done', 'next-step-followup.png', async () => {
      await page.waitForSelector('#shelf-band-done article.card');
      await page.locator('#shelf-band-done').scrollIntoViewIfNeeded();
    });
    captured.push('next-step-followup.png');

    const payload = await (await fetch(`${BASE_URL}/api/tickets`)).json();
    const candidate = (payload.tickets || []).find((ticket) => ticket.status === 'done' && ticket.next_step_available);
    if (!candidate) throw new Error('no live done ticket currently has next_step_available; refusing to fake the dialog screenshot');
    await page.goto(`${BASE_URL}/?show=done`, { waitUntil: 'domcontentloaded' });
    await waitForBoard(page);
    await page.waitForSelector(`#shelf-band-done article.card[data-id="${candidate.id}"]`);
    await page.locator(`#shelf-band-done article.card[data-id="${candidate.id}"] .primary-action`).click();
    await page.waitForSelector('#dlg-next-step[open]');
    await page.waitForFunction(() => {
      const body = document.getElementById('next-step-body');
      const status = document.getElementById('next-step-status');
      return body && status && body.textContent.trim().length > 0 && !/Reading the real/.test(status.textContent);
    });
    await page.screenshot({ path: path.join(OUT_DIR, 'next-step.png'), fullPage: false });
    console.log(`captured next-step.png (${candidate.id})`);
    captured.push('next-step.png');
    await desktop.close();

    const mobile = await browser.newContext({ viewport: { width: 390, height: 844 }, colorScheme: 'light' });
    const mobilePage = await mobile.newPage();
    await capture(mobilePage, '/?show=backlog', 'board-mobile.png', async () => {
      await mobilePage.waitForSelector('#shelf-band-backlog:not([hidden]) article.card');
    });
    captured.push('board-mobile.png');
    await mobile.close();

    // Keep the empty-board capture from the current all-parked board only when it really is empty.
    const active = (payload.tickets || []).filter((ticket) => ['ready', 'in-progress', 'testing', 'review', 'blocked'].includes(ticket.status));
    if (!active.length) {
      const emptyCtx = await browser.newContext({ viewport: { width: 1366, height: 900 }, colorScheme: 'light' });
      const emptyPage = await emptyCtx.newPage();
      await capture(emptyPage, '/', 'board-empty.png', async () => {
        await emptyPage.waitForSelector('#active-empty:not([hidden])');
      });
      captured.push('board-empty.png');
      await emptyCtx.close();
    } else {
      console.log('skipped board-empty.png: active tickets exist; existing empty-state capture kept');
    }
  } finally {
    await browser.close();
  }
  if (fs.existsSync(MANIFEST)) {
    const manifest = JSON.parse(fs.readFileSync(MANIFEST, 'utf8'));
    const today = new Date().toISOString().slice(0, 10);
    for (const entry of manifest.images || []) {
      if (captured.includes(entry.file)) entry.updated = today;
    }
    fs.writeFileSync(MANIFEST, JSON.stringify(manifest, null, 2) + '\n');
  }
})().catch((error) => {
  console.error(error.stack || error.message || String(error));
  process.exit(1);
});
