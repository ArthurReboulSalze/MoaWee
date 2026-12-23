// Drives the panel page in headless Edge through its debugging port: real clicks, console
// errors collected, screenshots at 1280 px and at 390 px. Started by run.py, with machine.py.
import { writeFileSync } from "node:fs";
const BASE = `http://127.0.0.1:${process.env.BENCH_PANEL}`;
const ICI = process.env.MOAWEE_BENCH;
// Its own tab, so that nothing else in the browser is touched or listened to.
const cible = await (await fetch(`http://127.0.0.1:${process.env.BENCH_BROWSER}/json/new?about:blank`, { method: "PUT" })).json();
const ws = new WebSocket(cible.webSocketDebuggerUrl);
await new Promise((ok, ko) => { ws.onopen = ok; ws.onerror = ko; });
let n = 0;
const attente = new Map();
const erreurs = [];
const dialogues = [];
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
  if (m.method === "Page.javascriptDialogOpening") {
    dialogues.push(m.params.message);
    cdp("Page.handleJavaScriptDialog", { accept: true });
  }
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
  for (let i = 0; i < 100; i++) { if (await js(expression)) return; await pause(100); }
  throw new Error("jamais vrai : " + (quoi || expression));
};
const clic = async selecteur => {
  const [x, y] = await js(`(() => { const e = document.querySelector(${JSON.stringify(selecteur)}); e.scrollIntoView({block:"center"});
    const b = e.getBoundingClientRect(); return [b.x + b.width / 2, b.y + b.height / 2]; })()`);
  for (const type of ["mousePressed", "mouseReleased"])
    await cdp("Input.dispatchMouseEvent", { type, x, y, button: "left", clickCount: 1 });
};
const banc = async chemin => (await fetch(BASE + chemin)).json();
const capture = async nom => {
  await js("window.scrollTo(0, 0)");
  await pause(300);
  const { data } = await cdp("Page.captureScreenshot", { format: "png", captureBeyondViewport: true });
  writeFileSync(`${ICI}/${nom}`, Buffer.from(data, "base64"));
};
const ecran = (width, height, mobile) => cdp("Emulation.setDeviceMetricsOverride",
  { width, height, deviceScaleFactor: mobile ? 2 : 1, mobile });
const ouvrir = async cartes => {
  await cdp("Page.navigate", { url: BASE + "/" });
  await jusqua(`typeof dernier !== 'undefined' && dernier !== null && document.querySelectorAll('.canal').length === ${cartes}`, "page chargée");
  // Ten minutes of readings, so that the curve shows something.
  await js(`historique.splice(0, historique.length, ...Array.from({length:119}, (_, i) => 46 + 9 * Math.sin(i / 9) + (i > 80 ? 14 : 0))); await rafraichir()`);
  await pause(400);
};
const NUM = { stt: 1, tts: 2, translation: 3, llm: 4, image: 5 };
const carte = c => `#canaux .canal:nth-child(${NUM[c]})`;
const CMD = { marche: 1, relance: 2, verrou: 3, arme: 4 };
const cmd = (c, quoi) => `${carte(c)} .cmd:nth-child(${CMD[quoi]})`;
const lire = () => js(`({
  haut: [$('libre').textContent, $('charges').textContent, ...[...document.querySelectorAll('.tout button')].map(b => b.textContent)],
  legende: [...document.querySelectorAll('#legende li')].map(l => l.innerText.replace(/\\n/g, ' ') + (l.querySelector('svg') ? ' [' + l.querySelector('svg').getAttribute('aria-label') + ']' : '')),
  barre: $('membarre').children.length, note: !$('sanscatalogue').hidden,
  canaux: Object.fromEntries([...document.querySelectorAll('.canal')].map(c => [c.querySelector('h3').textContent, {
    etat: c.querySelector('.etat').textContent, absent: c.classList.contains('absent'),
    badges: [...c.querySelectorAll('.badge')].filter(b => !b.hidden).map(b => b.getAttribute('aria-label')),
    faits: [...c.querySelectorAll('dd')].map(d => d.textContent),
    texte: c.classList.contains('absent') ? c.innerText.replace(/\\n+/g, ' | ') : undefined,
    puce: c.querySelector('.puce')?.textContent,
    liste: !c.querySelector('.ligne') || c.querySelector('.ligne').hidden ? null : (c.querySelector('select').disabled ? 'disabled' : 'enabled') + ' / Choose ' + (c.querySelector('.ligne button').hidden ? 'hidden' : c.querySelector('.ligne button').disabled ? 'disabled' : 'enabled') + ' / ' + c.querySelector('select').title,
    aide: c.querySelector('.modele .doux')?.textContent,
    cmds: [...c.querySelectorAll('.cmd')].map(b => b.textContent + ' {' + b.getAttribute('aria-label') + '}' + (b.getAttribute('aria-pressed') === null ? '' : ' pressed=' + b.getAttribute('aria-pressed')) + (b.getAttribute('aria-disabled') ? ' BLOCKED' : '') + (b.disabled ? ' [off]' : '') + ' (' + b.title + ')'),
    boutons: c.querySelectorAll('button').length}])),
  deborde: document.documentElement.scrollWidth > innerWidth})`);
