import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createHash } from 'node:crypto';
import { mkdirSync, readFileSync } from 'node:fs';
import { chromium } from 'playwright';

const base = process.env.TEST_BASE_URL || 'http://127.0.0.1:8765';
const activeCatalogs = JSON.parse(readFileSync('pretio/promos/catalog_app.json', 'utf8')).items;
const activeCatalogCount = activeCatalogs.length;
const activeCountryCount = new Set(activeCatalogs.flatMap(item => item.locations.map(loc => loc.country_code))).size;
const catalogCountFor = code => activeCatalogs.filter(item => item.locations.some(loc => loc.country_code === code)).length;
const globalDir = 'pretio/promos/highlights/global/';
const globalIndex = JSON.parse(readFileSync(globalDir + 'index.json', 'utf8'));
const globalOffers = globalIndex.countries.flatMap(({code}) =>
  JSON.parse(readFileSync(globalDir + code + '.json', 'utf8')).items.map(item => ({...item, country_code: code})));
const germanyOffer = globalOffers.find(item => item.country_code === 'DE' && item.valid_until && item.currency === 'EUR');
assert.ok(germanyOffer, 'expected at least one dated German offer');
const normalize = text => String(text || '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLocaleLowerCase('en');
const money = (value, currency) => new Intl.NumberFormat('en', {style: 'currency', currency}).format(Number(value));
mkdirSync('artifacts/screenshots', { recursive: true });
const browser = await chromium.launch({ headless: true });

async function openCatalog(page, query = '?country=DE') {
  const errors = [];
  page.on('pageerror', err => errors.push(err.message));
  const res = await page.goto(base + '/pretio/catalog/' + query, { waitUntil: 'domcontentloaded' });
  assert.equal(res?.status(), 200);
  await page.waitForFunction(() => {
    const text = document.querySelector('#result-summary')?.textContent || '';
    return text.startsWith('Showing ') || text.startsWith('Unable');
  });
  assert.equal((await page.locator('#result-summary').innerText()).startsWith('Unable'), false);
  return errors;
}

try {
  await test('Germany has exactly five official catalog entries and one dated highlight', async () => {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    const errors = await openCatalog(page);
    assert.equal(await page.locator('#country').inputValue(), 'DE');
    assert.equal(await page.locator('.catalog-card').count(), 5);
    const titles = await page.locator('.catalog-card h3').allInnerTexts();
    for (const name of ['Lidl', 'ALDI Süd', 'ALDI Nord', 'REWE', 'Kaufland']) {
      assert.ok(titles.some(s => s.includes(name)), 'missing retailer ' + name);
    }
    assert.equal(await page.locator('#stat-countries').innerText(), String(activeCountryCount));
    const links = await page.locator('.catalog-card a.card-action').evaluateAll(els => els.map(el => ({ href: el.href, rel: el.rel, target: el.target })));
    assert.equal(links.length, 5);
    assert.ok(links.every(x => x.href.startsWith('https://') && x.target === '_blank' && x.rel.includes('noopener')));
    await page.getByRole('tab', { name: /product highlights/i }).click();
    await page.waitForFunction(() => document.querySelectorAll('.highlight-card').length >= 1);
    const germanyCard = page.locator('.highlight-card').filter({
      has: page.getByRole('heading', {name: germanyOffer.product_name, exact: true})
    }).filter({has: page.locator('.price-now', {hasText: money(germanyOffer.promo_price, germanyOffer.currency)})}).first();
    await germanyCard.waitFor();
    assert.equal(await germanyCard.locator('h3').innerText(), germanyOffer.product_name);
    assert.equal(await germanyCard.locator('.price-now').innerText(), money(germanyOffer.promo_price, germanyOffer.currency));
    assert.equal(await germanyCard.locator('.price-old').innerText(), money(germanyOffer.normal_price, germanyOffer.currency));
    assert.match(await germanyCard.innerText(), /not a confirmed current offer/i);
    assert.deepEqual(errors, []);
    await page.screenshot({ path: 'artifacts/screenshots/pretio-catalog-germany-desktop.png', fullPage: true });
    await page.close();
  });

  await test('Search, retailer filter, reset, country switch and sharable query work', async () => {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = await openCatalog(page);
    await page.locator('#search').fill('Kaufland');
    assert.equal(await page.locator('.catalog-card').count(), 1);
    assert.match(await page.locator('.catalog-card').innerText(), /Kaufland/);
    assert.match(page.url(), /q=Kaufland/);
    await page.locator('#clear-filters').click();
    assert.equal(await page.locator('.catalog-card').count(), 5);
    await page.locator('#merchant').selectOption('Lidl');
    assert.equal(await page.locator('.catalog-card').count(), 1);
    await page.locator('#country').selectOption('ALL');
    assert.equal(await page.locator('.catalog-card').count(), activeCatalogCount);
    await page.locator('#search').fill('<img src=x onerror=alert(1)>');
    assert.equal(await page.locator('.catalog-card').count(), 0);
    assert.equal(await page.locator('#results img[src="x"]').count(), 0);
    assert.deepEqual(errors, []);
    await page.close();
  });

  await test('Product highlights across all countries can be searched', async () => {
    const page = await browser.newPage();
    const errors = await openCatalog(page, '?country=ALL&tab=highlights');
    await page.waitForFunction(() => {
      const summary = document.querySelector('#result-summary')?.textContent || '';
      return summary.startsWith('Showing ') && !document.querySelector('#results .loading');
    });
    assert.equal(await page.locator('.highlight-card').count(), globalOffers.length, 'all indexed offers must render');
    const query = germanyOffer.product_name;
    const expected = globalOffers.filter(item => normalize([
      item.product_name, item.retailer, item.brand, item.package_size, item.id
    ].join(' ')).includes(normalize(query.trim())));
    assert.ok(expected.length > 0 && expected.length < globalOffers.length, 'search must narrow results');
    await page.locator('#search').fill(query);
    assert.equal(await page.locator('.highlight-card').count(), expected.length);
    assert.deepEqual((await page.locator('.highlight-card h3').allInnerTexts()).sort(),
      expected.map(item => item.product_name).sort());
    assert.deepEqual(errors, []);
    await page.close();
  });

  await test('Global MY reader checks SHA and renders explicit regional labels', async () => {
    const catalog = activeCatalogs.find(item => item.id === 'giant-my-promotions');
    const feed = JSON.stringify({
      schema: 'pretio.product_highlights.v2', schema_version: 2, revision: 'fixture',
      country: 'MY', currency: 'MYR', generated_at: '2026-12-23T00:00:00Z',
      items: [{
        id: 'fixture', catalog_id: catalog.id, retailer: 'Giant', product_name: 'Synthetic test offer',
        normal_price: '10.00', promo_price: '8.00', currency: 'MYR',
        source_url: catalog.url, image_url: 'https://www.giant.com.my/fixture.png',
        observed_at: '2026-12-23T00:00:00Z', locations: [catalog.locations[0]]
      }]
    });
    const sha = createHash('sha256').update(feed).digest('hex');
    const index = {
      schema: 'pretio.product_highlights.index.v4', schema_version: 4, revision: 'fixture',
      countries: [{ code: 'MY', document_id: 'MY', revision: 'fixture', sha256: sha,
        url: 'https://maxqstudio.dev/pretio/promos/highlights/global/MY.json', timezone: 'Asia/Kuala_Lumpur' }]
    };
    const page = await browser.newPage();
    await page.route('**/promos/highlights/global/index.json', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(index) }));
    await page.route('**/promos/highlights/global/MY.json', route => route.fulfill({ status: 200, contentType: 'application/json', body: feed }));
    const errors = await openCatalog(page, '?country=MY&tab=highlights');
    const card = page.locator('.highlight-card', { hasText: 'Synthetic test offer' });
    await card.waitFor();
    assert.match(await card.innerText(), /Eligible area:/);
    assert.ok((await card.innerText()).includes(catalog.locations[0].province));
    assert.deepEqual(errors, []);
    await page.close();

    const tampered = await browser.newPage();
    await tampered.route('**/promos/highlights/global/index.json', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(index) }));
    await tampered.route('**/promos/highlights/global/MY.json', route => route.fulfill({ status: 200, contentType: 'application/json', body: feed + ' ' }));
    await openCatalog(tampered, '?country=MY&tab=highlights');
    await tampered.waitForFunction(() => document.body.textContent.includes('feeds unavailable'));
    assert.equal(await tampered.locator('.highlight-card').count(), 0);
    await tampered.close();
  });

  await test('IP country from same-origin Cloudflare trace is the initial market', async () => {
    const page = await browser.newPage();
    let externalLookupCount = 0;
    await page.route('**/cdn-cgi/trace', route => route.fulfill({
      status: 200, contentType: 'text/plain', body: 'h=localhost\nloc=ID\nip=203.0.113.50\n'
    }));
    await page.route('https://get.geojs.io/**', route => {
      externalLookupCount++;
      return route.fulfill({ status: 200, contentType: 'application/json', body: '{"country":"US"}' });
    });
    await openCatalog(page, '');
    assert.equal(await page.locator('#country').inputValue(), 'ID');
    assert.equal(await page.locator('.catalog-card').count(), catalogCountFor('ID'));
    assert.equal(externalLookupCount, 0);
    assert.match(page.url(), /country=ID/);
    await page.close();
  });

  await test('GeoJS country fallback works if own edge has no country', async () => {
    const page = await browser.newPage();
    await page.route('**/cdn-cgi/trace', route => route.fulfill({ status: 404, body: 'Not Found' }));
    await page.route('https://get.geojs.io/**', route => route.fulfill({
      status: 200, contentType: 'application/json', headers: { 'access-control-allow-origin': '*' }, body: '{"country":"CL","ip":"203.0.113.7"}'
    }));
    await openCatalog(page, '');
    assert.equal(await page.locator('#country').inputValue(), 'CL');
    assert.equal(await page.locator('.catalog-card').count(), catalogCountFor('CL'));
    await page.close();
  });

  await test('All countries is the fallback when IP detection fails or is unsupported', async () => {
    const page = await browser.newPage({ locale: 'en-US' });
    await page.route('**/cdn-cgi/trace', route => route.fulfill({ status: 404, body: 'No edge' }));
    await page.route('https://get.geojs.io/**', route => route.fulfill({ status: 503, body: 'No geo service' }));
    await openCatalog(page, '');
    assert.equal(await page.locator('#country').inputValue(), 'ALL');
    assert.equal(await page.locator('.catalog-card').count(), activeCatalogCount);
    assert.doesNotMatch(page.url(), /country=/);
    await page.close();

    const pageUnsupported = await browser.newPage();
    await pageUnsupported.route('**/cdn-cgi/trace', route => route.fulfill({
      status: 200, contentType: 'text/plain', body: 'loc=JP\n'
    }));
    await openCatalog(pageUnsupported, '');
    assert.equal(await pageUnsupported.locator('#country').inputValue(), 'ALL');
    await pageUnsupported.close();
  });

  await test('Explicit country link and manually saved market override IP geolocation', async () => {
    const context = await browser.newContext();
    const page = await context.newPage();
    let ipLookupCount = 0;
    await page.route('**/cdn-cgi/trace', route => {
      ipLookupCount++;
      return route.fulfill({ status: 200, contentType: 'text/plain', body: 'loc=US\n' });
    });
    await openCatalog(page, '?country=DE');
    assert.equal(await page.locator('#country').inputValue(), 'DE');
    assert.equal(ipLookupCount, 0, 'explicit link should never make an IP lookup');
    await page.locator('#country').selectOption('ID');
    assert.equal(await page.locator('.catalog-card').count(), catalogCountFor('ID'));
    await page.goto(base + '/pretio/catalog/', { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => (document.querySelector('#result-summary')?.textContent || '').startsWith('Showing '));
    assert.equal(await page.locator('#country').inputValue(), 'ID', 'manually saved market should persist');
    assert.equal(ipLookupCount, 0, 'saved market should not make an IP lookup');
    await page.goto(base + '/pretio/catalog/?country=CH', { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => (document.querySelector('#result-summary')?.textContent || '').startsWith('Showing '));
    assert.equal(await page.locator('#country').inputValue(), 'CH', 'explicit link outranks stored selection');
    await context.close();
  });

  await test('Mobile layout fits screen and provides search, tabs and cards', async () => {
    const page = await browser.newPage({ viewport: { width: 360, height: 800 }, isMobile: true, hasTouch: true });
    const errors = await openCatalog(page);
    assert.equal(await page.locator('.catalog-card').count(), 5);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth);
    assert.equal(overflow, false, 'unexpected horizontal overflow at 360px');
    await page.locator('#search').fill('Lidl');
    assert.equal(await page.locator('.catalog-card').count(), 1);
    await page.locator('#list-view').click();
    assert.equal(await page.locator('#list-view').getAttribute('aria-pressed'), 'true');
    assert.deepEqual(errors, []);
    await page.screenshot({ path: 'artifacts/screenshots/pretio-catalog-germany-mobile.png', fullPage: true });
    await page.close();
  });
} finally {
  await browser.close();
}
