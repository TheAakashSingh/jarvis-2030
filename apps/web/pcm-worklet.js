// Captures microphone audio, downsamples to 16 kHz mono PCM16 and posts ~100 ms chunks.
// It runs on the audio thread and never touches the network or storage.
class PcmCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 16000;
    this.position = 0;
    this.out = [];
    this.acc = 0;
    this.count = 0;
  }
  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel) return true;
    for (let i = 0; i < channel.length; i += 1) {
      this.acc += channel[i];
      this.count += 1;
      this.position += 1;
      if (this.position >= this.ratio) {
        this.position -= this.ratio;
        const value = Math.max(-1, Math.min(1, this.acc / this.count));
        this.out.push(value < 0 ? value * 0x8000 : value * 0x7fff);
        this.acc = 0;
        this.count = 0;
        if (this.out.length >= 1600) {
          this.port.postMessage(Int16Array.from(this.out).buffer);
          this.out = [];
        }
      }
    }
    return true;
  }
}
registerProcessor("pcm-capture", PcmCapture);
