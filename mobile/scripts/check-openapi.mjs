import fs from 'node:fs';

const spec = JSON.parse(fs.readFileSync(new URL('../openapi.json', import.meta.url), 'utf8'));
const checks = [
  ['get', '/api/v1/health'],
  ['post', '/api/v1/auth/register'], ['post', '/api/v1/auth/login'], ['post', '/api/v1/auth/refresh'],
  ['post', '/api/v1/auth/logout'], ['post', '/api/v1/auth/logout-all'], ['post', '/api/v1/auth/verify-email'],
  ['post', '/api/v1/auth/resend-verification'], ['post', '/api/v1/auth/forgot-password'],
  ['post', '/api/v1/auth/reset-password'], ['post', '/api/v1/auth/change-password'], ['get', '/api/v1/auth/sessions'],
  ['delete', '/api/v1/auth/sessions/{session_id}'], ['get', '/api/v1/users/me'], ['patch', '/api/v1/users/me'],
  ['delete', '/api/v1/users/me'], ['get', '/api/v1/users/me/preferences'], ['patch', '/api/v1/users/me/preferences'],
  ['get', '/api/v1/geospatial/study-areas'], ['get', '/api/v1/geospatial/coverage'],
  ['get', '/api/v1/geospatial/features'], ['get', '/api/v1/geospatial/network/edges'],
  ['get', '/api/v1/routes/modes'], ['post', '/api/v1/routes/optimize'], ['post', '/api/v1/routes/compare'],
  ['post', '/api/v1/routes/exposure'], ['get', '/api/v1/routes/pura/status'],
  ['post', '/api/v1/routes/pura/departure-times'], ['post', '/api/v1/routes/pura/optimize'],
  ['post', '/api/v1/routes/pura/compare'], ['get', '/api/v1/environment/current'],
  ['get', '/api/v1/environment/forecast'], ['get', '/api/v1/environment/providers/status'],
  ['get', '/api/v1/environment/layers'], ['get', '/api/v1/environment/heatmap'],
  ['get', '/api/v1/environment/pollution-map'], ['get', '/api/v1/environment/road-exposure'],
  ['get', '/api/v1/navigation/status'], ['post', '/api/v1/navigation/sessions'],
  ['get', '/api/v1/navigation/sessions/{session_id}'], ['post', '/api/v1/navigation/sessions/{session_id}/location'],
  ['post', '/api/v1/navigation/sessions/{session_id}/{action}'], ['get', '/api/v1/navigation/sessions/{session_id}/instructions'],
];

const missing = checks.filter(([method, path]) => !spec.paths[path]?.[method]);
if (missing.length) {
  for (const [method, path] of missing) process.stderr.write(`FAIL ${method.toUpperCase()} ${path}\n`);
  process.exitCode = 1;
} else {
  process.stdout.write(`PASS ${checks.length} mobile method/path contracts found in the checked-in loopback OpenAPI document (${Object.keys(spec.paths).length} total paths).\n`);
}

const schemas = spec.components?.schemas ?? {};
for (const [name, properties] of Object.entries({ Registration: ['email', 'password', 'full_name'], Journey: ['origin', 'destination', 'study_area', 'mode'], Location: ['latitude', 'longitude', 'observed_at', 'accuracy_m'], DepartureWindow: ['departure_time', 'latest_departure_time', 'candidate_interval_minutes'], ErrorEnvelope: ['error'] })) {
  const absent = properties.filter(key => !schemas[name]?.properties?.[key]);
  if (absent.length) {
    process.stderr.write(`FAIL schema ${name} missing fields: ${absent.join(', ')}\n`);
    process.exitCode = 1;
  }
}
