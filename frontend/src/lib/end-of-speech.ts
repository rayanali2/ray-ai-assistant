/** Nothing said at all for this long means nobody is talking. */
const NOBODY_MS = 12000;
/** How far above the room's own noise a voice has to be. */
const ABOVE_ROOM = 0.07;
/** How fast the idea of the room's noise drifts back up, per second. */
const ROOM_DRIFT = 0.008;
/** The most one reading may count for, when the page is slowed down in the background. */
const MOST_PER_READING = 100;

/**
 * How long a silence has to last to mean "I have finished", given how long the person
 * had been talking. A quick question is over after a short pause. Someone thinking aloud
 * stops to think, so the longer they have talked, the longer Ray waits.
 */
export function pauseAllowed(talkedMs: number): number {
  if (talkedMs < 2500) return 1300;
  if (talkedMs < 6000) return 2800;
  return 5000;
}

/**
 * Decides when someone has stopped talking, so a spoken request needs one tap and not
 * two. The quietest level heard so far stands for the room, which is what lets the same
 * threshold work beside a fan and in silence.
 */
export class EndOfSpeech {
  private room = 1;
  private lastAt: number | null = null;
  private firstVoiceAt: number | null = null;
  private talked = 0;
  private quiet = 0;

  /** `begun` is for someone who is talking already, because they talked over Ray. */
  constructor(private begun = false) {}

  feed(level: number, now: number): "waiting" | "finished" | "nobody" {
    // Silence only counts while it is being listened to: a page that was not looking
    // for a few seconds has not heard that the person stopped.
    const passed = this.lastAt === null ? 0 : Math.min(now - this.lastAt, MOST_PER_READING);
    this.lastAt = now;
    if (this.begun) this.firstVoiceAt ??= now;
    this.room = Math.min(this.room + (ROOM_DRIFT * passed) / 1000, level);
    if (level > this.room + ABOVE_ROOM) {
      this.firstVoiceAt ??= now;
      this.talked = now - this.firstVoiceAt;
      this.quiet = 0;
      return "waiting";
    }
    this.quiet += passed;
    if (this.firstVoiceAt === null) return this.quiet > NOBODY_MS ? "nobody" : "waiting";
    return this.quiet > pauseAllowed(this.talked) ? "finished" : "waiting";
  }
}

/** Ray's own first words, which the microphone may still hear faintly. */
const SETTLE_MS = 500;
const ABOVE_ECHO = 0.14;
const MOST_ECHO = 0.25;
/** This much voice within the window is someone talking. */
const VOICE_MS = 240;
/**
 * Echo cancellation swallows most of a voice that talks over Ray: often only the start
 * of each phrase gets through. So the voice is added up over a while, gaps and all.
 */
const WINDOW_MS = 1200;
/** How long after a sound its recording is kept, in case it turns out to be a sentence. */
const KEEP_MS = 800;

/**
 * Notices the person talking while Ray is speaking. It asks for a louder and longer
 * sound than usual, so a cough, a key or what is left of Ray's own voice after echo
 * cancellation does not cut Ray off.
 */
export class TalkOver {
  private settled = 0;
  private lastAt = 0;
  private echo = 0;
  private loud: { at: number; ms: number }[] = [];
  private loudAt = -Infinity;

  /**
   * "maybe" means a voice may be starting: keep what is being recorded. `audible` is
   * whether Ray can be heard right now, which is the only time its echo can be learned.
   */
  feed(level: number, now: number, audible = true): "quiet" | "maybe" | "talking" {
    const passed = Math.min(now - this.lastAt, 60);
    this.lastAt = now;
    if (this.settled < SETTLE_MS) {
      if (audible) {
        this.settled += passed;
        this.echo = Math.min(Math.max(this.echo, level), MOST_ECHO);
      }
      return "quiet";
    }
    if (level > this.echo + ABOVE_ECHO) {
      this.loud.push({ at: now, ms: passed });
      this.loudAt = now;
    } else if (audible && level > this.echo) {
      // Ray got louder. Slowly, so that a person joining in is not taken for an echo.
      this.echo = Math.min(this.echo + ((level - this.echo) * passed) / 1000, MOST_ECHO);
    }
    this.loud = this.loud.filter((reading) => now - reading.at < WINDOW_MS);
    if (this.loud.reduce((total, reading) => total + reading.ms, 0) >= VOICE_MS) return "talking";
    return now - this.loudAt < KEEP_MS ? "maybe" : "quiet";
  }
}
