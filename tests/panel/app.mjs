// The app's pages as the Android app shows them, on a Galaxy A70's screen: MoaWeeAndroid (the Rust library
// behind interface/ui/android.js) is played here, and so is the microphone, by the browser.
import { writeFileSync } from "node:fs";
import { ouvrirOnglet } from "./browser.mjs";
const BASE = `http://127.0.0.1:${process.env.BENCH_PANEL}`, BENCH = process.env.MOAWEE_BENCH;
const o = await ouvrirOnglet();
const { js, clic, pause, jusqua, taper, capture, ecran, cdp } = o;
const report = {};
const check = (name, ok, detail) => { report[name] = ok ? "ok" : { FAILED: detail }; if (!ok) console.log("FAILED:", name, JSON.stringify(detail)); };

const PHONE = `(() => {
  window.asked = []; window.copied = null;
  const service = (actif, rss) => ({ actif, auto: true, rss });
  const state = { memoire: { total: 3847, dispo: 1782, swap_total: 0 }, voix: "jessica", modele: "LFM3-1.7B.gguf",
    services: { transcription: service(true, 445), plamo: service(true, 707), chat: { ...service(false), auto: false, demande: true }, voix: service(true, 431) },
    systeme: { temp: 46, charge: [0.2, 0.3, 0.4], uptime: 40000 } };
  const word = t => ({ choices: [{ delta: { content: t } }] });
  const answers = {
    "/api/etat": state, "/health": { status: "ok" }, "/api/action": { ok: true, sortie: "Done" },
    "/moawee/v1/capabilities": { channels: { stt: {}, tts: {}, translation: {}, llm: {} } },
    "/v1/models": { data: [{ id: "lfm3-1.7b", channels: ["llm"] }, { id: "gemma-4-e2b", channels: ["llm"], exclusive: true }] } };
  window.MoaWeeAndroid = { copy: text => { window.copied = text; }, call: (id, command, request) => {
    const said = JSON.parse(request);
    window.asked.push({ command, ...said, audio: said.audio && atob(said.audio).slice(0, 4) + said.audio.length });
    const tell = (...all) => all.forEach((one, i) => setTimeout(() => MoaWeeAnswer({ id, ...one }), 20 * (i + 1)));
    if (said.serveur === "nowhere") return tell({ error: "nowhere unreachable" });
    if (command === "transcrire") return tell({ ok: "Hello from the phone." });
    if (command === "flux") return said.chemin.endsWith("speech") ? tell({ ok: null })
      : tell({ event: word("The garden ") }, { event: word("is quiet.") }, { ok: null });
    tell({ ok: answers[said.chemin] ?? {} });
  } };
})()`;
await cdp("Page.addScriptToEvaluateOnNewDocument", { source: PHONE });
await cdp("Emulation.setTouchEmulationEnabled", { enabled: true });
await cdp("Emulation.setEmitTouchEventsForMouse", { enabled: false });
await ecran(411, 866, true);
await cdp("Page.navigate", { url: BASE + "/index.html" });
await jusqua("typeof capacites === 'function' && $('pilule').textContent.includes('free')", "page loaded");
// What the page was doing when something never came.
const until = (what, name) => jusqua(what, name).catch(async e => {
  await capture(`${BENCH}/stuck.png`, false);
  throw new Error(e.message + " " + JSON.stringify(await js(`({ asked: asked.slice(-4), focus: document.activeElement.id, saisie: $("saisie").value, repond, mic: [...document.querySelectorAll(".micro")].map(b => b.dataset.etat),
    toasts: [...document.querySelectorAll(".toast")].map(t => t.textContent) })`)) + JSON.stringify(o.erreurs));
});
const see = name => js(`vue(${JSON.stringify(name)})`).then(() => pause(150));
// Nothing wider than the screen, nothing under the menu, and buttons a finger can hit.
const fits = () => js(`(() => {
  const menu = document.querySelector("aside").getBoundingClientRect(), wrong = [];
  if (document.documentElement.scrollWidth > innerWidth) wrong.push("wider than the screen: " + document.documentElement.scrollWidth);
  for (const e of document.querySelectorAll("main > section:not([hidden]) :is(button, select, textarea, input, .sortie)")) {
    const b = e.getBoundingClientRect();
    if (!b.width) continue;
    if (b.left < 0 || b.right > innerWidth + 1) wrong.push("out of the screen: " + (e.id || e.textContent));
    if (e.closest("section").classList.contains("pleine") && b.bottom > menu.top) wrong.push("under the menu: " + (e.id || e.textContent));
    if (e.matches("button, select") && b.height < 38) wrong.push("too small: " + (e.id || e.textContent) + " " + b.height);
  }
  return wrong; })()`);

