// A machine with its own services (the Linux bench) and a connection: what the channel cards do when
// a connected model is the active one, and the way back to the machine's own model.
import { writeFileSync } from "node:fs";
import { ouvrirOnglet } from "./browser.mjs";
const BASE = `http://127.0.0.1:${process.env.BENCH_PANEL}`, FAUSSE = `http://127.0.0.1:${process.env.BENCH_GATEWAY}`;
const ICI = process.env.MOAWEE_BENCH, IMAGES = ICI;
const o = await ouvrirOnglet();
const { js, clic, pause, jusqua, capture, ecran, cdp } = o;
const banc = async chemin => (await fetch(BASE + chemin)).json();
const fausse = async chemin => (await fetch(FAUSSE + chemin)).json();
const rapport = { verifs: {} };
const verifier = (nom, ok, detail) => { rapport.verifs[nom] = ok ? "ok" : { FAILED: detail }; if (!ok) console.log("FAILED:", nom, JSON.stringify(detail)); };
const egal = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const ouvrir = async () => {
  await cdp("Page.navigate", { url: BASE + "/" });
  await jusqua("typeof dernier !== 'undefined' && dernier !== null && liaisons !== null && document.querySelectorAll('.canal').length === 4", "page loaded");
  await js(`historique.splice(0, historique.length, ...Array.from({length:119}, (_, i) => 46 + 9 * Math.sin(i / 9) + (i > 80 ? 14 : 0))); await rafraichir()`);
  await pause(300);
};
const fini = async () => { await jusqua("!occupe && document.querySelectorAll('.attente').length === 0", "action over"); await pause(450); };
const rafraichir = async () => { await js("await Promise.all([rafraichir(), rafraichirConnexions()])"); await pause(200); };
const toasts = () => js("[...document.querySelectorAll('.toast')].map(t => t.textContent)");
const dernierToast = async () => (await toasts()).pop();
const sansToasts = () => js("document.querySelectorAll('.toast').forEach(t => t.remove())");
const choisirDans = (selecteur, valeur) => js(`(() => { const s = document.querySelector(${JSON.stringify(selecteur)});
  s.value = ${JSON.stringify(valeur)}; s.dispatchEvent(new Event('change', {bubbles:true})); return s.value; })()`);
const poster = (methode, chemin, corps) => js(`await fetch(${JSON.stringify(chemin)}, {method:${JSON.stringify(methode)}, headers:{'Content-Type':'application/json'}, body:${JSON.stringify(JSON.stringify(corps))}}).then(async r => [r.status, await r.json()])`);
const NUM = { stt: 1, tts: 2, translation: 3, llm: 4 };
const carte = c => `#canaux .canal:nth-child(${NUM[c]})`;
const CMD = { marche: 1, relance: 2, verrou: 3, arme: 4 };
const cmd = (c, quoi) => `${carte(c)} .cmd:nth-child(${CMD[quoi]})`;
const lire = () => js(`({
  haut: [$('charges').textContent, $('tout').hidden, [...document.querySelectorAll('.tuile')].filter(t => !t.hidden).map(t => t.querySelector('h3').textContent)],
  canaux: Object.fromEntries([...document.querySelectorAll('.canal')].map(c => [c.querySelector('h3').textContent, {
    etat: c.querySelector('.etat').textContent, classes: c.className.replace('carte canal', '').trim(),
    faits: [...c.querySelectorAll('dd')].map(d => d.textContent),
    genre: c.querySelector('.actif span').textContent, puce: c.querySelector('.puce')?.textContent,
    moteur: c.querySelector('.moteur:not(.via)') && !c.querySelector('.moteur:not(.via)').hidden ? c.querySelector('.moteur:not(.via)').textContent : null,
    via: c.querySelector('.via') && !c.querySelector('.via').hidden ? c.querySelector('.via').textContent : null,
    liste: !c.querySelector('select') || c.querySelector('.ligne').hidden ? null
      : [...c.querySelector('select').children].map(n => n.tagName === 'OPTGROUP' ? '[' + n.label + '] ' + [...n.children].map(x => x.textContent + (x.disabled ? ' (off)' : '')).join(' / ') : n.textContent),
    valeur: c.querySelector('select')?.value, select: c.querySelector('select')?.disabled ? 'disabled' : 'enabled',
    choisir: c.querySelector('.ligne button') ? (c.querySelector('.ligne button').hidden ? 'hidden' : c.querySelector('.ligne button').disabled ? 'disabled' : 'enabled') : null,
    aide: c.querySelector('.modele .doux')?.textContent,
    cmds: [...c.querySelectorAll('.cmd')].map(b => b.textContent + (b.getAttribute('aria-pressed') === 'true' ? ' ON' : '') + (b.getAttribute('aria-disabled') ? ' BLOCKED (' + b.title + ')' : ''))}])),
  deborde: document.documentElement.scrollWidth > innerWidth})`);