const fini = async () => { await jusqua("!occupe && document.querySelectorAll('.attente').length === 0", "action finie"); await pause(350); };
const toasts = () => js("[...document.querySelectorAll('.toast')].map(t => t.textContent)");
const dernierToast = async () => (await toasts()).pop();
const poster = corps => js(`await fetch('/api/action', {method:'POST', headers:{'Content-Type':'application/json'}, body:${JSON.stringify(JSON.stringify(corps))}}).then(async r => [r.status, await r.json()])`);
const rafraichir = async () => { await js("await rafraichir()"); await pause(150); };

const rapport = { verifs: {} };
const verifier = (nom, ok, detail) => { rapport.verifs[nom] = ok ? "ok" : { ECHEC: detail }; };
const egal = (a, b) => JSON.stringify(a) === JSON.stringify(b);

for (const d of ["Runtime", "Page", "Log", "Network"]) await cdp(d + ".enable");
await cdp("Network.setCacheDisabled", { cacheDisabled: true });
await banc("/__remise");

// 1. Desktop width, starting state
await ecran(1280, 900, false);
await ouvrir(4);
rapport.depart = await lire();
verifier("four cards, in catalogue order", egal(Object.keys(rapport.depart.canaux), ["Speech to text", "Text to speech", "Translation", "Chat"]), Object.keys(rapport.depart.canaux));
verifier("static unit shown on demand", rapport.depart.canaux.Chat.faits[1] === "on demand" && rapport.depart.canaux.Translation.faits[1] === "at boot", rapport.depart.canaux.Chat.faits);
verifier("no boot buttons left", Object.values(rapport.depart.canaux).every(c => c.cmds.length === 5 && !c.cmds.some(t => /at boot/i.test(t.split(" {")[0]))), rapport.depart.canaux.Chat.cmds);

// 2. Lock, by real clicks
await clic(cmd("stt", "verrou")); await fini();
let a = await banc("/__actions"), e = await lire();
rapport.verrou = { recues: a.passerelle, ctl: a.ctl, toast: await dernierToast(), carte: e.canaux["Speech to text"], legende: e.legende };
verifier("lock sends PUT locked:true", egal(a.passerelle, [["PUT", "/moawee/v1/channels/stt", { locked: true }]]) && a.ctl.length === 0, a);
verifier("locked card shows it", e.canaux["Speech to text"].badges.includes("Locked") && e.canaux["Speech to text"].cmds[2].includes("pressed=true"), e.canaux["Speech to text"]);
verifier("legend padlock", e.legende[0].includes("[locked]") && !e.legende[1].includes("["), e.legende);
verifier("stop blocked on a locked channel", e.canaux["Speech to text"].cmds[0].includes("BLOCKED") && e.canaux["Speech to text"].cmds[0].includes("unlock"), e.canaux["Speech to text"].cmds[0]);

// Stop on the locked channel: a click runs nothing and says why
await banc("/__vider");
await clic(cmd("stt", "marche")); await pause(400);
a = await banc("/__actions");
rapport.stopBloque = { ctl: a.ctl, toast: await dernierToast() };
verifier("click on blocked Stop runs nothing", a.ctl.length === 0 && /locked: unlock it before stopping/.test(rapport.stopBloque.toast), rapport.stopBloque);

