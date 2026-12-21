// Relaie les blocs du micro à la page (fil audio).
class Capture extends AudioWorkletProcessor {
  process(entrees) {
    const canal = entrees[0] && entrees[0][0];
    if (canal) this.port.postMessage(new Float32Array(canal));
    return true;
  }
}
registerProcessor("capture", Capture);