await banc("/__remise"); await fausse("/__remise");
await pause(3500);
await ecran(1280, 900, false);
await ouvrir();
let e = rapport.depart = await lire(), a, recu;
verifier("linux: the four tiles and the two global buttons, as before", egal(e.haut, ["3 of 4 running", false, ["Swap", "Temperature", "Load", "Uptime"]]), e.haut);
verifier("linux, no connection: the lists are as before", egal(e.canaux.Chat.liste, ["LFM3 1.7B · 1,500 MB", "Qwen3.5 2B · 1,750 MB", "Ministral 3 3B · 2,950 MB", "Gemma 4 E2B · 3,200 MB (not installed)"]) &&
  e.canaux.Chat.aide === "Choosing restarts a running channel." && e.canaux.Translation.liste === null && e.canaux.Translation.aide === "The only model of this channel, about 750 MB when loading.", e.canaux);

// --- a connection is added from the page's own form
await clic("#ajouter"); await jusqua("$('fiche').open");
await clic("js:[...document.querySelectorAll('#f-adresses button')].find(b => b.textContent === 'LM Studio')");
await clic("#f-valider"); await fini();
e = rapport.avec = await lire();
verifier("with a connection: own models under This machine, connected ones under its name", egal(e.canaux.Chat.liste, ["[This machine] LFM3 1.7B · 1,500 MB / Qwen3.5 2B · 1,750 MB / Ministral 3 3B · 2,950 MB / Gemma 4 E2B · 3,200 MB (not installed) (off)",
  "[LM Studio · served by another program] gemma-4-e4b / qwen3.5-9b-instruct"]) && e.canaux.Chat.valeur === "lfm3-1.7b" &&
  e.canaux.Chat.aide === "Choosing restarts a running channel. Models under a connection's name are served by another program: their memory is not MoaWee's.", e.canaux.Chat);
verifier("a channel whose own model cannot be changed still offers the connected ones", egal(e.canaux.Translation.liste, ["[This machine] PLaMo 3 Translate 0.8B · 750 MB", "[LM Studio · served by another program] plamo-3-translate-1b"]) &&
  e.canaux.Translation.select === "enabled" && e.canaux.Translation.choisir === "disabled" && e.canaux.Translation.aide === "Models under a connection's name are served by another program: their memory is not MoaWee's.", e.canaux.Translation);
verifier("speech keeps its voices, nothing connected serves it", e.canaux["Text to speech"].liste.length === 2 && e.canaux["Text to speech"].liste[0].startsWith("[Piper] Jessica (fr)") && e.canaux["Speech to text"].liste === null, e.canaux["Text to speech"]);

