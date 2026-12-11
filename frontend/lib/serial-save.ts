/**
 * Serialized, coalesced saves for an ordered list (Home's pin reorder).
 *
 * One save in flight at a time; while one runs, only the newest pending value
 * is kept and sent next. A failure rolls the shown value back to the last
 * value the server confirmed and drops anything queued behind it.
 */
export interface SerialSave<T> {
  /** Show `value` now and save it, after any save in flight. */
  push(value: T): void;
  /** True while a save is in flight or queued. */
  busy(): boolean;
  /** Replace the confirmed value (fresh server data); ignored while busy. */
  confirm(value: T): void;
}

export function createSerialSave<T>(options: {
  initial: T;
  save: (value: T) => Promise<void>;
  /** The value the UI should show. */
  onShow: (value: T) => void;
  onError: (error: unknown) => void;
}): SerialSave<T> {
  let confirmed = options.initial;
  let inFlight = false;
  let queued: { value: T } | null = null;

  async function run(value: T) {
    inFlight = true;
    try {
      await options.save(value);
      confirmed = value;
    } catch (error) {
      queued = null;
      options.onShow(confirmed);
      options.onError(error);
    } finally {
      inFlight = false;
    }
    if (queued) {
      const next = queued.value;
      queued = null;
      void run(next);
    }
  }

  return {
    push(value) {
      options.onShow(value);
      if (inFlight) queued = { value };
      else void run(value);
    },
    busy: () => inFlight || queued !== null,
    confirm(value) {
      if (!inFlight && !queued) confirmed = value;
    },
  };
}
