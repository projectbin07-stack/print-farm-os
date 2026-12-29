import { useState } from 'react';
import { api, errorMessage } from '../api/client';
import type { OrderForecast as Forecast } from '../api/types';
import { deliveryVerdict, forecastFilament, forecastWork } from '../lib/deliveries';
import { formatDateTime } from '../lib/format';
import { Button } from './Button';
import { Icon } from './Icon';
import { Tag } from './Pill';

/**
 * "When would this be ready?" for one order: asks the server to plan the queue as it is now
 * with this order's unreleased plates added. Computed on demand, because it plans the queue.
 */
export function OrderForecast({ orderId, isQuote, dirty }: { orderId: number; isQuote: boolean; dirty: boolean }) {
  const [forecast, setForecast] = useState<Forecast | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run() {
    setBusy(true);
    setError(null);
    try {
      setForecast(await api.get<Forecast>(`/orders/${orderId}/forecast`));
    } catch (e) {
      setForecast(null);
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  const verdict = forecast ? deliveryVerdict(forecast) : null;
  const reasons = forecast ? Object.entries(forecast.reasons) : [];
  return (
    <section className="card" aria-label="Delivery forecast">
      <div className="card-head">
        <h3>Delivery forecast</h3>
        {forecast && <span className="small faint">as of {formatDateTime(forecast.generated_at)}</span>}
      </div>
      <div className="card-body stack">
        <div className="row" style={{ flexWrap: 'wrap' }}>
          <Button onClick={run} busy={busy} disabled={dirty}>
            <Icon name="plan" size={14} /> {forecast ? 'Forecast again' : isQuote ? 'When could this be ready?' : 'When will this be ready?'}
          </Button>
          <span className="small muted">
            {dirty
              ? 'Save your changes first: the forecast is made from the saved order.'
              : isQuote
                ? 'Plans the queue as it is now with this quote’s plates added, as if it were accepted and released today.'
                : 'Plans the queue as it is now, with any plates of this order that are not released yet.'}
          </span>
        </div>
        {error && (
          <div className="notice" data-tone="bad">
            Could not make the forecast: {error}
          </div>
        )}
        {forecast && verdict && (
          <>
            <div className="row" style={{ flexWrap: 'wrap', alignItems: 'baseline' }}>
              <span className="cell-title">{forecast.finish ? `Last plate ends ${formatDateTime(forecast.finish)}` : 'No date can be given'}</span>
              <Tag tone={verdict.tone}>{verdict.text}</Tag>
              {forecast.due_at && <span className="small muted">due {formatDateTime(forecast.due_at)}</span>}
            </div>
            {forecastWork(forecast) && <div className="small muted">{forecastWork(forecast)}</div>}
            {forecast.problems.length > 0 && (
              <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>
                {forecast.problems.map((p) => (
                  <li key={p}>{p}</li>
                ))}
              </ul>
            )}
            {reasons.map(([product, printers]) => (
              <div key={product} className="small muted">
                <strong>{product}</strong>
                <ul style={{ margin: '4px 0 0', paddingLeft: 18 }}>
                  {Object.entries(printers).map(([printer, why]) => (
                    <li key={printer}>
                      {printer}: {why.join('; ')}
                    </li>
                  ))}
                </ul>
              </div>
            ))}
            {(forecast.filament ?? []).map((f) => {
              const line = forecastFilament(f);
              return (
                <div key={`${f.material}-${f.color_hex}`} className="row tight" style={{ alignItems: 'baseline' }}>
                  <Tag tone={line.tone}>{line.tone === 'ok' ? 'filament in stock' : 'filament short'}</Tag>
                  <span className="small">{line.text}</span>
                </div>
              );
            })}
            {(forecast.filament_unknown ?? []).length > 0 && (
              <div className="small muted">Filament use is not known for: {(forecast.filament_unknown ?? []).join(', ')}. Set it on the product to have it checked against the stock.</div>
            )}
            {forecast.notes.map((n) => (
              <div key={n} className="small muted">
                {n}
              </div>
            ))}
            <div className="xs faint">
              The end of printing, not of packing or shipping. Other quotes and orders that are not released are not in this plan, so accepting them can move the date. Nothing was added to the queue.
            </div>
          </>
        )}
      </div>
    </section>
  );
}
