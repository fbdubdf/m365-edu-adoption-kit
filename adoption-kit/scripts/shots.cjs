// 대시보드 화면 확인: 데스크톱 1440x900, 모바일 390x844 스크린숏 + 콘솔 오류 수집.
// Playwright는 이 저장소에 설치하지 않았으므로, Playwright가 있는 폴더에서 실행한다.
//   cd <playwright를 설치한 폴더> && node /path/to/adoption-kit/scripts/shots.cjs [BASE] [OUT_DIR]
const path = require('path');
const { createRequire } = require('module');
const req = createRequire(path.join(process.cwd(), 'package.json'));
const { chromium } = req('playwright');

const BASE = process.argv[2] || 'http://127.0.0.1:8000';
const OUT = process.argv[3] || path.join(__dirname, '..', 'docs', 'shots');

async function capture(browser, name, opts, interact) {
  const ctx = await browser.newContext({ locale: 'ko-KR', timezoneId: 'Asia/Seoul', ...opts });
  const page = await ctx.newPage();
  const problems = [];
  page.on('console', (m) => { if (m.type() === 'error' || m.type() === 'warning') problems.push(`console.${m.type()}: ${m.text()}`); });
  page.on('pageerror', (e) => problems.push(`pageerror: ${e.message}`));
  page.on('requestfailed', (r) => problems.push(`requestfailed: ${r.url()} ${r.failure() && r.failure().errorText}`));
  page.on('response', (r) => { if (r.status() >= 400) problems.push(`http ${r.status()}: ${r.url()}`); });
  await page.goto(BASE + '/', { waitUntil: 'networkidle' });
  await page.waitForSelector('#schools-body tr td .school-btn');
  await page.waitForSelector('#detail .trend svg');
  await page.waitForTimeout(300);
  await page.screenshot({ path: path.join(OUT, `${name}.png`) });
  await page.screenshot({ path: path.join(OUT, `${name}-full.png`), fullPage: true });
  const checks = await page.evaluate(() => {
    const unlabeled = [...document.querySelectorAll('select, input')].filter((c) => !document.querySelector(`label[for="${c.id}"]`)).map((c) => c.id);
    const btnNoName = [...document.querySelectorAll('button')].filter((b) => !(b.textContent.trim() || b.getAttribute('aria-label'))).length;
    const overflowX = document.documentElement.scrollWidth > document.documentElement.clientWidth + 1;
    return { unlabeled, btnNoName, overflowX, rows: document.querySelectorAll('#schools-body tr').length,
             banner: document.getElementById('data-banner').innerText.slice(0, 40) };
  });
  if (interact) await interact(page);
  await ctx.close();
  return { name, problems, checks };
}

(async () => {
  const browser = await chromium.launch();
  const results = [];
  results.push(await capture(browser, 'desktop', { viewport: { width: 1440, height: 900 } }, async (page) => {
    // 키보드: 첫 Tab은 '본문 바로가기'
    await page.keyboard.press('Tab');
    const first = await page.evaluate(() => document.activeElement.textContent.trim());
    if (first !== '본문 바로가기') throw new Error('첫 포커스가 건너뛰기 링크가 아님: ' + first);
    // 상호작용: 7일 기간, 정체 학교만, 학교 상세 열기
    await page.click('button[data-period="D7"]');
    await page.waitForFunction(() => document.querySelector('button[data-period="D7"]').getAttribute('aria-pressed') === 'true');
    await page.waitForLoadState('networkidle');
    await page.selectOption('#f-status', 'stalled');
    await page.waitForLoadState('networkidle');
    await page.waitForTimeout(200);
    await page.locator('#schools-body .school-btn').nth(1).click();
    await page.waitForLoadState('networkidle');
    await page.waitForTimeout(300);
    await page.locator('#schools-panel').screenshot({ path: path.join(OUT, 'desktop-schools-stalled-D7.png') });
    await page.locator('#insights-panel').screenshot({ path: path.join(OUT, 'desktop-insights.png') });
  }));
  results.push(await capture(browser, 'mobile', {
    viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true,
  }, async (page) => {
    await page.locator('#schools-body .school-btn').first().click();
    await page.waitForLoadState('networkidle');
    await page.waitForTimeout(1500);
    await page.screenshot({ path: path.join(OUT, 'mobile-detail.png') });
  }));
  // 인쇄용 보고서(있으면): 화면 미리보기 + A4 PDF로 페이지 수 확인
  const fs = require('fs');
  const report = path.join(__dirname, '..', 'out', 'report.html');
  if (fs.existsSync(report)) {
    const ctx = await browser.newContext({ viewport: { width: 1000, height: 1300 }, locale: 'ko-KR' });
    const page = await ctx.newPage();
    const problems = [];
    page.on('console', (m) => { if (m.type() === 'error') problems.push(m.text()); });
    page.on('request', (r) => { if (!r.url().startsWith('file://')) problems.push('external request: ' + r.url()); });
    await page.goto('file://' + report);
    await page.screenshot({ path: path.join(OUT, 'report-preview.png') });
    const pdf = await page.pdf({ format: 'A4', printBackground: true });
    const pages = (pdf.toString('latin1').match(/\/Type\s*\/Page[^s]/g) || []).length;
    results.push({ name: 'report', problems, checks: { unlabeled: [], btnNoName: 0, overflowX: false, a4Pages: pages } });
    await ctx.close();
  }
  await browser.close();
  console.log(JSON.stringify(results, null, 2));
  const bad = results.some((r) => r.problems.length || r.checks.unlabeled.length || r.checks.btnNoName || r.checks.overflowX);
  process.exit(bad ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(2); });
