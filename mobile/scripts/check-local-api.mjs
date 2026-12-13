import fs from 'node:fs';

const base = (process.env.EXPO_PUBLIC_API_BASE_URL || 'http://127.0.0.1:8000/api/v1').replace(/\/$/, '');
const url = new URL(base);
const host = url.hostname.toLowerCase();
const privateIPv4 = /^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(host);
if (!['localhost', '127.0.0.1', '::1'].includes(host) && !privateIPv4) {
  throw new Error('The local integration probe accepts loopback/private hosts only.');
}
if (url.username || url.password || !['http:', 'https:'].includes(url.protocol)) {
  throw new Error('Use a local HTTP(S) URL without embedded credentials.');
}

const endpoints = ['/health', '/routes/modes', '/navigation/status', '/environment/providers/status', '/geospatial/study-areas'];
const controller = new AbortController();
const timeout = setTimeout(() => controller.abort(), 5_000);
try {
  for (const path of endpoints) {
    const response = await fetch(`${base}${path}`, { signal: controller.signal, headers: { Accept: 'application/json' } });
    if (!response.ok) throw new Error(`${path} returned HTTP ${response.status}`);
    const body = await response.json();
    if (!body || typeof body !== 'object') throw new Error(`${path} did not return a JSON object`);
    if (path === '/routes/modes' && !Array.isArray(body.modes)) throw new Error('Route mode response did not contain modes.');
    if (path === '/navigation/status' && typeof body.raw_gps_persisted !== 'boolean') throw new Error('Navigation privacy status was missing.');
    if (path === '/geospatial/study-areas' && !Array.isArray(body.study_areas)) throw new Error('Study-area response did not contain the expected list.');
    process.stdout.write(`PASS GET ${path}${path === '/geospatial/study-areas' ? ` (${body.study_areas.length} active areas)` : ''}\n`);
  }
  const openapi = await fetch(`${url.origin}/openapi.json`, { signal: controller.signal, headers: { Accept: 'application/json' } });
  if (!openapi.ok) throw new Error(`/openapi.json returned HTTP ${openapi.status}`);
  const spec = await openapi.json();
  if (!spec.paths || Object.keys(spec.paths).length < 40 || spec.servers?.length) throw new Error('Expected local OpenAPI paths without external server URLs.');
  fs.writeFileSync(new URL('../openapi.json', import.meta.url), JSON.stringify(spec, null, 2));
  process.stdout.write(`PASS GET /openapi.json (${Object.keys(spec.paths).length} paths; refreshed local spec; no external server URL)\n`);
  const readiness = await fetch(`${url.origin}/ready`, { signal: controller.signal, headers: { Accept: 'application/json' } });
  if (!readiness.ok) throw new Error(`/ready returned HTTP ${readiness.status}`);
  process.stdout.write('PASS GET /ready\n');
  const protectedResponse = await fetch(`${base}/users/me`, { signal: controller.signal, headers: { Accept: 'application/json' } });
  if (protectedResponse.status !== 401) throw new Error(`/users/me without a token returned HTTP ${protectedResponse.status}, expected 401`);
  const error = await protectedResponse.json();
  if (!error.error?.code || !error.error?.message) throw new Error('Unauthenticated response did not match ErrorEnvelope.');
  process.stdout.write('PASS GET /users/me rejects unauthenticated access with ErrorEnvelope\n');
  process.stdout.write(`PASS local API contract probe: ${endpoints.length + 3} GET checks; no mutations or account emails.\n`);
} catch (error) {
  if (error instanceof TypeError || (error instanceof Error && error.name === 'AbortError')) {
    process.stdout.write('SKIP local API integration: the configured loopback/private API is not reachable.\n');
    process.exitCode = 2;
  } else {
    process.stderr.write(`FAIL local API integration: ${error instanceof Error ? error.message : 'unknown error'}\n`);
    process.exitCode = 1;
  }
} finally {
  clearTimeout(timeout);
}
