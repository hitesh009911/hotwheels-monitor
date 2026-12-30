const DEFAULT_BASE =
  typeof window !== 'undefined' && window.location.port === '5173'
    ? 'http://localhost:8080'
    : '';

const BASE = (import.meta.env.VITE_API_URL || DEFAULT_BASE).replace(/\/+$/, '');

export const API_URL = BASE || (typeof window !== 'undefined' ? window.location.origin : 'http://localhost:8080');

async function parseError(res, fallback) {
  try {
    const body = await res.json();
    if (body?.error) return body.error;
  } catch {
    // ignore non-json error bodies
  }
  return `${fallback} (${res.status})`;
}

export async function fetchStatus(signal) {
  const res = await fetch(`${BASE}/api/status`, { signal });
  if (!res.ok) throw new Error(await parseError(res, 'API error'));
  return res.json();
}

export async function addAddress({ name, coords, scanNow = true }) {
  const res = await fetch(`${BASE}/api/addresses`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, coords, scan_now: scanNow }),
  });
  if (!res.ok) throw new Error(await parseError(res, 'Could not save address'));
  return res.json();
}

export async function deleteAddress(id) {
  const res = await fetch(`${BASE}/api/addresses/${encodeURIComponent(id)}`, {
    method: 'DELETE',
  });
  if (!res.ok) throw new Error(await parseError(res, 'Could not delete address'));
  return res.json();
}

export async function triggerScan(addressId) {
  const res = await fetch(`${BASE}/api/scan`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(addressId ? { address_id: addressId } : {}),
  });
  if (!res.ok) throw new Error(await parseError(res, 'Could not start scan'));
  return res.json();
}

export async function scanCollectorStores(storeIds, timeoutMs = 30000) {
  const ac = new AbortController();
  const timer = setTimeout(() => ac.abort(), timeoutMs);
  try {
    const res = await fetch(`${BASE}/api/scan-stores`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(storeIds?.length ? { store_ids: storeIds } : {}),
      signal: ac.signal,
    });
    if (!res.ok) throw new Error(await parseError(res, 'Could not scan online stores'));
    return res.json();
  } catch (err) {
    if (err.name === 'AbortError') throw new Error('Online store scan timed out. Try again.');
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

export async function fetchAlertsConfig(signal) {
  const res = await fetch(`${BASE}/api/alerts_config`, { signal });
  if (!res.ok) throw new Error(await parseError(res, 'API error'));
  return res.json();
}

export async function saveAlertsConfig(payload, apiKey) {
  const headers = { 'Content-Type': 'application/json' };
  if (apiKey) headers['X-API-Key'] = apiKey;
  const res = await fetch(`${BASE}/api/alerts_config`, {
    method: 'POST',
    headers,
    body: JSON.stringify(payload),
  });
  if (res.status === 401) throw new Error('Invalid or missing API key');
  if (!res.ok) throw new Error(await parseError(res, 'Save failed'));
  return res.json();
}

export function resolveCarLink(car, links = {}) {
  const direct = car?.url || links[car?.name] || '';
  if (direct) return { url: direct, isDirect: true };
  return {
    url: `https://blinkit.com/s/?q=${encodeURIComponent(car?.name || 'hot wheels')}`,
    isDirect: false,
  };
}

export function parsePrice(priceStr) {
  const digits = String(priceStr || '').replace(/[^\d]/g, '');
  return digits ? Number(digits) : Number.POSITIVE_INFINITY;
}