// Lock a channel that has a model choice: its list is blocked
await clic(cmd("tts", "verrou")); await fini();
e = await lire();
rapport.choixBloque = e.canaux["Text to speech"];
verifier("model choice blocked on a locked channel", e.canaux["Text to speech"].liste.startsWith("disabled / Choose disabled / Unlock Text to speech") && /Locked: unlock/.test(e.canaux["Text to speech"].aide), e.canaux["Text to speech"]);

// The panel itself refuses, whatever the page shows
await banc("/__vider");
rapport.refusPanneau = [];
for (const corps of [{ service: "transcription", action: "off" }, { canal: "stt", action: "off" }, { service: "transcription", action: "desactiver" },
  { canal: "tts", modele: "piper", voix: "pierre" }, { service: "voix", choisir: "pierre" }, { canal: "tts", modele: "kokoro" }])
  rapport.refusPanneau.push([JSON.stringify(corps), ...(await poster(corps))]);
a = await banc("/__actions");
verifier("panel refuses stop and model choice on locked channels", a.ctl.length === 0 && rapport.refusPanneau.every(r => r[1] === 200 && r[2].ok === false && /is locked: unlock it before/.test(r[2].sortie)), rapport.refusPanneau);
// Restart stays allowed
await clic(cmd("stt", "relance")); await fini();
a = await banc("/__actions");
verifier("restart allowed on a locked channel", egal(a.ctl, [["transcriptionctl", "redemarrer"]]), a.ctl);

// 3. Unload all leaves the locked ones
await banc("/__vider");
await clic("#decharger"); await fini();
a = await banc("/__actions"); e = await lire();
rapport.dechargerTout = { ctl: a.ctl, toast: await dernierToast(), etats: Object.entries(e.canaux).map(([t, c]) => [t, c.etat]) };
verifier("unload all skips locked channels", egal(a.ctl, [["plamoctl", "off"], ["chatctl", "off"]]) && /Left loaded, locked: Text to speech, Speech to text/.test(rapport.dechargerTout.toast), rapport.dechargerTout);
await clic("#charger"); await fini();

// 4. Unlock
await banc("/__vider");
await clic(cmd("tts", "verrou")); await fini();
a = await banc("/__actions"); e = await lire();
verifier("unlock sends PUT locked:false", egal(a.passerelle, [["PUT", "/moawee/v1/channels/tts", { locked: false }]]) && !e.canaux["Text to speech"].badges.length && e.canaux["Text to speech"].liste.startsWith("enabled"), [a.passerelle, e.canaux["Text to speech"]]);

// 5. Keep warm
await banc("/__vider");
await clic(cmd("translation", "arme")); await fini();     // enabled at boot already: the gateway only
await clic(cmd("tts", "arme")); await fini();             // not started at boot: its start at boot too
await clic(cmd("llm", "arme")); await fini();             // static unit: the gateway alone
a = await banc("/__actions"); e = await lire();
rapport.arme = { recues: a.passerelle, ctl: a.ctl, toasts: await toasts(), cartes: Object.entries(e.canaux).map(([t, c]) => [t, c.badges, c.faits[1], c.cmds[3]]) };
verifier("warm on sends PUT warm:true", egal(a.passerelle, [["PUT", "/moawee/v1/channels/translation", { warm: true }], ["PUT", "/moawee/v1/channels/tts", { warm: true }], ["PUT", "/moawee/v1/channels/llm", { warm: true }]]), a.passerelle);
verifier("warm on enables at boot only where needed and possible", egal(a.ctl, [["voixctl", "demarrage", "oui"]]), a.ctl);
verifier("warm cards show it", ["Translation", "Text to speech", "Chat"].every(t => e.canaux[t].badges.includes("Kept warm") && e.canaux[t].cmds[3].includes("pressed=true")) && e.canaux["Text to speech"].faits[1] === "at boot" && e.canaux.Chat.faits[1] === "on demand", rapport.arme.cartes);
await banc("/__vider");
await clic(cmd("llm", "arme")); await fini();              // static: off without a command, without a question
const avant = dialogues.length;
await clic(cmd("tts", "arme")); await fini();              // its start at boot too, and it keeps running
a = await banc("/__actions"); e = await lire();
rapport.armeOff = { recues: a.passerelle, ctl: a.ctl, question: dialogues.slice(avant), carte: e.canaux["Text to speech"] };
verifier("warm off sends PUT warm:false, stops the start at boot, not the service", egal(a.passerelle, [["PUT", "/moawee/v1/channels/llm", { warm: false }], ["PUT", "/moawee/v1/channels/tts", { warm: false }]]) && egal(a.ctl, [["voixctl", "demarrage", "non"]]) && dialogues.length === avant && e.canaux["Text to speech"].etat === "running" && e.canaux["Text to speech"].faits[1] === "on demand", rapport.armeOff);
// Warm on while the service is stopped and the gateway leaves it so: the panel does not start it
await clic(cmd("tts", "marche")); await fini();
await banc("/__vider");
await clic(cmd("tts", "arme")); await fini();
a = await banc("/__actions"); e = await lire();
rapport.armeSansCharger = { recues: a.passerelle, ctl: a.ctl, toast: await dernierToast(), carte: [e.canaux["Text to speech"].etat, e.canaux["Text to speech"].badges, e.canaux["Text to speech"].faits[1]] };
verifier("warm on does not start a service the gateway left unloaded", a.passerelle.length === 1 && egal(a.ctl, [["voixctl", "demarrage", "oui"]]) && rapport.armeSansCharger.toast === "Text to speech is kept warm." && e.canaux["Text to speech"].etat === "stopped", rapport.armeSansCharger);
await clic(cmd("tts", "arme")); await fini();              // off again
await clic(cmd("tts", "marche")); await fini();            // start it again

