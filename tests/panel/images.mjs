// Draws the pictures of docs/images: the real pages, in front of sample data. What the pages show (the machine,
// its figures, the other machines, the conversation) is made up here. The figures of the channels are those an
// Orange Pi Zero 3W gave; the other machines are shown without any, since nobody measured them.
import { ouvrirOnglet } from "./browser.mjs";
const PANEL = `http://127.0.0.1:${process.env.BENCH_PANEL}/`, APP = `http://127.0.0.1:${process.env.BENCH_APP}/index.html`;
const IMAGES = process.env.MOAWEE_IMAGES;

const HEARD = "The meeting moves to Thursday at ten. Ask Emma to bring the plans, and book the small room.";
const SAID = [
  ["I have cooked rice left from yesterday. What can I make in ten minutes?",
   "Fried rice is perfect for that. Heat a little oil, fry an egg, then add the cold rice and any vegetables you have. Finish with a splash of soy sauce."],
  ["No soy sauce. Anything else?",
   "Lemon juice and a pinch of salt work well. Add some butter at the end and it will taste even better."]];
const TO_TRANSLATE = "The library closes at six today. You can leave your books in the box by the door.";
const TRANSLATED = "La bibliothèque ferme à six heures aujourd'hui. Vous pouvez laisser vos livres dans la boîte près de la porte.";

// The app's pages find here what Tauri gives them on a computer, and the Android app on a phone.
const app = phone => `(() => {
  const service = (actif, rss) => ({ actif, auto: actif, rss, demande: !actif });
  const state = { memoire: { total: 3847, dispo: 1904, swap_total: 0 }, voix: "jessica", modele: "LFM3-1.7B.gguf",
    services: { transcription: service(true, 445), plamo: service(true, 707), chat: service(false), voix: service(true, 431) },
    systeme: { temp: 46, charge: [0.2, 0.3, 0.4], uptime: 93784 } };
  const answers = { "/api/etat": state,
    "/moawee/v1/capabilities": { channels: { stt: {}, tts: {}, translation: {}, llm: {} } },
    "/v1/models": { data: [{ id: "lfm3-1.7b", channels: ["llm"] }, { id: "qwen3.5-2b", channels: ["llm"] }] } };
  const replies = ${JSON.stringify(SAID.map(one => one[1]))};
  const answer = (command, request, event) => {
    if (command === "transcrire") return ${JSON.stringify(HEARD)};
    if (command !== "flux") return answers[request.chemin] ?? {};
    const text = request.corps.model.startsWith("traduction") ? ${JSON.stringify(TRANSLATED)} : replies.shift();
    for (const word of text.split(/(?<= )/)) event({ choices: [{ delta: { content: word } }] });
    return null;
  };
  if (${phone}) window.MoaWeeAndroid = { copy() {}, call: (id, command, request) => setTimeout(() => {
    const ok = answer(command, JSON.parse(request), event => MoaWeeAnswer({ id, event }));
    MoaWeeAnswer({ id, ok });
  }, 20) };
  else window.__TAURI__ = { core: { Channel: class { onmessage = () => {}; },
    invoke: async (command, request) => answer(command, request, event => request.canal.onmessage(event)) } };
})()`;

// The administration page is served by its real server (machine.py); these answers are put in place of its own.
const panel = `(() => {
  const real = window.fetch, date = new Date().toISOString().slice(0, 10);
  const measured = { stt: { load_s: 5.7, realtime_factor: 3.7, date }, tts: { load_s: 1.8, realtime_factor: 6, date },
    translation: { load_s: 4.3, write_tps: 17.3, read_tps: 86.3, date }, llm: { load_s: 16.4, write_tps: 8.4, read_tps: 64.2, date } };
  const held = { stt: 445, tts: 431, translation: 707, llm: 0 }, names = { stt: "transcription", tts: "voix", translation: "plamo", llm: "chat" };
  const channel = (id, name, model, own, more) => ({ id, name, model, models: own, own, connected: false, loaded: false, warm: false, locked: false,
    off: false, managed: true, running: false, measured: { write_tps: null, read_tps: null, realtime_factor: null, load_s: null }, ...more });
  const stt = "cohere-transcribe-2.0-nano", plamo = "plamo-3-translate";
  const machines = { status: "ok", message: "", role: "host", name: "board", host: null, joining: null, adoption: "off", asking: [], detected: [], protected: true,
    machines: [
      { id: "phone", name: "Old phone", online: true, joined: date, rtt_ms: 9, last_seen_s: 3, requests: 1, os: "android", cores: 8, load: null,
        memory_mb: 5630, memory_free_mb: 2310, channels: [
          channel("stt", "Speech to text", stt, [stt], {}), channel("tts", "Text to speech", "piper", ["piper"], {}),
          channel("translation", "Translation", plamo, [plamo], { loaded: true, warm: true, locked: true, running: true })] },
      { id: "desk", name: "Desk computer", online: true, joined: date, rtt_ms: 2, last_seen_s: 5, requests: 0, os: "windows", cores: 8, load: null,
        memory_mb: 16088, memory_free_mb: 9240, channels: [
          channel("llm", "Chat", "qwen3.5-2b", ["qwen3.5-2b", "lfm3-1.7b"], { loaded: true, running: true })] }],
    assigned: SERVED ? [{ model: plamo, node: "phone", fallback: true }, { model: "qwen3.5-2b", node: "desk", fallback: true }] : [] };
  window.fetch = async (path, options) => {
    if (String(path) === "/api/machines") return Response.json(machines);
    if (String(path) === "/api/access") return Response.json({ ...await (await real(path)).json(), password: true, open: true });
    const answer = await real(path, options);
    if (String(path) !== "/api/etat") return answer;
    const state = await answer.json();
    state.memoire = { ...state.memoire, dispo: 1904, swap_util: 0 };
    state.systeme = { ...state.systeme, temp: 46 };
    for (const [id, rss] of Object.entries(held)) {
      const at = { actif: rss > 0, rss: rss || null }, card = state.canaux[id];
      Object.assign(state.services[names[id]], at);
      Object.assign(card, at, { mesure: measured[id], mesurable: true, verrou: id === "stt", arme: id === "stt" || id === "translation" });
    }
    return Response.json(state);
  };
})()`;

