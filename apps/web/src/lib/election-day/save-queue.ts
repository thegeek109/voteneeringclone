/**
 * One save at a time for the confirm screen's draft.
 *
 * Typing schedules a save a short pause after the last key. Send must not
 * race that save (tapping Send straight after typing once made two drafts,
 * and the as-typed save's errors are never shown). ``now`` cancels any save
 * still waiting, waits for one already running, then runs its own task and
 * reports its outcome; from then on scheduled saves are ignored until
 * ``reopen`` (Send failed, so typing carries on).
 *
 * No imports: this module also runs under Node's test runner.
 */
export class SaveQueue {
  private chain: Promise<void> = Promise.resolve();
  private timer: ReturnType<typeof setTimeout> | null = null;
  private closed = false;

  /** A quiet save after a pause. Its errors are swallowed: Send saves again. */
  schedule(task: () => Promise<void>, delayMs: number): void {
    this.cancel();
    if (this.closed) return;
    this.timer = setTimeout(() => {
      this.timer = null;
      if (this.closed) return;
      this.chain = this.chain.then(task).catch(() => undefined);
    }, delayMs);
  }

  /** Drop a save that has not started yet. */
  cancel(): void {
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
  }

  /** Send: no more quiet saves, wait for any running one, then run ``task``. Its errors are thrown. */
  now<T>(task: () => Promise<T>): Promise<T> {
    this.cancel();
    this.closed = true;
    const run = this.chain.then(task);
    this.chain = run.then(() => undefined, () => undefined);
    return run;
  }

  /** Send failed: typing may schedule saves again. */
  reopen(): void {
    this.closed = false;
  }

  get busy(): boolean {
    return this.timer !== null;
  }
}
