import { useState } from 'react';
import { MapPin, X } from 'lucide-react';
import { addAddress } from '../api.js';

export default function AddAddressForm({ onSaved, onCancel, showCancel = true, disabled = false }) {
  const [name, setName] = useState('');
  const [coords, setCoords] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [warning, setWarning] = useState('');

  async function handleSubmit(e) {
    e.preventDefault();
    setError('');
    setWarning('');
    setSaving(true);
    try {
      const res = await addAddress({ name, coords, scanNow: true });
      if (res.warning) setWarning(res.warning);
      setName('');
      setCoords('');
      onSaved?.(res);
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <form className="panel" onSubmit={handleSubmit}>
      <div className="panel-head">
        <span className="panel-title">Save an address</span>
        {showCancel && (
          <button type="button" className="btn btn-ghost btn-sm" onClick={onCancel} aria-label="Close">
            <X size={16} strokeWidth={1.5} />
          </button>
        )}
      </div>

      <div className="add-panel-body">
        <div className="add-grid">
          <div className="field">
            <label htmlFor="addr-name">Label</label>
            <input
              id="addr-name"
              type="text"
              className="input"
              placeholder="Home"
              value={name}
              onChange={(e) => setName(e.target.value)}
              required
            />
          </div>
          <div className="field">
            <label htmlFor="addr-coords">Latitude, longitude or Google Maps URL</label>
            <input
              id="addr-coords"
              type="text"
              className="input"
              placeholder="12.28858, 76.64815"
              value={coords}
              onChange={(e) => setCoords(e.target.value)}
              required
            />
          </div>
          <button type="submit" className="btn btn-primary" disabled={saving || disabled}>
            <MapPin size={16} strokeWidth={1.5} />
            {saving ? 'Saving' : 'Save and scan'}
          </button>
        </div>

        <p className="field-hint">
          In Google Maps, right-click your building (or press and hold on mobile) and copy the first line <code>lat, lon</code>.
        </p>

        {error && <div className="notice error">{error}</div>}
        {warning && <div className="notice warn">{warning}</div>}
      </div>
    </form>
  );
}