check("a model that waits is not called disabled", (await js("$('services').innerText")).includes("loads when needed"), await js("$('services').innerText"));
check("the page talks through the phone's bridge", (await js("asked.map(a => a.chemin)")).includes("/api/etat"), await js("asked"));
for (const [view, title] of [["etat", "status"], ["discussion", "chat"], ["dictee", "dictation"], ["traduction", "translation"], ["voix", "speech"], ["reglages", "settings"]]) {
  await clic(`nav [data-vue=${view}]`);
  await pause(200);
  const wrong = await fits();
  check(`${title} fits a phone`, !wrong.length, wrong);
  await capture(`${BENCH}/${title}.png`, false);
}

await see("traduction");
await clic("#source"); await taper("Le jardin est calme."); await clic("#traduire");
await until("$('resultat').textContent === 'The garden is quiet.'", "translation");
check("an answer arrives in pieces", true);
await clic("#copiertrad"); await pause(100);
check("copying goes through the phone", (await js("copied")) === "The garden is quiet.", await js("copied"));

await see("dictee");
await clic("#vue-dictee button.micro");   // a tap locks it
await until("parseFloat(document.querySelector('#vue-dictee .niveau').firstElementChild.style.width) > 5", "a sound is heard");
await pause(300);
check("the microphone listens", (await js("document.querySelector('#vue-dictee .micro').dataset.etat")) === "ecoute", await js("[...document.querySelectorAll('.toast')].map(t => t.textContent)"));
await capture(`${BENCH}/listening.png`, false);
await clic("#vue-dictee button.micro");
await until("$('dictee').value === 'Hello from the phone.'", "dictated text");
const heard = await js("asked.find(a => a.command === 'transcrire')");
check("the recording crosses the bridge whole", /^RIFF\d{4,}$/.test(heard.audio) && heard.langue === "fr" && heard.nettoyer === "0", heard);
check("and the keyboard stays down", (await js("document.activeElement.id")) !== "dictee", null);

await see("discussion");
await clic("#saisie"); await taper("How is the garden?"); await clic("#envoyer");
await until("[...document.querySelectorAll('.bulle.lui .texte')].pop()?.textContent === 'The garden is quiet.'", "chat");
check("the chat still fits", !(await fits()).length, await fits());
await capture(`${BENCH}/chat-answer.png`, false);
await clic("#persona"); await pause(200);
await capture(`${BENCH}/characters.png`, false);
check("the characters fit", await js("$('personas').open && $('personas').getBoundingClientRect().right <= innerWidth && $('personas').scrollWidth <= $('personas').clientWidth"), null);
check("the back gesture closes them, then leaves the app", (await js("[MoaWeeBack(), $('personas').open, MoaWeeBack()].join()")) === "true,false,false", null);

await see("reglages");
await js("$('adresse').value = 'nowhere'"); await clic("#enregistrer");
await until("$('essai').textContent.includes('✗')", "an error said");
check("an error is said", (await js("$('essai').textContent")).includes("nowhere unreachable"), await js("$('essai').textContent"));

await ecran(866, 411, true);
for (const view of ["etat", "discussion", "dictee", "reglages"]) {
  await see(view);
  check(`${view} is not wider than a phone on its side`, await js("document.documentElement.scrollWidth <= innerWidth"), null);
}
await see("discussion");
await capture(`${BENCH}/side.png`, false);
const errors = o.erreurs.filter(e => !e.includes("favicon.ico"));
check("nothing in the console", !errors.length, errors);

writeFileSync(`${BENCH}/app.json`, JSON.stringify(report, null, 1));
const missed = Object.values(report).filter(v => v !== "ok").length;
console.log(`${Object.keys(report).length - missed} ok of ${Object.keys(report).length}`);
process.exitCode = missed ? 1 : 0;
await o.fermer();