// --- Chat (stopped, on demand): a connected model becomes its active model
await banc("/__vider"); await sansToasts();
await choisirDans(`${carte("llm")} select`, "@lmstudio/gemma-4-e4b");
await clic(`${carte("llm")} .ligne button`); await fini();
e = await lire(); a = await banc("/__actions"); recu = await fausse("/__recues");
rapport.chatRelie = { toast: await dernierToast(), carte: e.canaux.Chat, ctl: a.ctl, recue: recu.recues.at(-1) };
verifier("connected model chosen: only the gateway is told", egal(recu.recues.at(-1), ["PUT", "/moawee/v1/channels/llm", { model: "lmstudio/gemma-4-e4b" }]) && a.ctl.length === 0 &&
  rapport.chatRelie.toast === "Chat now uses gemma-4-e4b, served by LM Studio.", rapport.chatRelie);
const AILLEURS = "Chat is served by LM Studio, another program: this machine's own engine is not in use.";
const RIEN = "Chat is served by LM Studio, another program: MoaWee does not hold its model, so there is nothing to lock or keep warm.";
verifier("the card says so, and the engine's controls are disabled with the reason", e.canaux.Chat.etat === "connected" && e.canaux.Chat.classes === "connu relie" && e.canaux.Chat.genre === "Model" &&
  e.canaux.Chat.puce === "gemma-4-e4b" && e.canaux.Chat.via === "LM Studio" && e.canaux.Chat.aide === "Served by LM Studio, another program: its memory is not MoaWee's. Choose one of this machine's models to come back." &&
  egal(e.canaux.Chat.cmds, [`Start BLOCKED (${AILLEURS})`, `Restart BLOCKED (${AILLEURS})`, `Lock BLOCKED (${RIEN})`, `Keep warm BLOCKED (${RIEN})`, "Close"]) && e.haut[0] === "3 of 4 running · 1 served through a connection", e.canaux.Chat);
await sansToasts();
rapport.clicsBloques = [];
for (const quoi of ["marche", "relance", "verrou", "arme"]) { await clic(cmd("llm", quoi)); await pause(250); rapport.clicsBloques.push(await dernierToast()); }
a = await banc("/__actions"); recu = await fausse("/__recues");
verifier("a click on a disabled control runs nothing and says why", a.ctl.length === 0 && recu.recues.at(-1)[1] === "/moawee/v1/channels/llm" && "model" in recu.recues.at(-1)[2] &&
  egal(rapport.clicsBloques, [AILLEURS, AILLEURS, RIEN, RIEN]), [rapport.clicsBloques, a.ctl]);

// --- Translation (running): connected model chosen; its engine can still be stopped to free its memory
await choisirDans(`${carte("translation")} select`, "@lmstudio/plamo-3-translate-1b");
await clic(`${carte("translation")} .ligne button`); await fini();
e = await lire();
rapport.tradRelie = e.canaux.Translation;
verifier("a running engine left unused can still be stopped, nothing else", e.canaux.Translation.etat === "connected" && e.canaux.Translation.cmds[0] === "Stop" && e.canaux.Translation.cmds.slice(1, 4).every(t => t.includes("BLOCKED")) &&
  e.canaux.Translation.faits[0].endsWith("MB"), e.canaux.Translation);
await banc("/__vider");
await clic(cmd("translation", "marche")); await fini();
e = await lire(); a = await banc("/__actions");
verifier("stopping it: the command runs, then Start is disabled too", egal(a.ctl, [["plamoctl", "off"]]) && e.canaux.Translation.cmds[0].startsWith("Start BLOCKED (Translation is served by LM Studio") && e.canaux.Translation.faits[0] === "—", [a.ctl, e.canaux.Translation]);

// --- the 1280 px picture: two channels served by LM Studio, two by the machine
await clic('[data-cle="test:lmstudio"]'); await fini();
await pause(6500); await sansToasts(); await rafraichir();
rapport.bureau = await lire();
verifier("no overflow at 1280", !rapport.bureau.deborde, null);
await capture(`${IMAGES}/connected-1280.png`);

