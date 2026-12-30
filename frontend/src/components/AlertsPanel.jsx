import { useEffect, useState } from 'react';
import { X } from 'lucide-react';
import { fetchAlertsConfig, saveAlertsConfig } from '../api.js';

const KEY_STORAGE = 'hw_api_key';

export default function AlertsPanel({ onClose }) {
  const [cfg, setCfg] = useState({
    enabled: true,
    schedule_enabled: false,
    sleep_from: '23:00',
    sleep_to: '07:00',
  });
  const [apiKey, setApiKey] = useState(() => localStorage.getItem(KEY_STORAGE) || '');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState({ text: '', kind: '' });

  useEffect(() => {
    const ac = new AbortController();
    fetchAlertsConfig(ac.signal)
      .then((data) => setCfg((prev) => ({ ...prev, ...data })))
      .catch((err) => {
        if (err.name !== 'AbortError') setMsg({ text: err.message, kind: 'err' });
      })
      .finally(() => setLoading(false));
    return () => ac.abort();
  }, []);

  async function handleSave(e) {
    e.preventDefault();
    setSaving(true);
    setMsg({ text: '', kind: '' });
    try {
      const saved = await saveAlertsConfig(cfg, apiKey.trim());
      setCfg((prev) => ({ ...prev, ...saved }));
      if (apiKey.trim()) localStorage.setItem(KEY_STORAGE, apiKey.trim());
      else localStorage.removeItem(KEY_STORAGE);
      setMsg({ text: 'Saved', kind: 'ok' });
    } catch (err) {
      setMsg({ text: err.message, kind: 'err' });
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="backdrop" onClick={onClose}>
      <form className="modal" onSubmit={handleSave} onClick={(e) => e.stopPropagation()}>
        <div className="panel-head">
          <span className="panel-title">Alert settings</span>
          <button type="button" className="btn btn-ghost btn-sm" onClick={onClose} aria-label="Close">
            <X size={16} strokeWidth={1.5} />
          </button>
        </div>

        <div className="modal-body">
          {loading ? (
            <div className="panel-meta">Loading settings</div>
          ) : (
            <>
              <label className="toggle-row">
                <span>Alerts enabled</span>
                <input
                  type="checkbox"
                  checked={cfg.enabled}
                  onChange={(e) => setCfg({ ...cfg, enabled: e.target.checked })}
                />
              </label>

              <label className="toggle-row">
                <span>Quiet hours</span>
                <input
                  type="checkbox"
                  checked={cfg.schedule_enabled}
                  onChange={(e) => setCfg({ ...cfg, schedule_enabled: e.target.checked })}
                />
              </label>

              {cfg.schedule_enabled && (
                <div className="time-grid">
                  <div className="field">
                    <label htmlFor="sleep-from">Mute from</label>
                    <input
                      id="sleep-from"
                      type="time"
                      className="input"
                      value={cfg.sleep_from}
                      onChange={(e) => setCfg({ ...cfg, sleep_from: e.target.value })}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="sleep-to">Resume at</label>
                    <input
                      id="sleep-to"
                      type="time"
                      className="input"
                      value={cfg.sleep_to}
                      onChange={(e) => setCfg({ ...cfg, sleep_to: e.target.value })}
                    />
                  </div>
                </div>
              )}

              <div className="field">
                <label htmlFor="api-key">API key (only needed if the server sets API_KEY)</label>
                <input
                  id="api-key"
                  type="password"
                  className="input"
                  placeholder="Optional on localhost"
                  value={apiKey}
                  onChange={(e) => setApiKey(e.target.value)}
                />
              </div>
            </>
          )}
        </div>

        <div className="modal-foot">
          <span className={`save-msg ${msg.kind}`}>{msg.text}</span>
          <button type="submit" className="btn btn-primary" disabled={loading || saving}>
            {saving ? 'Saving' : 'Save changes'}
          </button>
        </div>
      </form>
    </div>
  );
}
