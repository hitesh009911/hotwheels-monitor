const BASE = (import.meta.env.VITE_API_URL || 'http://localhost:8080').replace(/\/+$/, '');

export const API_URL = BASE;

export async function fetchStatus(signal) {
  const res = await fetch(`${BASE}/api/status`, { signal });
  if (!res.ok) throw new Error(`API returned ${res.status}`);
  return res.json();
}

export async function fetchAlertsConfig(signal) {
  const res = await fetch(`${BASE}/api/alerts_config`, { signal });
  if (!res.ok) throw new Error(`API returned ${res.status}`);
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
  if (!res.ok) throw new Error(`Save failed (${res.status})`);
  return res.json();
}

export function blinkitUrl(name, links = {}) {
  return links[name] || `https://blinkit.com/s/?q=${encodeURIComponent(name)}`;
}

export function parsePrice(priceStr) {
  const digits = String(priceStr || '').replace(/[^\d]/g, '');
  return digits ? Number(digits) : Number.POSITIVE_INFINITY;
}
