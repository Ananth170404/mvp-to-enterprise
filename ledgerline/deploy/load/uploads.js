// Load test for Ledgerline's upload path (guide Chapter 11).
//
// Signs in once with the development login, then uploads invoices at a rising
// rate. Each upload is the same PDF with a unique comment appended after %%EOF,
// so every request is a NEW invoice (identical files are, by design, the same
// invoice) and the whole path runs: save, store, queue, extract.
//
//   docker compose --profile load run --rm k6 run /scripts/uploads.js
//   docker compose --profile load run --rm -e RATES=2,5,10 -e STAGE=60s k6 run /scripts/uploads.js
//
// RATES: uploads per second for each stage. STAGE: how long each stage holds.
// Needs DEV_LOGIN (local only) and a raised upload limit: the default of 120
// uploads per user per hour is what a person needs, not a load test
// (RATE_LIMITS=upload=100000/3600 in .env; never in production).

import http from 'k6/http';
import { check, sleep } from 'k6';
import exec from 'k6/execution';
import { Trend, Counter } from 'k6/metrics';

const BASE_URL = __ENV.BASE_URL || 'http://api:8000';
const EMAIL = __ENV.EMAIL || 'priya@acme.example';
const RATES = (__ENV.RATES || '1,2,5,10,20').split(',').map(Number);
const STAGE = __ENV.STAGE || '60s';

const manifest = JSON.parse(open(__ENV.MANIFEST || '/data/load/manifest.json'));
const pdfItem = manifest.invoices.find((i) => i.file.endsWith('.pdf'));
const BASE_PDF = new Uint8Array(open(`${(__ENV.MANIFEST || '/data/load/manifest.json').replace(/manifest\.json$/, '')}${pdfItem.file}`, 'b'));

const uploadDuration = new Trend('upload_duration', true);
const rejected = new Counter('upload_rejected');   // 429: told to slow down
const unavailable = new Counter('upload_unavailable'); // 503: shed or not ready

// A ramp of constant-rate stages: k6 starts as many virtual users as it needs
// to hold each rate, so a slow server shows up as latency and dropped
// iterations, not as a quietly lower rate.
const stages = [];
for (const rate of RATES) {
  stages.push({ target: rate, duration: '10s' });
  stages.push({ target: rate, duration: STAGE });
}

export const options = {
  scenarios: {
    uploads: {
      executor: 'ramping-arrival-rate',
      startRate: 1,
      timeUnit: '1s',
      preAllocatedVUs: 20,
      maxVUs: 300,
      stages,
    },
  },
  thresholds: {
    // The upload SLOs (app/slo.py), as pass/fail lines for the run.
    'http_req_failed{name:upload}': ['rate<0.005'],
    'upload_duration': ['p(99)<1000'],
  },
  summaryTrendStats: ['med', 'p(95)', 'p(99)', 'max'],
};

export function setup() {
  // The API may still be starting (right after `docker compose up` or a restart).
  for (let i = 0; i < 30 && http.get(`${BASE_URL}/readyz`).status !== 200; i++) sleep(2);
  const page = http.get(`${BASE_URL}/login`);
  if (page.status !== 200) throw new Error(`${BASE_URL}/login answered ${page.status}: is the API up?`);
  const match = page.body.match(new RegExp(`value="([0-9a-f-]{36})"[^<]*>\\s*[^<]*<span class="muted">[^<]*${EMAIL.replace('.', '\\.')}`));
  if (!match) throw new Error(`No user ${EMAIL} on the sign-in page: is DEV_LOGIN on?`);
  const login = http.post(`${BASE_URL}/login`, { user_id: match[1] }, { redirects: 0 });
  const session = login.cookies.ll_session && login.cookies.ll_session[0].value;
  if (!session) throw new Error(`Sign-in failed: HTTP ${login.status}`);
  const list = http.get(`${BASE_URL}/invoices`, { cookies: { ll_session: session } });
  const token = list.body.match(/name="csrf_token" value="([0-9a-f]+)"/);
  if (!token) throw new Error('No CSRF token on /invoices.');
  return { session, csrf: token[1] };
}

export default function (auth) {
  const text = `\n%load-test ${exec.scenario.iterationInTest} ${Date.now()}\n`;
  const suffix = new Uint8Array(text.length);
  for (let i = 0; i < text.length; i++) suffix[i] = text.charCodeAt(i); // ASCII
  const body = new Uint8Array(BASE_PDF.length + suffix.length);
  body.set(BASE_PDF);
  body.set(suffix, BASE_PDF.length);

  const res = http.post(
    `${BASE_URL}/invoices`,
    { csrf_token: auth.csrf, file: http.file(body.buffer, `load-${exec.scenario.iterationInTest}.pdf`, 'application/pdf') },
    { cookies: { ll_session: auth.session }, redirects: 0, tags: { name: 'upload' }, timeout: '30s' },
  );
  uploadDuration.add(res.timings.duration);
  if (res.status === 429) rejected.add(1);
  if (res.status === 503) unavailable.add(1);
  check(res, { 'uploaded (303)': (r) => r.status === 303 });
}
