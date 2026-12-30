import { useCallback, useEffect, useMemo, useState } from 'react';
import { API_URL, blinkitUrl, fetchStatus, parsePrice } from './api.js';
import AlertsPanel from './components/AlertsPanel.jsx';

const REFRESH_MS = 15000;

function stockClass(status) {
  if (status === 'IN STOCK') return 'in';
  if (status === 'OUT OF STOCK') return 'out';
  return 'unknown';
}

function storeStateClass(state) {
  const s = String(state || '').toUpperCase();
  if (s === 'OPEN') return 'open';
  if (s === 'CLOSED') return 'closed';
  return 'offline';
}

export default function App() {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [refreshing, setRefreshing] = useState(false);
  const [showAlerts, setShowAlerts] = useState(false);

  const [query, setQuery] = useState('');
  const [locationFilter, setLocationFilter] = useState('all');
  const [statusFilter, setStatusFilter] = useState('all');
  const [sortBy, setSortBy] = useState('status');

  const load = useCallback(async (signal) => {
    setRefreshing(true);
    try {
      const json = await fetchStatus(signal);
      setData(json);
      setError('');
    } catch (err) {
      if (err.name !== 'AbortError') {
        setError(`Could not reach API (${API_URL}): ${err.message}`);
      }
    } finally {
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    const ac = new AbortController();
    load(ac.signal);
    const id = setInterval(() => load(), REFRESH_MS);
    return () => {
      ac.abort();
      clearInterval(id);
    };
  }, [load]);

  const addresses = data?.addresses || [];
  const cars = data?.cars || [];
  const links = data?.links || {};
  const recentlyAdded = data?.recently_added || [];
  const watchlist = data?.watchlist || [];

  const filteredCars = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = cars.filter((c) => {
      if (locationFilter !== 'all' && c.location.toLowerCase() !== locationFilter.toLowerCase()) {
        return false;
      }
      if (statusFilter === 'in' && c.status !== 'IN STOCK') return false;
      if (statusFilter === 'out' && c.status !== 'OUT OF STOCK') return false;
      if (q && !c.name.toLowerCase().includes(q) && !c.location.toLowerCase().includes(q)) {
        return false;
      }
      return true;
    });

    if (sortBy === 'price-asc') {
      return [...list].sort((a, b) => parsePrice(a.price) - parsePrice(b.price));
    }
    if (sortBy === 'price-desc') {
      return [...list].sort((a, b) => parsePrice(b.price) - parsePrice(a.price));
    }
    if (sortBy === 'name') {
      return [...list].sort((a, b) => a.name.localeCompare(b.name));
    }
    return list;
  }, [cars, query, locationFilter, statusFilter, sortBy]);

  const totalInStock = cars.filter((c) => c.status === 'IN STOCK').length;
  const isLive = data?.report_status?.toLowerCase().includes('live') && !error;

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <img src="/banner.jpg" alt="" />
          <div>
            <h1>Hot Wheels Monitor</h1>
            <p className="brand-sub">Blinkit stock across tracked dark stores</p>
          </div>
        </div>

        <div className="topbar-actions">
          <span className={`status-pill ${error ? 'error' : isLive ? 'live' : ''}`}>
            <span className="status-dot" />
            {error ? 'Disconnected' : data ? (isLive ? 'Live' : 'Idle') : 'Connecting…'}
          </span>
          <button className="btn" onClick={() => load()} disabled={refreshing}>
            {refreshing ? 'Refreshing…' : 'Refresh'}
          </button>
          <button className="btn" onClick={() => setShowAlerts(true)}>
            Alerts
          </button>
        </div>
      </header>

      {error && (
        <div className="notice error">
          {error}. If the Render free tier just woke up, wait a few seconds and click Refresh.
        </div>
      )}

      <section aria-label="Locations">
        <div className="section-head">
          <h2>Locations</h2>
          <span className="section-meta">
            {data?.snapshot_updated
              ? `Snapshot: ${data.snapshot_updated}`
              : data?.updated_at
                ? `Checked: ${data.updated_at}`
                : '—'}
          </span>
        </div>

        {addresses.length === 0 ? (
          <div className="notice">
            No locations reported yet. Push a scan from your PC with <code>monitor.py</code> or configure <code>CONFIG_YAML</code> on Render.
          </div>
        ) : (
          <div className="locations-grid">
            {addresses.map((loc) => {
              const selected = locationFilter.toLowerCase() === loc.name.toLowerCase();
              return (
                <button
                  key={loc.name}
                  type="button"
                  className={`loc-card ${selected ? 'selected' : ''}`}
                  onClick={() => setLocationFilter(selected ? 'all' : loc.name)}
                >
                  <div className="loc-top">
                    <span className="loc-name">{loc.name}</span>
                    <span className={`state-badge ${storeStateClass(loc.store_state)}`}>
                      {loc.store_state || 'OFFLINE'}
                    </span>
                  </div>
                  <div className="loc-stats">
                    <span className="loc-count">
                      {loc.in_stock ?? '—'} <span>/ {loc.listed ?? '—'} in stock</span>
                    </span>
                    <span className="loc-time">{loc.last_seen || '—'}</span>
                  </div>
                </button>
              );
            })}
          </div>
        )}
      </section>

      <div className="layout">
        <section className="panel" aria-label="Stock list">
          <div className="controls">
            <input
              type="search"
              className="input search"
              placeholder="Search car name…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <select
              className="select"
              value={locationFilter}
              onChange={(e) => setLocationFilter(e.target.value)}
              aria-label="Filter by location"
            >
              <option value="all">All locations</option>
              {addresses.map((a) => (
                <option key={a.name} value={a.name}>{a.name}</option>
              ))}
            </select>
            <select
              className="select"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              aria-label="Filter by status"
            >
              <option value="all">All status ({cars.length})</option>
              <option value="in">In stock ({totalInStock})</option>
              <option value="out">Out of stock ({cars.length - totalInStock})</option>
            </select>
            <select
              className="select"
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value)}
              aria-label="Sort cars"
            >
              <option value="status">Sort: Availability</option>
              <option value="price-asc">Price: Low to high</option>
              <option value="price-desc">Price: High to low</option>
              <option value="name">Name: A to Z</option>
            </select>
          </div>

          <div className="table-wrap">
            {filteredCars.length === 0 ? (
              <div className="empty">
                <strong>{cars.length === 0 ? 'Waiting for stock data' : 'No matching cars'}</strong>
                {cars.length === 0
                  ? 'Run monitor.py on your home PC with INGEST_URL and API_KEY to populate this table.'
                  : 'Try clearing the search or filter.'}
              </div>
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>Car</th>
                    <th>Location</th>
                    <th className="num">Price</th>
                    <th>Status</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {filteredCars.map((car) => {
                    const url = blinkitUrl(car.name, links);
                    return (
                      <tr key={`${car.location}-${car.name}`}>
                        <td>
                          <a className="car-name" href={url} target="_blank" rel="noreferrer">
                            {car.name}
                          </a>
                        </td>
                        <td className="loc-cell">{car.location}</td>
                        <td className="price">{car.price}</td>
                        <td>
                          <span className={`stock-tag ${stockClass(car.status)}`}>
                            {car.status}
                          </span>
                        </td>
                        <td>
                          <a className="buy-link" href={url} target="_blank" rel="noreferrer">
                            Open
                          </a>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </div>
        </section>

        <aside className="sidebar">
          <section className="panel" aria-label="Recently added">
            <div className="panel-head">
              <span>Recently added</span>
              <span className="section-meta">{recentlyAdded.length}</span>
            </div>
            {recentlyAdded.length === 0 ? (
              <div className="empty">No recent drops logged yet.</div>
            ) : (
              <div className="feed-list">
                {recentlyAdded.map((item, i) => (
                  <div className="feed-item" key={`${item.location}-${item.name}-${i}`}>
                    <div className="feed-item-name">{item.name}</div>
                    <div className="feed-item-meta">
                      <span className={item.type.includes('NEW') ? 'kind-new' : 'kind-back'}>
                        {item.type}
                      </span>
                      <span>{item.location} · {item.time}</span>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>

          {watchlist.length > 0 && (
            <section className="panel" aria-label="Watchlist">
              <div className="panel-head">
                <span>Watchlist</span>
                <span className="section-meta">{watchlist.length}</span>
              </div>
              <div className="feed-list">
                {watchlist.map((w) => (
                  <div className="feed-item" key={w.url}>
                    <a className="feed-item-name" href={w.url} target="_blank" rel="noreferrer">
                      {w.name}
                    </a>
                  </div>
                ))}
              </div>
            </section>
          )}
        </aside>
      </div>

      {showAlerts && <AlertsPanel onClose={() => setShowAlerts(false)} />}
    </div>
  );
}