// Warm off on a locked channel: allowed, the service stays loaded and locked
await clic(cmd("stt", "arme")); await fini();
await banc("/__vider");
await clic(cmd("stt", "arme")); await fini();
a = await banc("/__actions"); e = await lire();
rapport.armeVerrouille = { apres: a, toast: await dernierToast(), carte: e.canaux["Speech to text"] };
verifier("warm off on a locked channel leaves it running and locked", egal(a.passerelle, [["PUT", "/moawee/v1/channels/stt", { warm: false }]]) && egal(a.ctl, [["transcriptionctl", "demarrage", "non"]]) && e.canaux["Speech to text"].etat === "running" && egal(e.canaux["Speech to text"].badges, ["Locked"]), rapport.armeVerrouille);
await clic(cmd("stt", "arme")); await fini();              // warm again, for what follows

// 6. A refusal of the gateway, shown as it worded it
await banc("/__vider");
await clic(cmd("llm", "verrou")); await fini();
a = await banc("/__actions"); e = await lire();
rapport.refus = { recues: a.passerelle, toast: await dernierToast(), classe: await js("[...document.querySelectorAll('.toast')].pop().className"), carte: e.canaux.Chat.cmds[2] };
verifier("gateway refusal shown word for word", rapport.refus.toast === "lfm3-1.7b needs 1500 MB: 900 MB are free and Speech to text (450 MB) is locked. Unlock it or choose a smaller model." && rapport.refus.classe.includes("erreur") && e.canaux.Chat.cmds[2].includes("pressed=false"), rapport.refus);
// A lock accepted with a warning
await clic(cmd("translation", "verrou")); await fini();
rapport.avis = await dernierToast();
verifier("warning of the gateway shown", /Translation is locked[^\n]*\nWith Translation locked, Chat \(lfm3-1.7b, 1500 MB\) no longer fits: 1210 MB stay free\./.test(rapport.avis), rapport.avis);
// Starting the chat would stop the locked translation (Conflicts=): refused
await banc("/__vider");
await clic(cmd("llm", "marche")); await fini();
a = await banc("/__actions");
rapport.conflit = { ctl: a.ctl, toast: await dernierToast() };
verifier("start refused when it would stop a locked channel", a.ctl.length === 0 && rapport.conflit.toast === "Starting Chat would stop Translation, which is locked: unlock it first.", rapport.conflit);
// 409 lock_too_large
await clic(cmd("tts", "verrou")); await fini();
rapport.tropGrand = await dernierToast();
verifier("lock_too_large shown", /^Locking Text to speech \(350 MB\) too would leave no room/.test(rapport.tropGrand), rapport.tropGrand);

// 7. Screenshot at 1280 px: stt locked and warm, translation locked and warm, the others plain
await pause(10500);  // toasts gone
await rafraichir();
rapport.bureau = await lire();
verifier("no overflow at 1280", !rapport.bureau.deborde, null);
await capture("services-1280.png");