// --- back to the machine's own model
await banc("/__vider"); await sansToasts();
await choisirDans(`${carte("llm")} select`, "lfm3-1.7b");      // the model the machine is set to: no command needed
await clic(`${carte("llm")} .ligne button`); await fini();
e = await lire(); a = await banc("/__actions"); recu = await fausse("/__recues");
rapport.retour = { toast: await dernierToast(), ctl: a.ctl, recue: recu.recues.at(-1), carte: e.canaux.Chat };
verifier("back to the model the machine is set to: PUT model null, no command", egal(recu.recues.at(-1), ["PUT", "/moawee/v1/channels/llm", { model: null }]) && a.ctl.length === 0 &&
  rapport.retour.toast === "Chat is back on LFM3 1.7B, on this machine." && e.canaux.Chat.etat === "stopped" && e.canaux.Chat.classes === "connu" && e.canaux.Chat.via === null &&
  e.canaux.Chat.puce === "LFM3 1.7B" && egal(e.canaux.Chat.cmds, ["Start", "Restart", "Lock", "Keep warm", "Close"]), rapport.retour);
await choisirDans(`${carte("llm")} select`, "@lmstudio/qwen3.5-9b-instruct");
await clic(`${carte("llm")} .ligne button`); await fini();
await banc("/__vider"); await sansToasts();
await choisirDans(`${carte("llm")} select`, "qwen3.5-2b");     // another of the machine's models: null, then its command
await clic(`${carte("llm")} .ligne button`); await fini();
e = await lire(); a = await banc("/__actions"); recu = await fausse("/__recues");
rapport.retourAutre = { toast: await dernierToast(), ctl: a.ctl, recue: recu.recues.at(-1), carte: e.canaux.Chat };
verifier("back to another of the machine's models: PUT model null, then the existing command", egal(recu.recues.at(-1), ["PUT", "/moawee/v1/channels/llm", { model: null }]) && egal(a.ctl, [["chatctl", "choisir", "qwen3.5-2b"]]) &&
  rapport.retourAutre.toast.startsWith("Chat is back on Qwen3.5 2B, on this machine.\nModel chosen: Qwen3.5 2B") && e.canaux.Chat.puce === "Qwen3.5 2B" && e.canaux.Chat.via === null, rapport.retourAutre);
await banc("/__vider"); await sansToasts();
await choisirDans(`${carte("translation")} select`, "plamo-3-translate");   // a channel with no command to choose
await clic(`${carte("translation")} .ligne button`); await fini();
e = await lire(); a = await banc("/__actions"); recu = await fausse("/__recues");
verifier("back on a channel without a choice command: PUT model null alone", egal(recu.recues.at(-1), ["PUT", "/moawee/v1/channels/translation", { model: null }]) && a.ctl.length === 0 &&
  (await dernierToast()) === "Translation is back on PLaMo 3 Translate 0.8B, on this machine." && e.canaux.Translation.etat === "stopped" && e.canaux.Translation.cmds[0] === "Start", [a, e.canaux.Translation]);

