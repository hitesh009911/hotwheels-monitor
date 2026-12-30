import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AlertCircle,
  Bell,
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  Layers,
  MapPin,
  Plus,
  RefreshCw,
  Search,
  Store,
  Trash2,
} from 'lucide-react';
import {
  API_URL,
  deleteAddress,
  fetchStatus,
  parsePrice,
  resolveCarLink,
  scanCollectorStores,
  triggerScan,
} from './api.js';
import AddAddressForm from './components/AddAddressForm.jsx';
import AlertsPanel from './components/AlertsPanel.jsx';

const IDLE_REFRESH_MS = 15000;
const BUSY_REFRESH_MS = 3000;
const PAGE_SIZE = 20;

function formatPlatform(car) {
  if (car?.platform_name) return car.platform_name;
  const s = String(car?.platform || 'blinkit');
  return s.charAt(0).toUpperCase() + s.slice(1);
}

function stockTag(status) {
  if (status === 'IN STOCK') return { cls: 'tag-in', label: 'In stock' };
  if (status === 'OUT OF STOCK') return { cls: 'tag-out', label: 'Out of stock' };
  return { cls: 'tag-unknown', label: 'Unknown' };
}

function locDotClass(loc) {
  if (loc.scan_state === 'scanning' || loc.scan_state === 'queued') return 'scanning';
  if (loc.scan_state === 'error') return 'error';
  const s = String(loc.store_state || '').toUpperCase();
  if (s === 'OPEN') return 'ready';
  if (s === 'CLOSED') return 'scanning';
  return 'error';
}

function formatDropKind(kind) {
  const k = String(kind || '').toUpperCase();
  if (k.includes('NEW')) return { cls: 'feed-new', label: 'New arrival' };
  return { cls: 'feed-back', label: 'Back in stock' };
}

