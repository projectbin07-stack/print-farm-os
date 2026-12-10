import { useCallback, useState } from 'react';
import { api } from '../api/client';
import type { FarmTask, Printer } from '../api/types';
import { bedState } from '../lib/status';
import { taskStore } from '../lib/useTasks';
import { Button } from './Button';
import { Icon } from './Icon';
import { Pill } from './Pill';
import { useToast } from './Toast';

type Target = Pick<Printer, 'id' | 'name'>;
type Reload = () => void | Promise<void>;

const BED_CLEAR_HELP =
  'No finished plate is recorded as waiting on this bed. A printer cannot sense its bed: this is what an operator confirmed.';

/**
 * Confirm that a printer's plate was removed (`clear: true`), or take that back. The matching
 * task leaves the To do list at once; a toast offers Undo. Resolves to whether it worked.
 */
export function useBedClear(): (printer: Target, clear: boolean, reload?: Reload) => Promise<boolean> {
  const toast = useToast();
  return useCallback(
    async function send(printer: Target, clear: boolean, reload?: Reload): Promise<boolean> {
      const taskId = `clear_plate:${printer.id}`;
      if (clear) taskStore.hide(taskId);
      try {
        await api.post<Printer>(`/printers/${printer.id}/bed-clear`, { clear });
      } catch (e) {
        if (clear) taskStore.reveal(taskId);
        toast.error(e);
        return false;
      }
      if (clear) taskStore.settle(taskId);
      else void taskStore.refresh();
      try {
        await reload?.();
      } catch {
        /* the live stream refreshes the printers as well */
      }
      if (clear) {
        toast.ok(`Plate cleared on ${printer.name}.`, {
          label: 'Undo',
          onClick: () => void send(printer, false, reload),
        });
      } else {
        toast.info(`${printer.name}: the plate is marked as still on the bed.`);
      }
      return true;
    },
    [toast],
  );
}

/** What "Plate cleared" does for a task: shared by the To do page and the dashboard panel. */
export function useClearPlate(reload?: Reload): (task: FarmTask) => void {
  const clear = useBedClear();
  return useCallback(
    (task: FarmTask) => {
      if (task.action?.type !== 'bed_clear') return;
      const id = task.action.printer_id;
      void clear({ id, name: task.printer ?? `printer ${id}` }, true, reload);
    },
    [clear, reload],
  );
}

/**
 * The bed of a printer that is not printing: "Plate on bed" with a button to confirm it was
 * removed, or a quiet "Bed clear". Renders nothing while a print runs or when the state is unknown.
 */
export function BedControl({
  printer,
  variant = 'card',
  onChanged,
}: {
  printer: Printer;
  variant?: 'card' | 'detail';
  onChanged?: Reload;
}) {
  const send = useBedClear();
  /** The value just sent, shown until the request and the reload after it are done. */
  const [pending, setPending] = useState<boolean | null>(null);
  const bed = bedState(pending == null ? printer : { ...printer, bed_clear: pending });
  if (bed === 'in_use' || bed === 'unknown') return null;

  async function set(clear: boolean) {
    setPending(clear);
    await send(printer, clear, onChanged);
    setPending(null);
  }

  if (variant === 'detail') {
    return bed === 'occupied' ? (
      <div className="bed-panel" data-state="occupied">
        <Pill tone="warn">Plate on bed</Pill>
        <span className="bed-panel-text">Confirm when the plate has been removed, so the next plate can go on.</span>
        <Button size="sm" variant="primary" onClick={() => set(true)} disabled={pending != null}>
          <Icon name="check" size={13} /> Plate cleared
        </Button>
      </div>
    ) : (
      <div className="bed-panel" data-state="clear">
        <span className="bed-ok" title={BED_CLEAR_HELP}>
          <Icon name="check" size={13} /> Bed clear
        </span>
        <span className="spacer" />
        <Button
          size="sm"
          variant="ghost"
          onClick={() => set(false)}
          disabled={pending != null}
          title="Use this if a plate is in fact still on the bed"
        >
          <Icon name="undo" size={13} /> Mark plate on bed
        </Button>
      </div>
    );
  }

  return bed === 'occupied' ? (
    <div className="bed-row">
      <Pill tone="warn">Plate on bed</Pill>
      <span className="spacer" />
      <Button size="sm" onClick={() => set(true)} disabled={pending != null} aria-label={`Plate cleared on ${printer.name}`}>
        <Icon name="check" size={12} /> Plate cleared
      </Button>
    </div>
  ) : (
    <div className="bed-row">
      <span className="bed-ok" title={BED_CLEAR_HELP}>
        <Icon name="check" size={12} /> Bed clear
      </span>
    </div>
  );
}
