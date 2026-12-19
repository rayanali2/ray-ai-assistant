/** Nothing said for this long after speaking means the request is finished. */
const PAUSE_MS = 1300;
/** Nothing said at all for this long means nobody is talking. */
const NOBODY_MS = 8000;
/** How far above the room's own noise a voice has to be. */
const ABOVE_ROOM = 0.07;

/**
 * Decides when someone has stopped talking, so a spoken request needs one tap and not
 * two. The quietest level heard so far stands for the room, which is what lets the same
 * threshold work beside a fan and in silence.
 */
export class EndOfSpeech {
  private room = 1;
  private startedAt: number | null = null;
  private lastVoiceAt: number | null = null;

  feed(level: number, now: number): "waiting" | "finished" | "nobody" {
    this.startedAt ??= now;
    this.room = Math.min(this.room + 0.0004, level);
    if (level > this.room + ABOVE_ROOM) this.lastVoiceAt = now;
    if (this.lastVoiceAt === null) return now - this.startedAt > NOBODY_MS ? "nobody" : "waiting";
    return now - this.lastVoiceAt > PAUSE_MS ? "finished" : "waiting";
  }
}