// 8. Phone width
await ecran(390, 844, true);
await ouvrir(4);
rapport.telephone = await lire();
verifier("no overflow at 390", !rapport.telephone.deborde, null);
verifier("same state at 390", egal(rapport.telephone.canaux["Speech to text"].badges, ["Locked", "Kept warm"]), rapport.telephone.canaux["Speech to text"]);
// Real clicks at this width too: unlock the translation, then lock it again
await banc("/__vider");
await clic(cmd("translation", "verrou")); await fini();
await clic(cmd("translation", "verrou")); await fini();
a = await banc("/__actions");
verifier("lock and unlock at 390", egal(a.passerelle, [["PUT", "/moawee/v1/channels/translation", { locked: false }], ["PUT", "/moawee/v1/channels/translation", { locked: true }]]), a.passerelle);
await pause(10500);
await capture("services-390.png");

// 9. A fifth channel in a temporary catalogue
await ecran(1280, 900, false);
await banc("/__catalogue?cinq");
await ouvrir(5);
e = await lire();
rapport.cinq = { titres: Object.keys(e.canaux), image: e.canaux["Image generation"], legende: e.legende, haut: e.haut };
verifier("fifth channel has its card, not set up, no control", e.canaux["Image generation"].absent && e.canaux["Image generation"].boutons === 0 && /Not set up on this machine/.test(e.canaux["Image generation"].texte) && /Tiny Diffusion · 1,900 MB/.test(e.canaux["Image generation"].texte) && e.legende.length === 6, rapport.cinq);
await capture("services-fifth-channel.png");
// The same channel once the machine has its command: a card like the others, without a reload
await banc("/__imagectl?1");
await rafraichir();
await jusqua("document.querySelectorAll('.canal:nth-child(5) .cmd').length === 5", "carte image refaite");
await banc("/__vider");
await clic(cmd("image", "marche")); await fini();
a = await banc("/__actions"); e = await lire();
rapport.cinqServi = { image: e.canaux["Image generation"], ctl: a.ctl, legende: e.legende, haut: e.haut };
verifier("fifth channel served: controls, legend row, start works", egal(a.ctl, [["imagectl", "on"]]) && e.canaux["Image generation"].etat === "running" && e.legende.length === 7 && e.haut[1].endsWith("of 5 running"), rapport.cinqServi);
await banc("/__imagectl?0");
await banc("/__catalogue?vrai");
await rafraichir();
verifier("back to four cards without a reload", (await js("document.querySelectorAll('.canal').length")) === 4, null);

// 10. An older gateway (no /v1/capabilities), then no gateway at all
await banc("/__passerelle?ancienne");
await ouvrir(4);
e = await lire();
rapport.ancienne = { etat: await js("[dernier.etats, dernier.passerelle]"), carte: e.canaux.Translation };
verifier("old gateway: lock and warm disabled with the tooltip", Object.values(e.canaux).every(c => c.cmds[2].includes("BLOCKED") && c.cmds[2].includes("(Needs a newer gateway)") && c.cmds[3].includes("(Needs a newer gateway)") && !c.cmds[0].includes("BLOCKED") && !c.badges.length), e.canaux.Translation.cmds);
await banc("/__vider");
await clic(cmd("translation", "verrou")); await pause(300);
await clic(cmd("translation", "arme")); await pause(300);
await clic(cmd("translation", "marche")); await fini();     // stop: nothing is known to be locked
await clic(cmd("translation", "marche")); await fini();     // start
await clic(cmd("stt", "relance")); await fini();
await js(`(() => { const s = document.querySelector('${carte("llm")} select'); s.value = 'qwen3.5-2b'; s.dispatchEvent(new Event('change', {bubbles:true})); })()`);
await clic(`${carte("llm")} .ligne button`); await fini();
await clic("#decharger"); await fini();
await clic("#charger"); await fini();
a = await banc("/__actions");
rapport.ancienne.actions = a;
rapport.ancienne.direct = await poster({ canal: "llm", verrou: true });
verifier("old gateway: nothing sent to it, everything else works", a.passerelle.length === 0 && egal(a.ctl, [["plamoctl", "off"], ["plamoctl", "on"], ["transcriptionctl", "redemarrer"], ["chatctl", "choisir", "qwen3.5-2b"],
  ["voixctl", "off"], ["plamoctl", "off"], ["chatctl", "off"], ["transcriptionctl", "off"], ["voixctl", "on"], ["plamoctl", "on"], ["transcriptionctl", "on"]]) && rapport.ancienne.direct[1].ok === false, a);
