export class Playback {
  constructor(context, firstAudio, idle) {
    this.context = context;
    this.firstAudio = firstAudio;
    this.idle = idle;
    this.sources = new Set();
    this.reset();
  }

  reset() {
    if (this.utterance) {
      this.utterance = null;
      globalThis.speechSynthesis.cancel();
    }
    for (const source of this.sources) {
      source.onended = null;
      source.stop();
      source.disconnect();
    }
    this.sources.clear();
    this.queue = [];
    this.next = 0;
    this.started = false;
  }

  append(pcm) {
    this.queue.push(pcm);
    this.drain();
  }

  get playing() {
    return Boolean(this.utterance) || this.sources.size > 0;
  }

  speak(text, unavailable) {
    if (!globalThis.speechSynthesis || !globalThis.SpeechSynthesisUtterance) {
      unavailable();
      return;
    }
    const utterance = new SpeechSynthesisUtterance(text);
    this.utterance = utterance;
    utterance.lang = "en";
    utterance.onstart = () => {
      if (this.utterance === utterance) this.firstAudio(performance.now());
    };
    const finish = (callback) => {
      if (this.utterance !== utterance) return;
      this.utterance = null;
      callback();
    };
    utterance.onend = () => finish(this.idle);
    utterance.onerror = () => finish(unavailable);
    globalThis.speechSynthesis.speak(utterance);
  }

  drain() {
    while (this.queue.length && this.sources.size < 2) {
      const samples = this.queue.shift();
      const buffer = this.context.createBuffer(1, samples.length, 24000);
      const floats = buffer.getChannelData(0);
      for (let i = 0; i < floats.length; i += 1) floats[i] = samples[i] / 32768;
      const source = this.context.createBufferSource();
      source.buffer = buffer;
      source.connect(this.context.destination);
      const at = Math.max(this.context.currentTime + 0.015, this.next);
      source.onended = () => {
        this.sources.delete(source);
        source.disconnect();
        this.drain();
        if (!this.playing) this.idle();
      };
      source.start(at);
      this.sources.add(source);
      this.next = at + buffer.duration;
      if (!this.started) {
        this.started = true;
        const stamp = this.context.getOutputTimestamp?.();
        const audibleAt = stamp?.performanceTime
          ? stamp.performanceTime + 1000 * (at - stamp.contextTime)
          : performance.now() + 1000 * (at - this.context.currentTime + (this.context.outputLatency || 0));
        this.firstAudio(audibleAt);
      }
    }
  }
}
