// Shared by the drivers: one tab of the headless Edge on port BENCH_BROWSER, real clicks and keys, console
// errors collected, screenshots.
import { writeFileSync } from "node:fs";
export async function ouvrirOnglet() {
  const cible = await (await fetch(`http://127.0.0.1:${process.env.BENCH_BROWSER}/json/new?about:blank`, { method: "PUT" })).json();
  const ws = new WebSocket(cible.webSocketDebuggerUrl);
  await new Promise((ok, ko) => { ws.onopen = ok; ws.onerror = ko; });
  let n = 0;
  const attente = new Map(), erreurs = [];
  ws.addEventListener("message", ev => {
    const m = JSON.parse(ev.data);
    if (m.id && attente.has(m.id)) {
      const [ok, ko] = attente.get(m.id);
      attente.delete(m.id);
      return m.error ? ko(new Error(m.error.message)) : ok(m.result);
    }
    if (m.method === "Runtime.exceptionThrown") erreurs.push("exception: " + (m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text));
    if (m.method === "Runtime.consoleAPICalled" && ["error", "warning", "assert"].includes(m.params.type))
      erreurs.push(`console.${m.params.type}: ` + m.params.args.map(a => a.value ?? a.description).join(" "));
    if (m.method === "Log.entryAdded" && ["error", "warning"].includes(m.params.entry.level))
      erreurs.push(`log.${m.params.entry.level}: ${m.params.entry.text} ${m.params.entry.url || ""}`);
  });
  const cdp = (method, params = {}) => new Promise((ok, ko) => {
    const id = ++n;
    attente.set(id, [ok, ko]);
    ws.send(JSON.stringify({ id, method, params }));
  });
  const js = async expression => {
    const r = await cdp("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true, replMode: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
    return r.result.value;
  };
  const pause = ms => new Promise(r => setTimeout(r, ms));
  const jusqua = async (expression, quoi) => {
    for (let i = 0; i < 150; i++) { if (await js(expression)) return; await pause(100); }
    throw new Error("never true: " + (quoi || expression));
  };
  // A real click in the middle of the element the selector (or the expression "js:...") gives.
  const clic = async selecteur => {
    const trouve = selecteur.startsWith("js:") ? selecteur.slice(3) : `document.querySelector(${JSON.stringify(selecteur)})`;
    const point = await js(`(() => { const e = ${trouve}; if (!e) return null; e.scrollIntoView({block:"center"});
      const b = e.getBoundingClientRect(); return [b.x + b.width / 2, b.y + b.height / 2]; })()`);
    if (!point) throw new Error("nothing to click: " + selecteur);
    for (const type of ["mousePressed", "mouseReleased"])
      await cdp("Input.dispatchMouseEvent", { type, x: point[0], y: point[1], button: "left", clickCount: 1 });
    await pause(120);
  };
  // Real typing into the focused field.
  const taper = texte => cdp("Input.insertText", { text: texte });
  const touche = async (key, code, keyCode) => {
    for (const type of ["keyDown", "keyUp"])
      await cdp("Input.dispatchKeyEvent", { type, key, code, windowsVirtualKeyCode: keyCode, nativeVirtualKeyCode: keyCode });
  };
  const capture = async (fichier, haut = true) => {
    if (haut) await js("window.scrollTo(0, 0)");
    await pause(300);
    const { data } = await cdp("Page.captureScreenshot", { format: "png", captureBeyondViewport: haut });
    writeFileSync(fichier, Buffer.from(data, "base64"));
  };
  const ecran = (width, height, mobile) => cdp("Emulation.setDeviceMetricsOverride",
    { width, height, deviceScaleFactor: mobile ? 2 : 1, mobile });
  for (const d of ["Runtime", "Page", "Log", "Network"]) await cdp(d + ".enable");
  await cdp("Network.setCacheDisabled", { cacheDisabled: true });
  const fermer = async () => { await cdp("Target.closeTarget", { targetId: cible.id }).catch(() => {}); ws.close(); };
  return { cdp, js, pause, jusqua, clic, taper, touche, capture, ecran, erreurs, fermer };
}
