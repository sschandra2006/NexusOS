class Pcm16kProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this._buffer = [];
    this._targetRate = 16000;
    this._chunkSize = 1600; // 100ms at 16kHz
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || !input[0]) return true;
    const channel = input[0];
    const ratio = sampleRate / this._targetRate;

    for (let i = 0; i < channel.length; i += ratio) {
      const idx = Math.floor(i);
      const s = Math.max(-1, Math.min(1, channel[idx] || 0));
      const int16 = s < 0 ? s * 0x8000 : s * 0x7fff;
      this._buffer.push(int16 | 0);
      if (this._buffer.length >= this._chunkSize) {
        const pcm = new Int16Array(this._buffer.splice(0, this._chunkSize));
        this.port.postMessage(pcm.buffer, [pcm.buffer]);
      }
    }
    return true;
  }
}

registerProcessor('pcm16k-processor', Pcm16kProcessor);