// --- a refusal the machine can foresee comes before anything is changed
await choisirDans(`${carte("llm")} select`, "@lmstudio/gemma-4-e4b");
await clic(`${carte("llm")} .ligne button`); await fini();
const avant = (await fausse("/__recues")).recues.length;
rapport.absent = await poster("POST", "/api/action", { canal: "llm", modele: "gemma-4-e2b" });   // not installed
verifier("an own model the machine cannot serve is refused before the gateway is told", rapport.absent[0] === 400 && /not installed/.test(rapport.absent[1].error) && (await fausse("/__recues")).recues.length === avant, rapport.absent);
// --- a locked channel keeps its model
await choisirDans(`${carte("llm")} select`, "qwen3.5-2b");
await clic(`${carte("llm")} .ligne button`); await fini();
await clic(cmd("stt", "verrou")); await fini();
await clic(cmd("tts", "arme")); await fini();
rapport.verrou = await poster("POST", "/api/action", { canal: "stt", modele: "lmstudio/gemma-4-e4b" });
verifier("a locked channel does not take a connected model", egal(rapport.verrou, [200, { ok: false, sortie: "Speech to text is locked: unlock it before changing its model." }]), rapport.verrou);
// A state that is on when a connected model takes the channel can still be switched off
await poster("PUT", "/api/connexions/lmstudio", { canaux: ["translation", "llm", "tts"], modeles: { "qwen3.5-9b-instruct": { canaux: ["tts"] } } });
await rafraichir();
// On a busy machine the state takes a while to come: the controls wait for it, and an answer that comes late is not shown.
await js(`window.vite = window.fetch; window.fetch = async (u, ...r) => { const lu = await vite(u, ...r);
  if (String(u).endsWith("/api/etat")) await new Promise(ok => setTimeout(ok, 1200)); return lu; }; rafraichir(); 0`);
await choisirDans(`${carte("tts")} select`, "@lmstudio/qwen3.5-9b-instruct");
await clic(`${carte("tts")} .ligne button`); await fini();
e = await lire();
rapport.voixReliee = e.canaux["Text to speech"];
verifier("speech served by a connection: model named, engine pill gone, warm can be switched off", e.canaux["Text to speech"].etat === "connected" && e.canaux["Text to speech"].genre === "Model" && e.canaux["Text to speech"].puce === "qwen3.5-9b-instruct" &&
  e.canaux["Text to speech"].moteur === null && e.canaux["Text to speech"].cmds[3] === "Keep warm ON" && e.canaux["Text to speech"].cmds[0] === "Stop" && e.canaux["Text to speech"].cmds[2].startsWith("Lock BLOCKED"), e.canaux["Text to speech"]);
await banc("/__vider"); await sansToasts();
await choisirDans(`${carte("tts")} select`, "piper|pierre");   // back, to another voice than the machine's
await clic(`${carte("tts")} .ligne button`); await fini();
e = await lire(); a = await banc("/__actions");
await js("window.fetch = window.vite; 0");
verifier("speech back to another voice: null, then the voice command", egal(a.ctl, [["voixctl", "choisir", "pierre"]]) && e.canaux["Text to speech"].puce === "Pierre" && e.canaux["Text to speech"].moteur === "Piper engine" && e.canaux["Text to speech"].via === null, [a.ctl, e.canaux["Text to speech"]]);

// --- 390 px
await choisirDans(`${carte("llm")} select`, "@lmstudio/gemma-4-e4b");
await clic(`${carte("llm")} .ligne button`); await fini();
await ecran(390, 844, true);
await ouvrir();
e = rapport.telephone = await lire();
verifier("390: same state, no overflow", !e.deborde && e.canaux.Chat.etat === "connected" && e.canaux.Chat.cmds.slice(0, 4).every(t => t.includes("BLOCKED")), e.canaux.Chat);
await sansToasts();
await clic(cmd("llm", "relance")); await pause(300);
verifier("390: a tap on a disabled control says why", (await dernierToast()) === AILLEURS, await toasts());
await pause(10500); await sansToasts();
await capture(`${IMAGES}/connected-390.png`);

rapport.erreursConsole = o.erreurs.filter(x => !(x.includes("status of 400") && x.includes("/api/action")));
verifier("no console error", rapport.erreursConsole.length === 0, rapport.erreursConsole);
writeFileSync(`${ICI}/connected.json`, JSON.stringify(rapport, null, 1));
const rates = Object.values(rapport.verifs).filter(v => v !== "ok").length;
console.log(`${Object.keys(rapport.verifs).length - rates} ok of ${Object.keys(rapport.verifs).length}`);
process.exitCode = rates ? 1 : 0;
await banc("/__remise"); await fausse("/__remise");
await o.fermer();
