import { describe, expect, it } from 'vitest';
import { deliverySummary, deliveryVerdict, deliveryWork, forecastFilament, forecastWork } from './deliveries';

describe('deliveryVerdict', () => {
  it('says how late or how much time is to spare', () => {
    expect(deliveryVerdict({ state: 'late', late_min: 300 })).toEqual({ tone: 'bad', text: 'late by 5 h 00 min' });
    expect(deliveryVerdict({ state: 'on_time', late_min: -1500 })).toEqual({ tone: 'ok', text: '1 d 1 h to spare' });
    expect(deliveryVerdict({ state: 'on_time', late_min: 0 })).toEqual({ tone: 'ok', text: 'just in time' });
  });

  it('never calls an incomplete forecast on time', () => {
    expect(deliveryVerdict({ state: 'unknown', late_min: null })).toEqual({ tone: 'warn', text: 'not fully planned' });
    expect(deliveryVerdict({ state: 'no_due_date', late_min: null })).toEqual({ tone: 'neutral', text: 'no due date' });
    // A state a newer server adds is shown as not known, not as fine.
    expect(deliveryVerdict({ state: 'something_new' as never, late_min: null }).tone).toBe('warn');
  });
});

describe('deliverySummary', () => {
  it('counts what matters, worst first', () => {
    const states = ['late', 'on_time', 'unknown', 'late', 'no_due_date', 'on_time', 'on_time'] as const;
    expect(deliverySummary(states.map((state) => ({ state })))).toBe('2 late, 1 not fully planned, 3 on time');
    expect(deliverySummary([{ state: 'on_time' }])).toBe('1 on time');
    expect(deliverySummary([{ state: 'no_due_date' }])).toBe('');
    expect(deliverySummary([])).toBe('');
  });
});

describe('deliveryWork', () => {
  it('lists planned and running plates', () => {
    expect(deliveryWork({ plates_planned: 3, plates_printing: 1 })).toBe('3 plates planned, 1 printing now');
    expect(deliveryWork({ plates_planned: 1, plates_printing: 0 })).toBe('1 plate planned');
    expect(deliveryWork({ plates_planned: 0, plates_printing: 2 })).toBe('2 printing now');
    expect(deliveryWork({ plates_planned: 0, plates_printing: 0 })).toBe('');
  });
});

describe('forecastWork', () => {
  it('says what the forecast is made from', () => {
    expect(forecastWork({ plates_to_release: 4, plates_queued: 2, plates_printing: 1 })).toBe('4 plates not released yet, 2 in the queue, 1 printing now');
    expect(forecastWork({ plates_to_release: 1, plates_queued: 0, plates_printing: 0 })).toBe('1 plate not released yet');
    expect(forecastWork({ plates_to_release: 0, plates_queued: 1, plates_printing: 0 })).toBe('1 plate in the queue');
    expect(forecastWork({ plates_to_release: 0, plates_queued: 0, plates_printing: 0 })).toBe('');
  });
});

describe('forecastFilament', () => {
  const black = { material: 'PLA', color_hex: '#161616', color_name: 'black', order_g: 300, needed_g: 600, stock_g: 500, shortfall_g: 100 };

  it('warns when the stock does not cover the queue, the accepted orders and this order', () => {
    const line = forecastFilament(black);
    expect(line.tone).toBe('warn');
    expect(line.text).toBe('PLA black: this order needs 300 g. With the queue and the accepted orders that is 600 g against 500 g in stock: 100 g short.');
  });

  it('says so when the stock covers it', () => {
    const line = forecastFilament({ ...black, needed_g: 400, shortfall_g: 0, color_hex: null, color_name: '' });
    expect(line.tone).toBe('ok');
    expect(line.text).toBe('PLA, any colour: this order needs 300 g; 500 g in stock covers everything queued and accepted with it.');
  });
});
