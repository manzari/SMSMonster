// Renders the landing page screenshots against the demo server. Run it through scripts/promo-shots.sh.
const { chromium, request } = require('playwright');
const base = 'http://127.0.0.1:8080/';
const OFFICE = '861234567890123';
const ALERTS = '861234567890456';
// Sizes the apppage engine expects: 1400x875 for browser frames, 720x1616 for phone frames.
const FORMATS = {
  web: { viewport: { width: 1000, height: 625 }, deviceScaleFactor: 1.4 },
  phone: { viewport: { width: 360, height: 808 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true },
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

(async () => {
  const api = await request.newContext({ baseURL: base, extraHTTPHeaders: { 'Content-Type': 'application/json' } });
  const stats = async () => { try { const r = await api.get('api/stats'); return r.ok() ? await r.json() : null; } catch { return null; } };
  const until = async (what, ok) => {
    for (let i = 0; i < 240; i++) { const s = await stats(); if (s && ok(s)) return; await sleep(250); }
    throw new Error('timed out waiting for ' + what);
  };
  const send = (to, text, modem_id) => api.post('api/messages', { data: { to, text, modem_id } });

  await until('two ready modems', (s) => s.modems.filter((m) => m.status === 'ready').length === 2);
  await api.patch('api/modems/' + OFFICE, { data: { name: 'Office SIM', phone_number: '+491701234567' } });
  await api.patch('api/modems/' + ALERTS, { data: { name: 'Alerts SIM', phone_number: '+491709876543' } });
  await api.post('api/webhooks', { data: { url: 'http://homeassistant.local:8123/api/webhook/smsmonster', secret: 's3cret', events: ['message.received', 'call.received'] } });
  await api.post('api/webhooks', { data: { url: 'https://n8n.example.org/webhook/sms-sent', events: ['message.sent', 'message.failed'] } });
  await api.post('api/webhooks', { data: { type: 'ntfy', url: 'https://ntfy.example.org/sms-alerts', events: ['message.received'] } });
  // Sent between the demo's incoming messages, so the list mixes both directions.
  await until('4 incoming messages', (s) => s.received >= 4);
  await send('+491761234567', 'Backup finished on nas-01: 412 GB, 0 errors.', OFFICE);
  await until('5 incoming messages', (s) => s.received >= 5);
  await send('+491525551234', 'Hi Lena, the meeting moved to 15:30 in room B. See you there! 😊', ALERTS);
  await until('6 incoming messages', (s) => s.received >= 6);
  await send('+4915112345678', 'Garage door has been open for 20 minutes.', ALERTS);
  await until('3 sent messages', (s) => s.sent >= 3 && s.queued === 0);

  const browser = await chromium.launch();
  for (const scheme of ['dark', 'light']) {
    for (const [kind, format] of Object.entries(FORMATS)) {
      const ctx = await browser.newContext({ ...format, colorScheme: scheme });
      const page = await ctx.newPage();
      const shot = (name) => page.screenshot({ path: `/out/${kind}-${name}-${scheme}.png` });
      const open = async (view, selector) => {
        await page.goto(base + '#' + view);
        if (selector) await page.waitForSelector(selector);
        await page.waitForTimeout(700);
      };
      await open('messages', '#msg-list li'); await shot('messages');
      await open('modems', '#modem-list > *'); await shot('modems');
      await open('send');
      await page.fill('#s-to', '+491761234567');
      await page.fill('#s-text', 'Hello from SMS Monster 👋 This message is long enough to be split into two parts, so the counter shows the part math.');
      await page.waitForTimeout(300); await shot('send');
      await open('webhooks', '#hook-list li'); await shot('webhooks');
      if (kind === 'web') {
        await open('modems', '#modem-list > *');
        await page.getByText('AT console').first().click();
        for (const cmd of ['AT+CSQ', 'AT+COPS?', 'AT+CPIN?']) { await page.fill('#at-cmd', cmd); await page.press('#at-cmd', 'Enter'); await page.waitForTimeout(700); }
        await shot('at-console');
        await page.keyboard.press('Escape'); await page.waitForTimeout(300);
        await page.getByText('USSD').first().click();
        await page.fill('#ussd-code', '*100#'); await page.press('#ussd-code', 'Enter'); await page.waitForTimeout(1500);
        await shot('ussd');
      }
      await ctx.close();
    }
  }
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