async function open(url, source, width, height, scale, ready) {
  const tab = await ouvrirOnglet();
  await tab.cdp("Page.addScriptToEvaluateOnNewDocument", { source });
  await tab.cdp("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: scale, mobile: width < 500 });
  await tab.cdp("Page.navigate", { url });
  await tab.jusqua(ready, "page loaded");
  return tab;
}
const quiet = tab => tab.js("document.querySelectorAll('.toast').forEach(t => t.remove()); document.activeElement.blur()");
const APP_READY = "typeof capacites === 'function' && $('pilule').textContent.includes('free')";

let tab = await open(APP, app(false), 1040, 720, 1.5, APP_READY);
await tab.clic("nav [data-vue=discussion]");
for (const [question, reply] of SAID) {
  await tab.clic("#saisie"); await tab.taper(question); await tab.clic("#envoyer");
  await tab.jusqua(`[...document.querySelectorAll('.bulle.lui .texte')].pop()?.textContent === ${JSON.stringify(reply)}`, "the reply");
}
await quiet(tab);
await tab.capture(`${IMAGES}/app-chat.png`, false);
await tab.clic("nav [data-vue=dictee]");
await tab.js("$('langdictee').value = 'en'");
await tab.clic("#vue-dictee button.micro"); await tab.pause(1500); await tab.clic("#vue-dictee button.micro");
await tab.jusqua("$('dictee').value !== ''", "the dictated text");
await tab.clic("#vue-dictee button.micro"); await tab.pause(4300);
await tab.jusqua("parseFloat(document.querySelector('#vue-dictee .niveau').firstElementChild.style.width) > 30", "a sound is heard");
await quiet(tab);
await tab.capture(`${IMAGES}/app-dictation.png`, false);
await tab.fermer();

tab = await open(APP, app(true), 411, 820, 2, APP_READY);
await tab.clic("nav [data-vue=traduction]");
await tab.js("$('langtrad').value = 'fr'");
await tab.clic("#source"); await tab.taper(TO_TRANSLATE); await tab.clic("#traduire");
await tab.jusqua(`$('resultat').textContent === ${JSON.stringify(TRANSLATED)}`, "the translation");
await quiet(tab);
await tab.capture(`${IMAGES}/phone.png`, false);
await tab.fermer();

const PANEL_READY = "typeof dernier !== 'undefined' && dernier !== null && machines.reseau !== null && document.querySelectorAll('.canal').length === 4";
const from = async (first, last) => tab.js(`(() => { scrollTo(0, 0); const top = document.querySelector("${first}").getBoundingClientRect().top;
  return [Math.max(0, top), document.querySelector("${last}").getBoundingClientRect().bottom]; })()`);
for (const [name, served, first, last] of [["panel", false, "body", "#canaux"], ["machines", true, "#s-machines", "#s-machines"]]) {
  tab = await open(PANEL, panel.replace("SERVED", served), 1180, 900, 1.25, PANEL_READY);
  await tab.js("historique.splice(0, historique.length, ...Array.from({length: 119}, (_, i) => i < 40 ? 24 : i < 75 ? 32 : 51)); await rafraichir()");
  if (served) await tab.clic("[data-noeud=phone]");
  await tab.pause(500);
  await quiet(tab);
  const [top, bottom] = await from(first, last), margin = first === "body" ? 0 : 20;
  const { data } = await tab.cdp("Page.captureScreenshot", { format: "png", captureBeyondViewport: true,
    clip: { x: 0, y: top - margin, width: 1180, height: bottom - top + margin + 20, scale: 1 } });
  (await import("node:fs")).writeFileSync(`${IMAGES}/${name}.png`, Buffer.from(data, "base64"));
  await tab.fermer();
}
console.log(`app-chat, app-dictation, phone, panel and machines drawn in ${IMAGES}`);
