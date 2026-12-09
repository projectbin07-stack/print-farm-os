import { useEffect, useMemo } from 'react';
import type { Printer, RegistryMaterial, RegistryPrinter } from '../api/types';
import { useLive } from '../live/store';
import { useApi, useStatic } from './useApi';

/** Printers from REST with each status replaced by the live stream's newest one. */
export function usePrinters() {
  const live = useLive();
  const q = useApi<Printer[]>('/printers');
  const { reload } = q;
  useEffect(() => {
    if (live.printersSeq > 0) void reload();
  }, [live.printersSeq, reload]);
  const printers = useMemo(
    () =>
      q.data?.map((p) => ({ ...p, status: live.statuses[p.id] ?? p.status })) as Printer[] | undefined,
    [q.data, live.statuses],
  );
  return { ...q, printers };
}

export function useRegistryPrinters() {
  return useStatic<RegistryPrinter[]>('/registry/printers');
}

export function useRegistryMaterials() {
  return useStatic<RegistryMaterial[]>('/registry/materials');
}

export function printerNameMap(printers: Printer[] | undefined): Map<number, string> {
  return new Map((printers ?? []).map((p) => [p.id, p.name]));
}
