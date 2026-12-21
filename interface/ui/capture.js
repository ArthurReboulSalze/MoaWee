// Relays the microphone's blocks to the page (audio thread).
class Capture extends AudioWorkletProcessor {
  process(entrees) {
    const canal = entrees[0] && entrees[0][0];
    if (canal) this.port.postMessage(new Float32Array(canal));
    return true;
  }
}
registerProcessor("capture", Capture);
