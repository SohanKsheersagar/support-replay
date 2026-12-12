class PcmCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.phase = 0;
    this.total = 0;
    this.samples = 0;
    this.frame = new Int16Array(480);
    this.index = 0;
    this.energy = 0;
  }

  process(inputs) {
    const channel = inputs[0]?.[0];
    if (!channel) return true;
    for (const sample of channel) {
      this.total += sample;
      this.samples += 1;
      this.phase += 24000;
      if (this.phase < sampleRate) continue;
      this.phase -= sampleRate;
      const amplitude = Math.max(-1, Math.min(1, this.total / this.samples));
      this.total = this.samples = 0;
      this.energy += amplitude * amplitude;
      this.frame[this.index++] = amplitude * 32767;
      if (this.index === this.frame.length) {
        this.port.postMessage({pcm: this.frame.buffer, rms: Math.sqrt(this.energy / this.frame.length)}, [this.frame.buffer]);
        this.frame = new Int16Array(480);
        this.energy = this.index = 0;
      }
    }
    return true;
  }
}

registerProcessor("pcm-capture", PcmCapture);
