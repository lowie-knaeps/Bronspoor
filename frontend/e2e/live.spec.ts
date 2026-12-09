import { apiPath, test, expect } from './backend';
import path from 'node:path';
import { readFile } from 'node:fs/promises';
import type { RecordingDetail } from '../src/types';

test('Whisper → automatic suggestions → linked passages and live sources → persistence', async ({
  page,
}) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const config = await (await page.request.get(apiPath('/api/health'))).json();
  await page.goto('/');
  const uploaded = page.waitForResponse(
    (response) => response.url().endsWith('/api/recordings') && response.status() === 202,
  );
  await page.getByLabel('Audiobestand kiezen').setInputFiles({
    name: 'synthetisch-interview-nl.wav',
    mimeType: 'audio/wav',
    buffer: await readFile(path.resolve('../artifacts/synthetisch-interview-nl.wav')),
  });
  const { id } = await (await uploaded).json();
  const load = async (): Promise<RecordingDetail> =>
    (await page.request.get(apiPath('/api/recordings/' + id))).json();
  await expect(page.getByLabel('Kies opname')).toHaveValue(id);
  await expect(page.getByText(/Transcript gereed/)).toBeVisible({ timeout: 180_000 });
  await expect(page.getByText(/Taal: Nederlands/)).toBeVisible();

  const segment = page.locator('.segment-text').filter({ hasText: /water/i }).first();
  await expect(segment).toBeVisible();
  const passage = page.locator(
    '#' + (await segment.evaluate((element) => element.closest('article')!.id)),
  );
  await segment.scrollIntoViewIfNeeded();
  const points = await segment.evaluate((element) => {
    const nodes = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    let text = nodes.nextNode();
    while (text && !text.textContent!.toLowerCase().includes('water')) text = nodes.nextNode();
    if (!text) throw new Error('Water ontbreekt in de passage.');
    const start = text.textContent!.toLowerCase().indexOf('water');
    const range = document.createRange();
    range.setStart(text, start);
    range.setEnd(text, start + 5);
    const rect = range.getBoundingClientRect();
    return { left: rect.left, right: rect.right + 1, y: rect.top + rect.height / 2 };
  });
  await page.mouse.move(points.left, points.y);
  await page.mouse.down();
  await page.mouse.move(points.right, points.y, { steps: 12 });
  await page.mouse.up();
  await page.getByRole('button', { name: 'Markeer claim' }).click();
  const card = page
    .locator('.claim-card')
    .filter({ has: page.getByText('Handmatig gemarkeerd', { exact: true }) })
    .first();
  await expect(card).toBeVisible();

  await expect
    .poll(async () => (await load()).analysis_status, { timeout: 140_000 })
    .toBe('completed');
  const analyzed = await load();
  expect(analyzed.analysis_provider).toBe(config.suggestion_provider);
  const suggestions = analyzed.claims.filter(
    (claim) => claim.origin === config.suggestion_provider,
  );
  expect(suggestions.length).toBeGreaterThan(0);
  for (const claim of suggestions) {
    expect(claim.spans?.length).toBeGreaterThan(0);
    const pieces = claim.spans!.map((span) => {
      const original = analyzed.segments.find((segment) => segment.id === span.segment_id)!;
      expect(Array.from(original.text).slice(span.start_char, span.end_char).join('')).toBe(
        span.quote,
      );
      return span.quote;
    });
    expect(pieces.join('\n')).toBe(claim.quote);
  }
  const proposal = page.locator('#claim-' + suggestions[0].id);
  await page.locator('#claim-row-' + suggestions[0].id).click();
  await expect(
    proposal.getByText(
      config.suggestion_provider === 'ollama' ? 'Door AI geselecteerd' : 'Herkenningsregel',
      { exact: true },
    ),
  ).toBeVisible();
  await expect(proposal.locator('.claim-text')).toHaveText(suggestions[0].quote);
  const manual = analyzed.claims.find((claim) => claim.origin === 'manual')!;
  const manualRow = page.locator('#claim-row-' + manual.id);
  await manualRow.click();
  await card.getByRole('button', { name: /Toon passage/ }).click();
  await expect(passage).toBeFocused();
  await passage.getByRole('button', { name: /Claim.*Handmatig/ }).click();
  await expect(manualRow).toBeFocused();

  await card.getByRole('button', { name: /^(Bronnen beheren|Zoek bronnen)/ }).click();
  const sourcePanel = card.getByRole('region', { name: 'Bronnen bij deze claim' });
  const search = sourcePanel.getByRole('button', { name: /Zoek bronnen/ });
  const query = sourcePanel.getByRole('textbox', { name: /Zoekterm/ });
  const warnings: string[] = [];
  for (const term of ['kookpunt water', 'water boiling temperature atmospheric pressure']) {
    await query.fill(term);
    const searched = page.waitForResponse((response) => response.url().endsWith('/search'));
    await search.click();
    const response = await searched;
    expect(response.ok()).toBeTruthy();
    warnings.push(...(await response.json()).warnings);
    await expect(search).toBeEnabled();
  }
  await expect(sourcePanel.locator('.source-card').first()).toBeVisible({ timeout: 50_000 });
  const research = (await load()).claims.find((claim) => claim.origin === 'manual')!;
  expect(research.sources.length).toBeGreaterThan(0);
  expect(research.sources.every((source) => source.claim_id === research.id)).toBeTruthy();
  expect(
    research.sources.every((source) => ['Wikipedia', 'Crossref'].includes(source.provider)),
  ).toBeTruthy();
  console.log(
    JSON.stringify({
      analysisProvider: analyzed.analysis_provider,
      claims: suggestions.map(({ text, quote }) => ({ text, quote })),
      sources: research.sources.map(({ provider, url, title }) => ({ provider, url, title })),
      warnings,
    }),
  );
  await expect(sourcePanel.getByRole('link', { name: /Open bron/ }).first()).toHaveAttribute(
    'href',
    /^https:\/\//,
  );
  const sourceId = await sourcePanel.locator('.source-card').first().getAttribute('id');
  expect(sourceId).toBeTruthy();
  const firstSource = sourcePanel.locator('#' + sourceId);
  await firstSource.getByText('Waarom gevonden?').click();
  await expect(firstSource.getByText(/Zoekscore van het oorspronkelijke resultaat/)).toBeVisible();
  await firstSource.getByRole('button', { name: 'Bewerken', exact: true }).click();
  await firstSource.getByLabel('Notities').fill('Bronrelevantie controleren.');
  await firstSource.getByRole('button', { name: 'Opslaan' }).click();
  await expect(firstSource.getByText('Bronrelevantie controleren.')).toBeVisible();

  await card.getByText('Details en bewerken', { exact: true }).click();
  await card.getByRole('button', { name: 'Claim bewerken' }).click();
  await card.getByLabel('Jouw notities').fill('Context controleren bij de oorspronkelijke bron.');
  await card.getByRole('button', { name: 'Opslaan', exact: true }).click();
  await expect(card.getByText('Context controleren bij de oorspronkelijke bron.')).toBeVisible();

  const status = card.getByRole('combobox', { name: /Onderzoeksstatus/ });
  const patched = page.waitForRequest(
    (request) =>
      request.method() === 'PATCH' && request.url().endsWith('/api/claims/' + research.id),
  );
  await status.selectOption('investigating');
  expect((await patched).postDataJSON()).toEqual({ status: 'investigating' });
  await expect(status).toBeEnabled();
  await expect(status).toHaveValue('investigating');
  const statusEndpoint = '**/api/claims/' + research.id;
  const failStatus = (route: import('@playwright/test').Route) =>
    route.fulfill({ status: 503, json: { detail: 'Testfout' } });
  await page.route(statusEndpoint, failStatus, { times: 1 });
  await status.selectOption('dismissed');
  await expect(card.getByText('Status opslaan mislukt.', { exact: true })).toBeVisible();
  await expect(status).toHaveValue('investigating');

  await passage.getByRole('button', { name: 'Bewerken', exact: true }).click();
  await passage
    .getByLabel('Passage bewerken')
    .fill('Bij standaardluchtdruk kookt water bij 100 graden Celsius.');
  await passage.getByRole('button', { name: 'Opslaan', exact: true }).click();
  await expect(card.getByText(/Transcript gewijzigd/)).toBeVisible();
  await expect(card.locator('.claim-text')).toHaveText(research.quote);
  await card.getByRole('button', { name: /Toon passage/ }).click();
  await expect(passage).toBeFocused();
  await expect(passage).not.toHaveClass(/selected/);
  await expect(
    passage.getByRole('button', { name: /Handmatig.*Transcript gewijzigd/ }),
  ).toBeVisible();

  await page.reload();
  await expect(page.getByLabel('Kies opname')).toHaveValue(id);
  if ((await manualRow.getAttribute('aria-expanded')) === 'false') await manualRow.click();
  await expect(status).toHaveValue('investigating');
  await card.getByText('Details en bewerken', { exact: true }).click();
  await expect(card.getByText('Context controleren bij de oorspronkelijke bron.')).toBeVisible();
  await card.getByText('Details en bewerken', { exact: true }).click();
  const sourcesButton = card.getByRole('button', { name: /^(Bronnen beheren|Alle bronnen)/ });
  await expect(
    card.getByRole('list', { name: 'Opgeslagen bronnen' }).getByRole('link'),
  ).toHaveCount(Math.min(2, research.sources.length));
  const exported = page.waitForEvent('download');
  await page.getByRole('link', { name: 'Exporteer' }).click();
  expect((await exported).suggestedFilename()).toMatch(/\.json$/);
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: '../artifacts/makeover-desktop.png', fullPage: true });
  await sourcesButton.click();
  await expect(firstSource.getByText('Bronrelevantie controleren.')).toBeVisible();
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: '../artifacts/makeover-desktop-bronnen.png', fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true,
  );
  const mobileTabs = page.getByRole('group', { name: 'Werkruimte kiezen' });
  await mobileTabs.getByRole('button', { name: 'Intelligence' }).click();
  await expect(manualRow).toHaveAttribute('aria-expanded', 'true');
  await card.getByRole('button', { name: /Toon passage/ }).click();
  await expect(passage).toBeFocused();
  await expect(mobileTabs.getByRole('button', { name: 'Transcript' })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  await passage.getByRole('button', { name: /Claim.*Handmatig/ }).click();
  await expect(manualRow).toBeFocused();
  await expect(firstSource).toBeVisible();
  await card.getByRole('button', { name: /^(Bronbeheer sluiten|Bronpaneel sluiten)$/ }).click();
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: '../artifacts/makeover-mobiel.png', fullPage: true });
  await mobileTabs.getByRole('button', { name: 'Transcript' }).click();
  const paragraphs = page.locator('.segment-text');
  expect(await paragraphs.count()).toBeGreaterThan(1);
  const selectedText = await paragraphs.evaluateAll(([first, second]) => {
    const start = first.firstChild as Text;
    const end = second.firstChild as Text;
    const startOffset = Array.from(start.data).slice(0, 1).join('').length;
    const endOffset = Array.from(end.data).slice(0, 8).join('').length;
    const range = document.createRange();
    range.setStart(start, startOffset);
    range.setEnd(end, endOffset);
    const selection = window.getSelection()!;
    selection.removeAllRanges();
    selection.addRange(range);
    second.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
    return [start.data.slice(startOffset), end.data.slice(0, endOffset)].join('\n');
  });
  await page.getByRole('button', { name: 'Markeer claim', exact: true }).click();
  await expect
    .poll(async () => (await load()).claims.find((c) => c.quote === selectedText)?.spans?.length)
    .toBe(2);
  const context = (await load()).claims.find((c) => c.quote === selectedText)!;
  const contextRow = page.locator('#claim-row-' + context.id);
  await expect(contextRow).toHaveAttribute('aria-expanded', 'true');
  await expect(contextRow.locator('.claim-text')).toHaveJSProperty('textContent', selectedText);
  await expect(
    page
      .getByRole('list', { name: 'Controlepunten' })
      .getByRole('button', { expanded: true })
      .filter({ has: page.locator('.claim-text') }),
  ).toHaveCount(1);
  expect(errors).toEqual([]);
});
