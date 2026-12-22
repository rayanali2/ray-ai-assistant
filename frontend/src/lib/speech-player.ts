/**
 * Plays speech that arrives in small pieces of raw sound.
 *
 * Each piece is scheduled to start exactly where the one before it ends, so there are
 * no gaps or clicks between them, and everything can be silenced at once.
 */

export interface PlayerEvents {
  /** The first piece of an answer has started. */
  onStart(): void;
  /** Everything has been played and no more is coming. */
  onDone(): void;
  /** The browser would not let any sound out. */
  onBlocked(): void;
}

export class SpeechPlayer {
  private context: AudioContext | null = null;
  private meter: AnalyserNode | null = null;
  private readonly sources = new Set<AudioBufferSourceNode>();
  private next = 0;
  private ending = false;

  constructor(
    private readonly events: PlayerEvents,
    private readonly create: () => AudioContext = () => new AudioContext(),
  ) {}

  /** What is playing, for measuring how loud it is. */
  get analyser(): AnalyserNode | null {
    return this.meter;
  }

  get busy(): boolean {
    return this.sources.size > 0;
  }

  /** Call from a tap or key press: browsers only allow sound that someone asked for. */
  unlock(): AudioContext {
    if (this.context === null) {
      this.context = this.create();
      this.meter = this.context.createAnalyser();
      this.meter.fftSize = 256;
      this.meter.connect(this.context.destination);
    }
    if (this.context.state === "suspended") void this.context.resume().catch(() => undefined);
    return this.context;
  }

  /** `pcm` is 16-bit mono. */
  play(pcm: Uint8Array, rate: number): void {
    const context = this.unlock();
    const samples = pcm.length >> 1;
    if (samples === 0) return;
    const view = new DataView(pcm.buffer, pcm.byteOffset, samples * 2);
    const buffer = context.createBuffer(1, samples, rate);
    const channel = buffer.getChannelData(0);
    for (let index = 0; index < samples; index += 1) {
      channel[index] = view.getInt16(index * 2, true) / 32768;
    }
    const source = context.createBufferSource();
    source.buffer = buffer;
    source.connect(this.meter as AnalyserNode);
    const starting = this.sources.size === 0;
    // A little ahead when starting, or after waiting for the next sentence.
    this.next = Math.max(this.next, context.currentTime + 0.03);
    source.start(this.next);
    this.next += buffer.duration;
    this.sources.add(source);
    this.ending = false;
    source.onended = () => {
      this.sources.delete(source);
      this.settle();
    };
    if (starting) {
      this.events.onStart();
      if (context.state === "suspended") {
        void context.resume().catch(() => undefined);
        setTimeout(() => {
          if (context.state !== "suspended" || !this.sources.has(source)) return;
          this.stop();
          this.events.onBlocked();
        }, 1000);
      }
    }
  }

  /** No more sound is coming for this answer. */
  finish(): void {
    this.ending = true;
    this.settle();
  }

  /** Silence, now. */
  stop(): void {
    for (const source of this.sources) {
      source.onended = null;
      source.stop();
      source.disconnect();
    }
    this.sources.clear();
    this.next = 0;
    this.ending = false;
  }

  close(): void {
    this.stop();
    void this.context?.close().catch(() => undefined);
    this.context = null;
    this.meter = null;
  }

  private settle(): void {
    if (!this.ending || this.sources.size > 0) return;
    this.ending = false;
    this.events.onDone();
  }
}
