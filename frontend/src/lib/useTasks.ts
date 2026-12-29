import { useSyncExternalStore } from 'react';
import { api, errorMessage } from '../api/client';
import type { TaskBoard } from '../api/types';
import { liveStore } from '../live/store';
import { TaskStore, type TasksState } from './taskStore';

/**
 * The app's one task list. It refetches (debounced) when the live stream delivers an event,
 * a printer's activity or link changes, or a printer row changes, and every 30 s regardless,
 * so it stays right when the stream is down.
 */
export const taskStore = new TaskStore({
  fetchBoard: () => api.get<TaskBoard>('/tasks'),
  describeError: errorMessage,
});

taskStore.attach({
  subscribe: (onChange) => liveStore.subscribe(onChange),
  read: () => {
    const s = liveStore.getState();
    return [s.eventSeq, s.activitySeq, s.printersSeq];
  },
});

export function useTasks(): TasksState {
  return useSyncExternalStore(taskStore.subscribe, taskStore.getState, taskStore.getState);
}