export default function App() {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [refreshing, setRefreshing] = useState(false);
  const [scanningStores, setScanningStores] = useState(false);
  const [showAlerts, setShowAlerts] = useState(false);
  const [showAddForm, setShowAddForm] = useState(false);

  const [query, setQuery] = useState('');
  const [locationFilter, setLocationFilter] = useState('all');
  const [platformFilter, setPlatformFilter] = useState('all');
  const [statusFilter, setStatusFilter] = useState('all');
  const [sortBy, setSortBy] = useState('status');
  const [page, setPage] = useState(1);

  const load = useCallback(async (signal) => {
    setRefreshing(true);
    try {
      const json = await fetchStatus(signal);
      setData(json);
      setError('');
    } catch (err) {
      if (err.name !== 'AbortError') {
        setError(`Could not reach local API (${API_URL}): ${err.message}`);
      }
    } finally {
      setRefreshing(false);
    }
  }, []);

  const addresses = data?.addresses || [];
  const isBusy = Boolean(
    data?.scanning_id || addresses.some((a) => a.scan_state === 'scanning' || a.scan_state === 'queued')
  );
  const actionsLocked = refreshing || isBusy || scanningStores;

  useEffect(() => {
    const ac = new AbortController();
    load(ac.signal);
    const id = setInterval(() => load(), isBusy ? BUSY_REFRESH_MS : IDLE_REFRESH_MS);
    return () => {
      ac.abort();
      clearInterval(id);
    };
  }, [load, isBusy]);

  const cars = data?.cars || [];
  const onlineStores = data?.stores || [];
  const links = data?.links || {};
  const recentlyAdded = data?.recently_added || [];
  const watchlist = data?.watchlist || [];

  const platformOptions = useMemo(() => {
    const items = [{ id: 'blinkit', name: 'Blinkit' }];
    for (const st of onlineStores) items.push({ id: st.id, name: st.name });
    return items;
  }, [onlineStores]);

  const scopedCars = useMemo(() => {
    return cars.filter((c) => {
      if (platformFilter !== 'all' && (c.platform || 'blinkit') !== platformFilter) return false;
      if (locationFilter !== 'all') {
        if ((c.platform || 'blinkit') !== 'blinkit') return false;
        if (c.location.toLowerCase() !== locationFilter.toLowerCase()) return false;
      }
      return true;
    });
  }, [cars, locationFilter, platformFilter]);

  const filteredCars = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = scopedCars.filter((c) => {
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
    const order = { 'IN STOCK': 0, 'OUT OF STOCK': 1, UNKNOWN: 2 };
    return [...list].sort((a, b) => (order[a.status] ?? 3) - (order[b.status] ?? 3));
  }, [scopedCars, query, statusFilter, sortBy]);

  useEffect(() => {
    setPage(1);
  }, [query, locationFilter, platformFilter, statusFilter, sortBy]);

  const totalPages = Math.max(1, Math.ceil(filteredCars.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages);
  const startIdx = (safePage - 1) * PAGE_SIZE;
  const pagedCars = filteredCars.slice(startIdx, startIdx + PAGE_SIZE);

  const summary = useMemo(() => {
    const inStock = scopedCars.filter((c) => c.status === 'IN STOCK');
    const priced = inStock
      .map((c) => ({ car: c, value: parsePrice(c.price) }))
      .filter((x) => Number.isFinite(x.value));
    priced.sort((a, b) => a.value - b.value);

    const mainline = priced.filter((x) => x.value <= 200).length;
    const mid = priced.filter((x) => x.value > 200 && x.value < 600).length;
    const premium = priced.filter((x) => x.value >= 600).length;
    const total = mainline + mid + premium;

    return {
      listed: scopedCars.length,
      inStock: inStock.length,
      outOfStock: scopedCars.filter((c) => c.status === 'OUT OF STOCK').length,
      lowest: priced[0] || null,
      mainline,
      mid,
      premium,
      total,
    };
  }, [scopedCars]);

  async function handleScan(addressId) {
    setNotice('');
    try {
      const res = await triggerScan(addressId);
      if (res.skipped_cooldown?.length && !res.queued?.length) {
        setNotice('Wait 30 seconds before scanning the same address again.');
      }
      await load();
    } catch (err) {
      setError(err.message);
    }
  }

  async function handleScanStores() {
    setNotice('');
    setScanningStores(true);
    try {
      const res = await scanCollectorStores();
      setNotice(`Scanned ${res.stores.length} collector stores: ${res.total_in_stock} in stock of ${res.total_cars} found.`);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setScanningStores(false);
    }
  }

  async function handleDelete(loc) {
    if (!window.confirm(`Remove saved address "${loc.name}"?`)) return;
    try {
      await deleteAddress(loc.id);
      if (locationFilter.toLowerCase() === loc.name.toLowerCase()) setLocationFilter('all');
      await load();
    } catch (err) {
      setError(err.message);
    }
  }

  const activeStore = platformFilter === 'all'
    ? null
    : platformOptions.find((p) => p.id === platformFilter) || null;
  const activeTitle = locationFilter !== 'all'
    ? locationFilter
    : activeStore
      ? activeStore.name
      : 'All saved sources';
  const activeLoc = locationFilter === 'all'
    ? null
    : addresses.find((a) => a.name.toLowerCase() === locationFilter.toLowerCase()) || null;
  const lowestLink = summary.lowest ? resolveCarLink(summary.lowest.car, links) : null;

  return (
    <div className="shell">
      <aside className="sidebar" aria-label="Locations and actions">
        <div className="brand">
          <img className="brand-mark" src="/banner.jpg" alt="" />
          <div className="brand-copy">
            <div className="brand-name">Hot Wheels</div>
            <div className="brand-meta">
              <span className={`live-dot ${error ? 'error' : isBusy ? 'scanning' : data ? 'ready' : ''}`} />
              <span>{error ? 'API offline' : isBusy ? 'Scanning Blinkit' : 'Local tracker'}</span>
            </div>
          </div>
        </div>

        <button className="btn btn-primary" onClick={() => setShowAddForm(true)}>
          <Plus size={16} strokeWidth={1.5} />
          Add address
        </button>

        <nav className="nav-section" aria-label="Views">
          <div className="nav-label">Overview</div>
          <button
            type="button"
            className={`nav-row ${locationFilter === 'all' && platformFilter === 'all' ? 'active' : ''}`}
            onClick={() => {
              setLocationFilter('all');
              setPlatformFilter('all');
            }}
          >
            <Layers className="nav-row-icon" size={16} strokeWidth={1.5} />
            <span className="nav-row-text">All sources</span>
            <span className="nav-count">{cars.length}</span>
          </button>
        </nav>

        <div className="nav-section">
          <div className="nav-label">Blinkit locations</div>
          {addresses.length === 0 ? (
            <div className="field-hint" style={{ padding: '4px 8px' }}>
              No addresses saved yet
            </div>
          ) : (
            <div className="loc-group">
              {addresses.map((loc) => {
                const active = locationFilter.toLowerCase() === loc.name.toLowerCase();
                const busy = loc.scan_state === 'scanning' || loc.scan_state === 'queued';
                return (
                  <div
                    key={loc.id || loc.name}
                    className={`loc-item ${active ? 'active' : ''}`}
                    onClick={() => {
                      setLocationFilter(loc.name);
                      setPlatformFilter('blinkit');
                    }}
                    role="button"
                    tabIndex={0}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        setLocationFilter(loc.name);
                        setPlatformFilter('blinkit');
                      }
                    }}
                  >
                    <div className="loc-item-head">
                      <MapPin className="nav-row-icon" size={16} strokeWidth={1.5} />
                      <span className="loc-item-name">{loc.name}</span>
                      <span className={`live-dot ${locDotClass(loc)}`} />
                    </div>
                    <div className="loc-item-meta">
                      <span>{loc.in_stock ?? '—'} / {loc.listed ?? '—'} in stock</span>
                      <span>{loc.last_seen || '—'}</span>
                    </div>
                    {loc.last_error && <div className="loc-item-error">{loc.last_error}</div>}
                    <div className="loc-item-actions" onClick={(e) => e.stopPropagation()}>
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={actionsLocked}
                        onClick={() => handleScan(loc.id)}
                      >
                        {loc.scan_state === 'scanning'
                          ? 'Scanning'
                          : loc.scan_state === 'queued'
                            ? 'Queued'
                            : 'Scan now'}
                      </button>
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm btn-danger"
                        disabled={busy}
                        onClick={() => handleDelete(loc)}
                        aria-label={`Delete ${loc.name}`}
                      >
                        <Trash2 size={14} strokeWidth={1.5} />
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        <div className="nav-section">
          <div className="nav-label">Online stores (India)</div>
          <div className="loc-group">
            {onlineStores.map((st) => {
              const active = platformFilter === st.id;
              const dot = st.ok === false ? 'error' : st.in_stock > 0 ? 'ready' : st.listed === null ? '' : 'scanning';
              return (
                <button
                  key={st.id}
                  type="button"
                  className={`nav-row ${active ? 'active' : ''}`}
                  onClick={() => {
                    setLocationFilter('all');
                    setPlatformFilter(active ? 'all' : st.id);
                  }}
                >
                  <Store className="nav-row-icon" size={16} strokeWidth={1.5} />
                  <span className="nav-row-text">{st.name}</span>
                  <span className={`live-dot ${dot}`} />
                  <span className="nav-count">{st.in_stock ?? '—'}</span>
                </button>
              );
            })}
          </div>
        </div>

        <div className="sidebar-foot">
          <button
            className="btn"
            onClick={handleScanStores}
            disabled={actionsLocked}
          >
            <Store size={16} strokeWidth={1.5} />
            {scanningStores ? 'Scanning stores' : 'Scan online stores'}
          </button>
          <button
            className="btn"
            onClick={() => handleScan()}
            disabled={addresses.length === 0 || actionsLocked}
          >
            <RefreshCw size={16} strokeWidth={1.5} />
            Scan Blinkit locations
          </button>
          <button className="btn btn-ghost" onClick={() => setShowAlerts(true)}>
            <Bell size={16} strokeWidth={1.5} />
            Alert settings
          </button>
        </div>
      </aside>

      <main className="stage stage-enter">
        <header className="stage-head">
          <div>
            <h1 className="stage-title">{activeTitle}</h1>
            <p className="stage-sub">
              {activeLoc
                ? `${Number(activeLoc.lat).toFixed(5)}, ${Number(activeLoc.lon).toFixed(5)} · Last scan ${activeLoc.last_scanned_at || 'pending'}`
                : data?.snapshot_updated
                  ? `${addresses.length} saved · Last scan ${data.snapshot_updated}`
                  : 'Add an address to scan Blinkit stock'}
            </p>
          </div>
          <div className="stage-actions">
            <button className="btn" onClick={() => load()} disabled={actionsLocked}>
              <RefreshCw size={16} strokeWidth={1.5} />
              {refreshing ? 'Refreshing' : 'Refresh'}
            </button>
          </div>
        </header>

        {error && (
          <div className="notice error">
            <AlertCircle size={16} strokeWidth={1.5} />
            <span>{error}</span>
          </div>
        )}
        {notice && <div className="notice">{notice}</div>}

        {(showAddForm || (data && addresses.length === 0)) && (
          <AddAddressForm
            showCancel={addresses.length > 0}
            disabled={actionsLocked}
            onCancel={() => setShowAddForm(false)}
            onSaved={async (res) => {
              setShowAddForm(Boolean(res.warning));
              if (res.address?.name) setLocationFilter(res.address.name);
              await load();
            }}
          />
        )}

        <section className="summary-grid" aria-label="Inventory summary">
          <div className="stat-card">
            <span className="stat-label">In stock</span>
            <span className="stat-value">{summary.inStock}</span>
            <span className="stat-foot">of {summary.listed} listed across view</span>
          </div>

          <div className="stat-card">
            <span className="stat-label">Mainlines (≤ ₹200)</span>
            <span className="stat-value accent">{summary.mainline}</span>
            <span className="stat-foot">
              {summary.total > 0 ? `${Math.round((summary.mainline / summary.total) * 100)}% of priced stock` : 'No priced items'}
            </span>
          </div>

          <div className="stat-card">
            <span className="stat-label">Lowest price</span>
            <span className="stat-value">{summary.lowest ? summary.lowest.car.price : '—'}</span>
            {summary.lowest && lowestLink ? (
              <a
                className="stat-foot stat-link"
                href={lowestLink.url}
                target="_blank"
                rel="noreferrer"
              >
                {summary.lowest.car.name}
              </a>
            ) : (
              <span className="stat-foot">Waiting for scan</span>
            )}
          </div>

          <div className="stat-card">
            <span className="stat-label">Price spread</span>
            <div className="tier-bar" aria-label="Price distribution">
              {summary.total > 0 && (
                <>
                  {summary.mainline > 0 && (
                    <div className="tier-seg mainline" style={{ flex: summary.mainline }} />
                  )}
                  {summary.mid > 0 && (
                    <div className="tier-seg mid" style={{ flex: summary.mid }} />
                  )}
                  {summary.premium > 0 && (
                    <div className="tier-seg premium" style={{ flex: summary.premium }} />
                  )}
                </>
              )}
            </div>
            <div className="tier-legend">
              <span className="tier-item">
                <span className="tier-dot mainline" />
                ≤200: {summary.mainline}
              </span>
              <span className="tier-item">
                <span className="tier-dot mid" />
                201–599: {summary.mid}
              </span>
              <span className="tier-item">
                <span className="tier-dot premium" />
                600+: {summary.premium}
              </span>
            </div>
          </div>
        </section>

        <div className="content-grid">
          <section className="panel" aria-label="Available cars">
            <div className="toolbar">
              <div className="search-wrap">
                <Search className="search-icon" size={16} strokeWidth={1.5} />
                <input
                  type="search"
                  className="input"
                  placeholder="Search"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                />
              </div>
              <select
                className="select"
                value={platformFilter}
                onChange={(e) => {
                  setPlatformFilter(e.target.value);
                  if (e.target.value !== 'blinkit') setLocationFilter('all');
                }}
                aria-label="Filter by platform"
              >
                <option value="all">All platforms</option>
                {platformOptions.map((p) => (
                  <option key={p.id} value={p.id}>{p.name}</option>
                ))}
              </select>
              <select
                className="select"
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                aria-label="Filter by availability"
              >
                <option value="all">All ({scopedCars.length})</option>
                <option value="in">In stock ({summary.inStock})</option>
                <option value="out">Out of stock ({summary.outOfStock})</option>
              </select>
              <select
                className="select"
                value={sortBy}
                onChange={(e) => setSortBy(e.target.value)}
                aria-label="Sort cars"
              >
                <option value="status">Sort by status</option>
                <option value="price-asc">Price low to high</option>
                <option value="price-desc">Price high to low</option>
                <option value="name">Name A to Z</option>
              </select>
            </div>

            <div className="table-wrap">
              {filteredCars.length === 0 ? (
                <div className="empty-state">
                  <div className="empty-title">
                    {cars.length === 0 ? 'No cars scanned yet' : 'No matching cars'}
                  </div>
                  <div className="empty-desc">
                    {cars.length === 0
                      ? 'Add an address with Google Maps coordinates or run Scan now from the sidebar.'
                      : 'Clear your search text or change the availability filter.'}
                  </div>
                </div>
              ) : (
                <table>
                  <thead>
                    <tr>
                      <th>Car</th>
                      <th>Platform</th>
                      <th>Location</th>
                      <th className="cell-num">Price</th>
                      <th>Status</th>
                      <th></th>
                    </tr>
                  </thead>
                  <tbody>
                    {pagedCars.map((car) => {
                      const { url, isDirect } = resolveCarLink(car, links);
                      const st = stockTag(car.status);
                      return (
                        <tr key={`${car.location}-${car.platform || 'blinkit'}-${url}`}>
                          <td>
                            <div className="car-cell">
                              {car.image ? (
                                <img
                                  className="car-thumb"
                                  src={car.image}
                                  alt=""
                                  loading="lazy"
                                  onError={(e) => { e.currentTarget.style.display = 'none'; }}
                                />
                              ) : (
                                <span className="car-thumb car-thumb-empty" aria-hidden="true" />
                              )}
                              <a className="car-link" href={url} target="_blank" rel="noreferrer">
                                {car.name}
                              </a>
                            </div>
                          </td>
                          <td>
                            <span className="tag tag-platform">{formatPlatform(car)}</span>
                          </td>
                          <td className="cell-muted">{car.location}</td>
                          <td className="cell-num">{car.price}</td>
                          <td>
                            <span className={`tag ${st.cls}`}>
                              <span className="tag-dot" />
                              {st.label}
                            </span>
                          </td>
                          <td>
                            <a
                              className="action-link"
                              href={url}
                              target="_blank"
                              rel="noreferrer"
                              title={isDirect ? 'Open product page' : 'Search on Blinkit'}
                            >
                              {isDirect ? 'Open' : 'Search'}
                              <ExternalLink size={13} strokeWidth={1.5} />
                            </a>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
            </div>

            {filteredCars.length > PAGE_SIZE && (
              <div className="pagination">
                <span className="panel-meta">
                  Showing {startIdx + 1}–{Math.min(startIdx + PAGE_SIZE, filteredCars.length)} of {filteredCars.length}
                </span>
                <div className="pagination-actions">
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={safePage <= 1}
                    onClick={() => setPage((p) => Math.max(1, p - 1))}
                  >
                    <ChevronLeft size={14} strokeWidth={1.5} />
                    Prev
                  </button>
                  <span className="panel-meta">
                    Page {safePage} of {totalPages}
                  </span>
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={safePage >= totalPages}
                    onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                  >
                    Next
                    <ChevronRight size={14} strokeWidth={1.5} />
                  </button>
                </div>
              </div>
            )}
          </section>

          <aside className="rail">
            <section className="panel" aria-label="Recent drops">
              <div className="panel-head">
                <span className="panel-title">Recent drops</span>
                <span className="panel-meta">{recentlyAdded.length}</span>
              </div>
              {recentlyAdded.length === 0 ? (
                <div className="empty-state">
                  <div className="empty-desc">New arrivals and restocks appear here after scanning.</div>
                </div>
              ) : (
                <div className="feed-list">
                  {recentlyAdded.map((item, i) => {
                    const d = formatDropKind(item.type);
                    return (
                      <div className="feed-row" key={`${item.location}-${item.name}-${i}`}>
                        <div className="feed-name">{item.name}</div>
                        <div className="feed-meta">
                          <span className={d.cls}>{d.label}</span>
                          <span>{item.location} · {item.time}</span>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </section>

            {watchlist.length > 0 && (
              <section className="panel" aria-label="Watchlist">
                <div className="panel-head">
                  <span className="panel-title">Watchlist</span>
                  <span className="panel-meta">{watchlist.length}</span>
                </div>
                <div className="feed-list">
                  {watchlist.map((w) => (
                    <div className="feed-row" key={w.url}>
                      <a className="feed-name stat-link" href={w.url} target="_blank" rel="noreferrer">
                        {w.name}
                      </a>
                    </div>
                  ))}
                </div>
              </section>
            )}
          </aside>
        </div>
      </main>

      {showAlerts && <AlertsPanel onClose={() => setShowAlerts(false)} />}
    </div>
  );
}
