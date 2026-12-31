import http from 'k6/http';
import { check, sleep } from 'k6';

// Small, free-tier-safe smoke load test for HookRelay event ingestion.
// Default: 2 VUs * 10 iterations = 20 events (~100-160 Upstash Redis commands total).
// Usage:
//   k6 run -e BASE_URL=https://hookrelay-api.onrender.com \
//          -e API_KEY=hr_live_... \
//          -e ENDPOINT_ID=<uuid> \
//          loadtests/ingest.js

const BASE_URL = (__ENV.BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '');
const API_KEY = __ENV.API_KEY || '';
const ENDPOINT_ID = __ENV.ENDPOINT_ID || '';
const VUS = Number(__ENV.VUS || 2);
const ITERATIONS = Number(__ENV.ITERATIONS || 10);

export const options = {
  vus: VUS,
  iterations: VUS * ITERATIONS,
  thresholds: {
    http_req_failed: ['rate<0.05'],
    http_req_duration: ['p(95)<2000'],
  },
};

export function setup() {
  if (!API_KEY || !ENDPOINT_ID) {
    throw new Error('Pass -e API_KEY=... and -e ENDPOINT_ID=... before running k6.');
  }
  const livez = http.get(`${BASE_URL}/livez`);
  check(livez, { 'livez returns 200': (r) => r.status === 200 });
}

export default function () {
  const idemKey = `k6-${__VU}-${__ITER}-${Date.now()}`;
  const payload = JSON.stringify({
    endpoint_id: ENDPOINT_ID,
    event_type: 'loadtest.ping',
    payload: {
      dummy: true,
      source: 'k6-smoke',
      vu: __VU,
      iter: __ITER,
    },
  });

  const res = http.post(`${BASE_URL}/api/v1/events`, payload, {
    headers: {
      'Content-Type': 'application/json',
      'X-API-Key': API_KEY,
      'Idempotency-Key': idemKey,
    },
    timeout: '10s',
  });

  check(res, {
    'ingest returns 202': (r) => r.status === 202,
    'body has pending status': (r) => {
      try {
        return JSON.parse(r.body).status === 'pending';
      } catch {
        return false;
      }
    },
  });

  sleep(0.2);
}
