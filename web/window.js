// Forward mono samples only for the requested, time-limited listening window.
class WindowCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.data=new Float32Array(800);
    this.n=0;
  }
  process(inputs,outputs) {
    const input=inputs[0][0];
    if (!input) return true;
    outputs[0][0].set(input);
    for (const value of input) {
      this.data[this.n++]=value;
      if (this.n===this.data.length) {
        this.port.postMessage(this.data);
        this.n=0;
      }
    }
    return true;
  }
}
registerProcessor('listen-window',WindowCapture);
