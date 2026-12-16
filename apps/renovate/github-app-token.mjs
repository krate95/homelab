// Prints a GitHub App installation token for RENOVATE_REPOSITORIES on stdout.
// Open-source Renovate can't authenticate as an App by itself: it needs an
// installation token, and those expire after an hour, so mint one per run.
import { createSign } from 'node:crypto';
import { readFileSync } from 'node:fs';

// Plain string concatenation, no template literals: Flux would read them as variables.

const appId = process.env.GITHUB_APP_ID;
const repo = process.env.RENOVATE_REPOSITORIES;
const key = readFileSync(process.env.GITHUB_APP_PRIVATE_KEY_FILE, 'utf8');
const api = process.env.GITHUB_API_URL ?? 'https://api.github.com';

const b64 = (value) => Buffer.from(JSON.stringify(value)).toString('base64url');
const now = Math.floor(Date.now() / 1000);
// GitHub allows at most 10 minutes; backdate iat for clock skew.
const unsigned = b64({ alg: 'RS256', typ: 'JWT' }) + '.' + b64({ iat: now - 60, exp: now + 540, iss: appId });
const jwt = unsigned + '.' + createSign('RSA-SHA256').update(unsigned).sign(key, 'base64url');

const headers = {
  Accept: 'application/vnd.github+json',
  Authorization: 'Bearer ' + jwt,
  'X-GitHub-Api-Version': '2022-11-28',
};

async function call(method, path) {
  const res = await fetch(api + path, { method, headers });
  if (!res.ok) throw new Error(method + ' ' + path + ': HTTP ' + res.status + ' ' + (await res.text()));
  return res.json();
}

const installation = await call('GET', '/repos/' + repo + '/installation');
const { token } = await call('POST', '/app/installations/' + installation.id + '/access_tokens');
process.stdout.write(token);