await banc("/__passerelle?sans-champs");
await rafraichir();
verifier("gateway without the fields counts as old", egal(await js("[dernier.etats, dernier.passerelle]"), [false, "ancienne"]), null);
await banc("/__passerelle?arret");
const t0 = Date.now();
await rafraichir();
e = await lire();
rapport.arret = { etat: await js("[dernier.etats, dernier.passerelle]"), ms: Date.now() - t0, cmds: e.canaux.Translation.cmds, direct: await poster({ canal: "stt", arme: true }) };
verifier("no gateway: controls disabled, said so", egal(rapport.arret.etat, [false, "absente"]) && e.canaux.Translation.cmds[2].includes("(The gateway is not answering)") && rapport.arret.direct[1].ok === false, rapport.arret);
await banc("/__vider");
await clic(cmd("tts", "marche")); await fini();
await clic(cmd("tts", "marche")); await fini();
a = await banc("/__actions");
verifier("no gateway: start and stop still work", egal(a.ctl, [["voixctl", "off"], ["voixctl", "on"]]), a.ctl);
await banc("/__passerelle?ok");

// 11. Without the catalogue: the four channels, the note, no model choice
await banc("/__catalogue?absent");
await ouvrir(4);
e = await lire();
rapport.sansCatalogue = { note: e.note, titres: Object.keys(e.canaux), cmds: e.canaux.Chat.cmds.length };
verifier("without the catalogue: four cards and the note", e.note && egal(Object.keys(e.canaux), ["Speech to text", "Text to speech", "Translation", "Chat"]) && e.canaux.Chat.cmds.length === 5, rapport.sansCatalogue);
await banc("/__catalogue?vrai");

// 12. The request shapes of before, as the desktop app sends them
await banc("/__remise");
rapport.ancien = [];
for (const corps of [{ service: "voix", choisir: "siwis" }, { service: "chat", action: "redemarrer" }, { service: "tout", action: "off" },
  { service: "tout", action: "on" }, { canal: "llm", modele: "lfm3-1.7b" }, { canal: "tts", modele: "piper" }, { canal: "tts", modele: "kokoro" },
  { canal: "tts", modele: "piper", voix: "jessica" }, { service: "plamo", action: "desactiver" }, { service: "plamo", action: "activer" },
  { service: "chat", action: "activer" }, { canal: "translation", action: "redemarrer" },
  { canal: "llm", modele: "gemma-4-e2b" }, { canal: "tts", modele: "piper", voix: "tom" }, { canal: "tts", modele: "piper", voix: "en-us" },
  { canal: "stt", modele: "cohere-transcribe-2.0-nano" }, { canal: "llm", modele: "piper" }, { canal: "radio", modele: "x" },
  { canal: "radio", verrou: true }, { canal: "llm", verrou: "yes" }, { canal: "image", action: "on" },
  { canal: ["llm"], modele: "x" }, { service: "inconnu", action: "on" }, ["pas", "un", "objet"]])
  rapport.ancien.push([JSON.stringify(corps), ...(await poster(corps))]);
rapport.ancienCommandes = (await banc("/__actions")).ctl;
await banc("/__remise");

// The refusals asked for on purpose in step 12 each log one "400" line: counted apart.
const voulues = x => x.includes("status of 400") && x.includes("/api/action");
rapport.refusVoulus = erreurs.filter(voulues).length;
rapport.erreursConsole = erreurs.filter(x => !voulues(x));
rapport.dialogues = dialogues;
verifier("no console error", rapport.erreursConsole.length === 0, rapport.erreursConsole);
writeFileSync(`${ICI}/services.json`, JSON.stringify(rapport, null, 1));
const rates = Object.entries(rapport.verifs).filter(([, v]) => v !== "ok");
for (const [nom, v] of rates) console.log("FAILED:", nom, JSON.stringify(v));
console.log(`${Object.keys(rapport.verifs).length - rates.length} ok of ${Object.keys(rapport.verifs).length}`);
process.exitCode = rates.length ? 1 : 0;
await cdp("Target.closeTarget", { targetId: cible.id }).catch(() => {});
ws.close();
