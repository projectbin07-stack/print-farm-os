import { describe, expect, it } from 'vitest';
import type { FilamentNeed } from '../api/types';
import { coverage, needFor, needLabel, needState } from './requirements';

function need(over: Partial<FilamentNeed> = {}): FilamentNeed {
  return {
    material: 'PLA',
    color_hex: '#161616',
    color_name: 'black',
    queued_g: 600,
    unreleased_g: 0,
    needed_g: 600,
    stock_g: 650,
    spools: 2,
    queue_shortfall_g: 0,
    shortfall_g: 0,
    earliest_due: null,
    jobs: [],
    orders: [],
    ...over,
  };
}

describe('needLabel', () => {
  it('names the colour, falls back to its code, and says when any colour will do', () => {
    expect(needLabel(need())).toBe('PLA black');
    expect(needLabel(need({ color_name: '' }))).toBe('PLA #161616');
    expect(needLabel(need({ color_hex: null, color_name: '' }))).toBe('PLA, any colour');
  });
});

describe('needState', () => {
  it('is covered when the stock holds everything accepted', () => {
    const s = needState(need());
    expect([s.tone, s.text]).toEqual(['ok', 'covered']);
    expect(s.detail).toBe('50 g left after everything accepted is printed.');
  });

  it('warns ahead when only the unreleased lines are not covered', () => {
    const s = needState(need({ unreleased_g: 200, needed_g: 800, shortfall_g: 150 }));
    expect([s.tone, s.text]).toEqual(['warn', '150 g short once released']);
  });

  it('is urgent when the queue itself is short, and says how much covers everything', () => {
    const s = needState(need({ queued_g: 1700, needed_g: 2900, stock_g: 1000, queue_shortfall_g: 700, shortfall_g: 1900 }));
    expect([s.tone, s.text]).toEqual(['bad', '700 g short']);
    expect(s.detail).toContain('1.90 kg');
  });
});

describe('coverage', () => {
  it('is the share of the need in stock, between 0 and 1', () => {
    expect(coverage(need({ needed_g: 800, stock_g: 200 }))).toBe(0.25);
    expect(coverage(need({ needed_g: 100, stock_g: 900 }))).toBe(1);
    expect(coverage(need({ needed_g: 0, stock_g: 0 }))).toBe(1);
    expect(coverage(need({ needed_g: 100, stock_g: 0 }))).toBe(0);
  });
});

describe('needFor', () => {
  const jobs = [
    { id: 1, name: 'bracket', order_reference: null, plates: 5, grams: 600 },
    { id: 2, name: 'Clip', order_reference: 'SO-1', plates: 2, grams: 100 },
  ];
  const orders = [{ id: 7, reference: 'SO-9', plates: 3, grams: 150 }];

  it('lists jobs with their order, then orders that are not released', () => {
    expect(needFor(need({ jobs }))).toBe('bracket, Clip (SO-1)');
    expect(needFor(need({ jobs: [], orders }))).toBe('SO-9, not released');
  });

  it('shortens a long list', () => {
    expect(needFor(need({ jobs, orders }))).toBe('bracket, Clip (SO-1) and 1 more');
  });
});
