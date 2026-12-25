// The real panel on this Windows PC (started by run.py)
// against the fake gateway (gateway.py), driven in headless Edge with real clicks and typing,
// at 1280 px then at 390 px.
import { writeFileSync, readFileSync } from "node:fs";
import { ouvrirOnglet } from "./browser.mjs";
const BASE = `http://127.0.0.1:${process.env.BENCH_PANEL}`, FAUSSE = `http://127.0.0.1:${process.env.BENCH_GATEWAY}`;
const ICI = process.env.MOAWEE_BENCH, IMAGES = ICI;
const CLE = "not-a-real-key-4711";
const o = await ouvrirOnglet();
const { js, clic, pause, jusqua, taper, capture, ecran, cdp } = o;
const fausse = async chemin => (await fetch(FAUSSE + chemin)).json();
const rapport = { verifs: {} };
const verifier = (nom, ok, detail) => { rapport.verifs[nom] = ok ? "ok" : { FAILED: detail }; if (!ok) console.log("FAILED:", nom, JSON.stringify(detail)); };
const egal = (a, b) => JSON.stringify(a) === JSON.stringify(b);

const ouvrir = async () => {
  await cdp("Page.navigate", { url: BASE + "/" });
  await jusqua("typeof dernier !== 'undefined' && dernier !== null && liaisons !== null", "page loaded");
  await pause(300);
};
const fini = async () => { await jusqua("!occupe && document.querySelectorAll('.attente').length === 0", "action over"); await pause(450); };
const rafraichir = async () => { await js("await Promise.all([rafraichir(), rafraichirConnexions()])"); await pause(200); };
const toasts = () => js("[...document.querySelectorAll('.toast')].map(t => t.textContent)");
const dernierToast = async () => (await toasts()).pop();
const sansToasts = () => js("document.querySelectorAll('.toast').forEach(t => t.remove())");
const ecrire = async (selecteur, texte) => {   // real click in the field, select all, real typing
  await clic(selecteur);
  await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "a", code: "KeyA", windowsVirtualKeyCode: 65, modifiers: 2 });
  await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "a", code: "KeyA", windowsVirtualKeyCode: 65, modifiers: 2 });
  await taper(texte);
};
// A native list cannot be clicked open in a headless page: its value is set, with the event a choice sends.
const choisirDans = (selecteur, valeur) => js(`(() => { const s = document.querySelector(${JSON.stringify(selecteur)});
  s.value = ${JSON.stringify(valeur)}; s.dispatchEvent(new Event('change', {bubbles:true})); return s.value; })()`);
const poster0 = corps => js(`await fetch('/api/action', {method:'POST', headers:{'Content-Type':'application/json'}, body:${JSON.stringify(JSON.stringify(corps))}}).then(async r => [r.status, await r.json()])`);
const k = id => `.connexion[data-id="${id}"]`;
const outil = (quoi, id) => `[data-cle="${quoi}:${id}"]`;
const lire = () => js(`({
  haut: [$('libre').textContent, $('charges').textContent, $('tout').hidden],
  tuiles: [...document.querySelectorAll('.tuile')].filter(t => !t.hidden).map(t => t.innerText.replace(/\\n+/g, ' | ')),
  memoire: [$('memlibre').textContent, $('memdet').textContent],
  legende: [...document.querySelectorAll('#legende li')].map(l => l.innerText.replace(/\\n/g, ' ')),
  canaux: Object.fromEntries([...document.querySelectorAll('.canal')].map(c => [c.querySelector('h3').textContent, {
    etat: c.querySelector('.etat').textContent, classes: c.className.replace('carte canal', '').trim(),
    puce: c.querySelector('.puce')?.textContent, via: c.querySelector('.via') && !c.querySelector('.via').hidden ? c.querySelector('.via').textContent : null,
    liste: !c.querySelector('select') || c.querySelector('.ligne').hidden ? null
      : [...c.querySelector('select').children].map(n => n.tagName === 'OPTGROUP' ? '[' + n.label + '] ' + [...n.children].map(x => x.textContent).join(' / ') : n.textContent),
    valeur: c.querySelector('select')?.value, choisir: c.querySelector('.ligne button') ? (c.querySelector('.ligne button').disabled ? 'disabled' : 'enabled') : null,
    aide: c.querySelector('.modele .doux')?.textContent, cmds: c.querySelectorAll('.cmd').length, boutons: c.querySelectorAll('button').length}])),
  bloc: {note: $('sansconnexions').hidden ? null : $('sansconnexions').textContent, resume: $('relies').textContent,
    ajouter: $('ajouter').disabled ? 'disabled' : 'enabled', vide: document.querySelector('.sansrien')?.innerText.replace(/\\n+/g, ' | ') ?? null},
  connexions: Object.fromEntries([...document.querySelectorAll('.connexion')].map(c => [c.dataset.id, {
    nom: c.querySelector('h3').textContent, pilules: [...c.querySelectorAll('header .moteur')].map(p => p.textContent),
    etat: c.querySelector('.etat').textContent, classes: c.className.replace('carte connexion', '').trim(),
    faits: Object.fromEntries([...c.querySelectorAll('.faits div')].map(d => [d.querySelector('dt').textContent, d.querySelector('dd').textContent])),
    alerte: c.querySelector('.alerte')?.textContent ?? null, essai: c.querySelector('.essai')?.innerText.replace(/\\n+/g, ' | ') ?? null,
    modeles: [...c.querySelectorAll('.modeles-k li')].map(l => l.querySelector('.nom').firstChild.textContent + ' -> ' + (l.querySelector('select').value || l.querySelector('select').selectedOptions[0]?.textContent) +
      (l.classList.contains('cache') ? ' (hidden)' : '') + (l.querySelector('.puce') ? ' [' + l.querySelector('.puce').textContent + ']' : ''))}])),
  deborde: document.documentElement.scrollWidth > innerWidth})`);
const fiche = () => js(`({ouverte: $('fiche').open, titre: $('f-titre').textContent, nom: $('f-nom').value, adresse: $('f-adresse').value,
  cle: $('f-cle').value, cleType: $('f-cle').type, cleIndice: $('f-cle').placeholder, canaux: [...document.querySelectorAll('#f-canaux input')].map(i => i.value + (i.checked ? '*' : '')),
  genre: document.querySelector('#f-genres .option').innerText.replace(/\\n+/g, ': '), erreur: $('f-erreur').hidden ? null : $('f-erreur').textContent,
  distante: $('f-distante-l').hidden ? null : $('f-distante').checked, oublier: $('f-sanscle-l').hidden ? null : $('f-sanscle').checked,
  valider: $('f-valider').textContent, large: $('fiche').getBoundingClientRect().width, deborde: $('fiche').scrollWidth > $('fiche').clientWidth})`);
// Everything the panel has said that could carry a key.
const fuite = async () => {
  const textes = await js(`await Promise.all(['/api/connexions', '/api/etat'].map(u => fetch(u).then(r => r.text())))`);
  const journaux = ["panel.log"].map(f => { try { return readFileSync(`${ICI}/${f}`, "utf8"); } catch { return ""; } });
  return [...textes, ...journaux, await js("document.documentElement.outerHTML")].some(t => t.includes(CLE));
};

await fausse("/__remise");
await new Promise(r => setTimeout(r, 3500));  // the panel keeps what a gateway said for 3 s: let it forget the last run

// ============================================================ 1280 px
await ecran(1280, 900, false);
await ouvrir();
let e = rapport.depart = await lire();
verifier("windows: memory read, only the processor and uptime tiles", /^\d[\d,]* MB free$/.test(e.haut[0]) && Number(e.memoire[0].replace(/,/g, "")) > 1000 &&
  e.tuiles.length === 2 && /^Processor \| \d+ \| cores$/.test(e.tuiles[0]) && /^Uptime \| .+ \| since /.test(e.tuiles[1]), e);
verifier("windows: no zero for swap, temperature, load", !JSON.stringify(e.tuiles).match(/Swap|Temperature|Load/) && egal(e.legende.map(l => l.replace(/[\d,]+ MB/, "N")), ["Rest of the system N", "Free N"]), e.tuiles);
verifier("windows: no load/unload buttons, no running count", e.haut[2] === true && e.haut[1] === "", e.haut);
verifier("windows: the four channels, none set up, no control", egal(Object.keys(e.canaux), ["Speech to text", "Text to speech", "Translation", "Chat"]) &&
  Object.values(e.canaux).every(c => c.etat === "not set up" && c.classes === "absent" && c.boutons === 0), e.canaux);
verifier("empty block invites to add", e.bloc.note === null && /No connection yet/.test(e.bloc.vide) && e.bloc.ajouter === "enabled", e.bloc);
await capture(`${IMAGES}/panneau-windows-1280-vide.png`);

// --- add LM Studio: the preset, a key, the two text channels
await clic("#ajouter");
await jusqua("$('fiche').open");
let f = rapport.ficheVide = await fiche();
verifier("form: kind described, key masked, text channels ticked", f.titre === "Add a connection" && f.genre === "OpenAI-compatible: LM Studio, Ollama, llama.cpp, another MoaWee" &&
  f.cleType === "password" && egal(f.canaux, ["stt", "tts", "translation*", "llm*"]) && f.distante === null && f.oublier === null, f);
await clic("js:[...document.querySelectorAll('#f-adresses button')].find(b => b.textContent === 'LM Studio')");
f = await fiche();
verifier("preset fills LM Studio's address and name", f.adresse === "http://127.0.0.1:1234/v1" && f.nom === "LM Studio", f);
await ecrire("#f-cle", CLE);
await clic("#f-valider"); await fini();
e = await lire();
let recu = await fausse("/__recues");
rapport.ajout = { toast: await dernierToast(), carte: e.connexions.lmstudio, recues: recu.recues.map(r => [r[0], r[1], { ...r[2], key: r[2]?.key ? "(the key)" : undefined }]) };
verifier("add: sent to the gateway with id, key and channels", egal(recu.recues[0], ["POST", "/moawee/v1/connections", { id: "lmstudio", name: "LM Studio", kind: "openai", address: "http://127.0.0.1:1234/v1", channels: ["translation", "llm"], key: CLE }]), recu.recues);
verifier("add: said so, form closed", /^LM Studio is connected: 3 models found\.$/.test(rapport.ajout.toast) && !(await fiche()).ouverte, rapport.ajout.toast);
verifier("add: card with name, kind, address, answer time, models, channels, key stored", e.connexions.lmstudio.nom === "LM Studio" && egal(e.connexions.lmstudio.pilules, ["OpenAI-compatible"]) &&
  /^answers in \d+ ms$/.test(e.connexions.lmstudio.etat) && e.connexions.lmstudio.classes === "repond" &&
  egal(e.connexions.lmstudio.faits, { Address: "http://127.0.0.1:1234/v1", Channels: "Translation, Chat", Models: "3", Key: "stored" }) &&
  egal(e.connexions.lmstudio.modeles, ["gemma-4-e4b -> llm [in use: Chat]", "qwen3.5-9b-instruct -> llm", "plamo-3-translate-1b -> translation [in use: Translation]"]) && e.bloc.resume === "1 connection · 3 models", e.connexions.lmstudio);
verifier("add: the key is nowhere in what the panel says, shows or logs", !(await fuite()) && (await fiche()).cle === "", null);
verifier("channels: Chat and Translation are now served by the connected models, without engine controls", e.canaux.Chat.classes === "relie" && e.canaux.Chat.etat === "connected" && e.canaux.Chat.cmds === 0 &&
  e.canaux.Chat.puce === "gemma-4-e4b" && e.canaux.Chat.via === "LM Studio" && egal(e.canaux.Chat.liste, ["[LM Studio · served by another program] gemma-4-e4b / qwen3.5-9b-instruct"]) &&
  e.canaux.Translation.puce === "plamo-3-translate-1b" && e.canaux.Translation.via === "LM Studio" && e.canaux.Translation.liste === null &&
  e.canaux.Translation.aide === "Served by LM Studio, another program: its memory is not MoaWee's." && e.canaux["Speech to text"].classes === "absent" && e.haut[1] === "2 served through a connection", e.canaux);

// --- test it
await sansToasts();
await clic(outil("test", "lmstudio")); await fini();
e = await lire();
rapport.essai = { toast: await dernierToast(), ligne: e.connexions.lmstudio.essai };
verifier("test: answer time and models found", /^LM Studio answered in \d+ ms: 3 models found\.$/.test(rapport.essai.toast) &&
  /^Test at \d\d:\d\d:\d\d: LM Studio answered in \d+ ms: 3 models found\. \| gemma-4-e4b, qwen3.5-9b-instruct, plamo-3-translate-1b$/.test(rapport.essai.ligne), rapport.essai);

// --- a refusal, word for word: an address outside the home network
const PAS_LOCALE = "http://203.0.113.9:1234/v1 is neither this machine nor an address of the home network: what is said and written would leave the home. Create the connection with \"remote\": true to use it all the same.";
await clic("#ajouter"); await jusqua("$('fiche').open");
await ecrire("#f-nom", "Far away");
await ecrire("#f-adresse", "203.0.113.9:1234/v1");      // without http://: the page adds it
await clic("js:document.querySelector('#f-canaux input[value=translation]')");  // untick Translation
await clic("#f-valider"); await fini();
f = rapport.refusLocal = await fiche();
verifier("refusal connection_not_local shown in the gateway's words, form kept", f.ouverte && f.erreur === PAS_LOCALE && f.adresse === "http://203.0.113.9:1234/v1" && f.nom === "Far away" && f.distante === false, f);
await capture(`${IMAGES}/panneau-windows-1280-refus.png`, false);
await clic("#f-distante"); await clic("#f-valider"); await fini();
e = await lire(); recu = await fausse("/__recues");
verifier("insisting sends remote:true, and the card says the address is outside", !(await fiche()).ouverte && recu.recues.at(-1)[2].remote === true && egal(recu.recues.at(-1)[2].channels, ["llm"]) &&
  egal(e.connexions.faraway.pilules, ["OpenAI-compatible", "outside the home network"]) && e.connexions.faraway.faits.Key === "none", [recu.recues.at(-1), e.connexions.faraway]);

// --- a program that does not answer: added, said so; its test gives the gateway's reason
const MUET = "Old Ollama does not answer at http://127.0.0.1:9999/v1: is the program running, with its local server switched on?";
await clic("#ajouter"); await jusqua("$('fiche').open");
await ecrire("#f-nom", "Old Ollama"); await ecrire("#f-adresse", "http://127.0.0.1:9999/v1");
await clic("#f-valider"); await fini();
e = await lire();
rapport.muet = { toast: await dernierToast(), carte: e.connexions.oldollama };
verifier("a silent program: card in amber with the gateway's reason", rapport.muet.toast === "Old Ollama is added, but it does not answer: " + MUET && e.connexions.oldollama.etat === "not answering" &&
  e.connexions.oldollama.classes === "muet" && e.connexions.oldollama.alerte === MUET && e.connexions.oldollama.faits.Models === "0", rapport.muet);
await sansToasts();
await clic(outil("test", "oldollama")); await fini();
e = await lire();
rapport.muet.essai = [await dernierToast(), await js("[...document.querySelectorAll('.toast')].pop().className"), e.connexions.oldollama.essai];
verifier("refusal connection_unreachable shown word for word", rapport.muet.essai[0] === MUET && rapport.muet.essai[1].includes("erreur") && rapport.muet.essai[2].endsWith(MUET), rapport.muet.essai);

// --- edit it: another name and address, the key untouched
await clic(outil("edit", "oldollama")); await jusqua("$('fiche').open");
f = await fiche();
verifier("edit form: filled, no key shown", f.titre === "Edit Old Ollama" && f.nom === "Old Ollama" && f.adresse === "http://127.0.0.1:9999/v1" && f.cle === "" && f.valider === "Save" && egal(f.canaux, ["stt", "tts", "translation*", "llm*"]), f);
await ecrire("#f-nom", "Ollama");
await clic("js:[...document.querySelectorAll('#f-adresses button')].find(b => b.textContent === 'Ollama')");
await clic("#f-valider"); await fini();
e = await lire(); recu = await fausse("/__recues");
rapport.edition = { toast: await dernierToast(), recue: recu.recues.at(-1), carte: e.connexions.oldollama };
verifier("edit: the whole connection sent, without a key", egal(recu.recues.at(-1), ["PUT", "/moawee/v1/connections/oldollama", { name: "Ollama", kind: "openai", address: "http://127.0.0.1:11434/v1", channels: ["translation", "llm"], remote: false, models: {} }]), recu.recues.at(-1));
verifier("edit: card follows, now answering", rapport.edition.toast === "Ollama is saved: 2 models found." && e.connexions.oldollama.nom === "Ollama" && e.connexions.oldollama.classes === "repond" &&
  egal(e.connexions.oldollama.modeles, ["llama4:8b -> llm", "translategemma:4b -> translation"]) && e.connexions.oldollama.essai === null, rapport.edition);
// The stored key of LM Studio: kept when the form is saved untouched, forgotten on demand
await clic(outil("edit", "lmstudio")); await jusqua("$('fiche').open");
f = await fiche();
verifier("edit form of a connection with a key: says one is stored, never shows it", f.cle === "" && /A key is stored/.test(f.cleIndice) && f.oublier === false, f);
await clic("#f-valider"); await fini();
recu = await fausse("/__recues");
verifier("saving untouched keeps the key", !("key" in recu.recues.at(-1)[2]) && recu.connexions.find(c => c.id === "lmstudio").key === CLE, recu.recues.at(-1));
await clic(outil("edit", "lmstudio")); await jusqua("$('fiche').open");
await clic("#f-sanscle"); await clic("#f-valider"); await fini();
e = await lire(); recu = await fausse("/__recues");
verifier("forgetting the key sends an empty one", recu.recues.at(-1)[2].key === "" && e.connexions.lmstudio.faits.Key === "none", recu.recues.at(-1));

// --- a connected model becomes a channel's active model, and back
const CHAT = "#canaux .canal:nth-child(4)", TRAD = "#canaux .canal:nth-child(3)";
await sansToasts();
await choisirDans(`${CHAT} select`, "@lmstudio/qwen3.5-9b-instruct");
verifier("a choice not made yet enables Choose", (await lire()).canaux.Chat.choisir === "enabled", null);
await clic(`${CHAT} .ligne button`); await fini();
e = await lire(); recu = await fausse("/__recues");
rapport.choix = { toast: await dernierToast(), recue: recu.recues.at(-1), carte: e.canaux.Chat, haut: e.haut, connexion: e.connexions.lmstudio.modeles };
verifier("choosing a connected model: PUT /channels/llm {model}", egal(recu.recues.at(-1), ["PUT", "/moawee/v1/channels/llm", { model: "lmstudio/qwen3.5-9b-instruct" }]) && egal(recu.actifs, { llm: "lmstudio/qwen3.5-9b-instruct" }), recu);
verifier("the card says the channel is served by another program", rapport.choix.toast === "Chat now uses qwen3.5-9b-instruct, served by LM Studio." && e.canaux.Chat.etat === "connected" && e.canaux.Chat.classes === "relie" &&
  e.canaux.Chat.puce === "qwen3.5-9b-instruct" && e.canaux.Chat.via === "LM Studio" && e.canaux.Chat.valeur === "@lmstudio/qwen3.5-9b-instruct" && e.canaux.Chat.choisir === "disabled" &&
  e.canaux.Chat.aide === "Served by LM Studio, another program: its memory is not MoaWee's." && e.haut[1] === "2 served through a connection" &&
  e.connexions.lmstudio.modeles[1] === "qwen3.5-9b-instruct -> llm [in use: Chat]", rapport.choix);
// Going back: this PC has no model of its own to choose, so the page offers none; the panel's API
// still relays it (model: null), and the gateway falls back on the first model its connections give.
rapport.retour = { direct: await poster0({ canal: "llm", modele: null }) };
await rafraichir();
e = await lire(); recu = await fausse("/__recues");
rapport.retour.carte = e.canaux.Chat;
verifier("going back: PUT /channels/llm {model: null}", egal(recu.recues.at(-1), ["PUT", "/moawee/v1/channels/llm", { model: null }]) &&
  egal(rapport.retour.direct, [200, { ok: true, sortie: "Chat no longer uses a connected model." }]) && e.canaux.Chat.puce === "gemma-4-e4b" && egal(recu.actifs, {}), rapport.retour);
await choisirDans(`${CHAT} select`, "@lmstudio/qwen3.5-9b-instruct");
await clic(`${CHAT} .ligne button`); await fini();
// --- move a model to another channel, hide one
await sansToasts();
await choisirDans(`${k("lmstudio")} [data-cle="canal:lmstudio/qwen3.5-9b-instruct"]`, "translation"); await fini();
e = await lire(); recu = await fausse("/__recues");
rapport.deplacement = { toast: await dernierToast(), recue: recu.recues.at(-1), modeles: e.connexions.lmstudio.modeles, trad: e.canaux.Translation.liste, chat: e.canaux.Chat.liste };
verifier("moving a model: PUT with the models field", egal(recu.recues.at(-1)[2].models, { "qwen3.5-9b-instruct": { channels: ["translation"] } }) && recu.recues.at(-1)[1] === "/moawee/v1/connections/lmstudio" && !("key" in recu.recues.at(-1)[2]), recu.recues.at(-1));
verifier("moved: the model left Chat for Translation", rapport.deplacement.toast === "qwen3.5-9b-instruct now serves Translation." && e.connexions.lmstudio.modeles[1].startsWith("qwen3.5-9b-instruct -> translation") &&
  e.canaux.Translation.liste[0] === "[LM Studio · served by another program] plamo-3-translate-1b / qwen3.5-9b-instruct" && !JSON.stringify(e.canaux.Chat.liste).includes("qwen"), rapport.deplacement);
// To a channel the connection did not serve: added to its channels in the same change
await choisirDans(`${k("oldollama")} [data-cle="canal:oldollama/llama4:8b"]`, "tts"); await fini();
e = await lire(); recu = await fausse("/__recues");
verifier("moving to a channel the connection did not serve adds it", egal(recu.recues.at(-1)[2].channels, ["translation", "llm", "tts"]) && egal(recu.recues.at(-1)[2].models, { "llama4:8b": { channels: ["tts"] } }) &&
  e.connexions.oldollama.faits.Channels === "Translation, Chat, Text to speech" && e.canaux["Text to speech"].classes === "relie" && e.canaux["Text to speech"].puce === "llama4:8b" && e.canaux["Text to speech"].via === "Ollama", [recu.recues.at(-1), e.canaux["Text to speech"]]);
await choisirDans(`${k("oldollama")} [data-cle="canal:oldollama/llama4:8b"]`, "llm"); await fini();
await sansToasts();
await clic(`${k("lmstudio")} [data-cle="oeil:lmstudio/plamo-3-translate-1b"]`); await fini();
e = await lire(); recu = await fausse("/__recues");
rapport.cache = { toast: await dernierToast(), recue: recu.recues.at(-1)[2].models, carte: e.connexions.lmstudio, trad: e.canaux.Translation.liste };
verifier("hiding a model: PUT hidden, the channels no longer offer it", egal(rapport.cache.recue, { "qwen3.5-9b-instruct": { channels: ["translation"] }, "plamo-3-translate-1b": { hidden: true } }) &&
  rapport.cache.toast === "plamo-3-translate-1b is hidden: no channel offers it." && e.connexions.lmstudio.faits.Models === "2 · 1 hidden" &&
  e.connexions.lmstudio.modeles[2] === "plamo-3-translate-1b -> Hidden (hidden)" && !JSON.stringify(e.canaux.Translation.liste).includes("plamo"), rapport.cache);

// --- the 1280 px picture: two channels served through connections, three connections
await clic(outil("test", "lmstudio")); await fini();
await pause(6500); await sansToasts(); await rafraichir();
rapport.bureau = await lire();
verifier("no overflow at 1280", !rapport.bureau.deborde, null);
await capture(`${IMAGES}/panneau-windows-1280.png`);
const avantAnnuler = (await fausse("/__recues")).recues.length;
await clic("#ajouter"); await jusqua("$('fiche').open");
await clic("js:[...document.querySelectorAll('#f-adresses button')].find(b => b.textContent === 'LM Studio')");
await capture(`${IMAGES}/panneau-windows-1280-ajout.png`, false);
await clic("#f-annuler");
verifier("cancel closes the form and sends nothing", !(await fiche()).ouverte && (await fausse("/__recues")).recues.length === avantAnnuler, null);

// --- show the hidden model again, go back from the connected model
await clic(`${k("lmstudio")} [data-cle="oeil:lmstudio/plamo-3-translate-1b"]`); await fini();
e = await lire();
verifier("showing a hidden model again", (await dernierToast()) === "plamo-3-translate-1b is shown again." && e.connexions.lmstudio.faits.Models === "3" && JSON.stringify(e.canaux.Translation.liste).includes("plamo"), e.connexions.lmstudio);
// --- remove: asks first
await clic(outil("remove", "faraway")); await jusqua("$('question').open");
rapport.question = await js("[$('q-titre').textContent, $('q-texte').textContent]");
await clic("#q-non"); await pause(300);
e = await lire(); recu = await fausse("/__recues");
verifier("remove asks, and Cancel removes nothing", rapport.question[0] === "Remove Far away?" && !(await js("$('question').open")) && "faraway" in e.connexions && recu.recues.at(-1)[0] !== "DELETE", rapport.question);
await sansToasts();
await clic(outil("remove", "faraway")); await jusqua("$('question').open");
await clic("#q-oui"); await fini();
e = await lire(); recu = await fausse("/__recues");
verifier("confirmed removal: DELETE sent, card gone", egal(recu.recues.at(-1).slice(0, 2), ["DELETE", "/moawee/v1/connections/faraway"]) && !("faraway" in e.connexions) &&
  (await dernierToast()) === "Far away is removed: its models have left the channels." && e.bloc.resume === "2 connections · 5 models", [recu.recues.at(-1), e.bloc]);
// A connection whose model a channel uses: the question says so, and the channel is left without it
await clic(outil("remove", "lmstudio")); await jusqua("$('question').open");
rapport.questionPrise = await js("$('q-texte').textContent");
await clic("#q-oui"); await fini();
e = await lire();
verifier("removing a connection in use says which channels use it", / Translation, Chat use one of its models now\.$/.test(rapport.questionPrise) && !("lmstudio" in e.connexions) && e.canaux.Chat.via === "Ollama" && e.canaux.Translation.via === "Ollama", [rapport.questionPrise, e.canaux]);

// --- what the panel itself refuses or relays, whatever the page shows
const poster = (methode, chemin, corps) => js(`await fetch(${JSON.stringify(chemin)}, {method:${JSON.stringify(methode)}, ${corps === undefined ? "" : `headers:{'Content-Type':'application/json'}, body:${JSON.stringify(JSON.stringify(corps))}`}}).then(async r => [r.status, await r.json()])`);
rapport.direct = [];
for (const [m, c, corps] of [["POST", "/api/connexions", { nom: "", adresse: "x", canaux: [] }], ["POST", "/api/connexions", { nom: "A", adresse: "http://127.0.0.1:1234/v1", genre: "mcp", canaux: ["llm"] }],
  ["POST", "/api/connexions", ["no"]], ["PUT", "/api/connexions/nope", { nom: "B" }], ["DELETE", "/api/connexions/nope", undefined], ["POST", "/api/connexions/nope/test", undefined],
  ["PUT", "/api/connexions/oldollama", { modeles: { "llama4:8b": "x" } }], ["DELETE", "/api/connexions", undefined], ["POST", "/api/action", { canal: "llm", modele: "nope/model" }],
  ["POST", "/api/action", { canal: "llm", modele: "lfm3-1.7b" }], ["POST", "/api/action", { service: "chat", action: "on" }], ["POST", "/api/action", { service: "tout", action: "off" }],
  ["POST", "/api/action", { canal: "radio", modele: "a/b" }]])
  rapport.direct.push([m, c, JSON.stringify(corps), ...(await poster(m, c, corps))]);
const d = rapport.direct;
verifier("panel API: malformed requests are 400, the gateway's refusals are {ok:false} in its words", d[0][3] === 400 && d[1][3] === 400 && d[2][3] === 400 && d[6][3] === 400 && d[7][3] === 404 &&
  egal(d[3].slice(3), [200, { ok: false, sortie: "this machine has no connection « nope »", code: "connection_not_found" }]) && d[4][4].code === "connection_not_found" && d[5][4].code === "connection_not_found" &&
  egal(d[8].slice(3), [200, { ok: false, sortie: "no connected model « nope/model » serves Chat" }]) && d[9][3] === 400 && d[10][3] === 400 && egal(d[11].slice(3), [200, { ok: true, sortie: "" }]) && d[12][3] === 400, d);
const voulues = x => /status of 40[04]/.test(x) && x.includes("/api/");
rapport.refusVoulus = o.erreurs.filter(voulues).length;

// --- an older gateway: no connection routes
await fausse("/__mode?ancienne");
// Asked while the panel still holds the newer gateway's answer: the refusal names what is missing.
rapport.ancienneDirect = await poster("POST", "/api/connexions", { nom: "LM Studio", adresse: "http://127.0.0.1:1234/v1", canaux: ["llm"] });
await ouvrir();
e = rapport.ancienne = await lire();
verifier("older gateway: the block says a newer one is needed, nothing can be added", e.bloc.note === "Needs a newer gateway: this one cannot use another program's models." && e.bloc.ajouter === "disabled" &&
  Object.keys(e.connexions).length === 0 && e.bloc.vide === null, e.bloc);
await capture(`${IMAGES}/panneau-windows-1280-ancienne.png`);
rapport.ancienneDirect2 = await poster("POST", "/api/connexions", { nom: "LM Studio", adresse: "http://127.0.0.1:1234/v1", canaux: ["llm"] });
verifier("older gateway: the panel refuses to add, in a sentence", egal(rapport.ancienneDirect, [200, { ok: false, sortie: "Needs a newer gateway: this one cannot use another program's models." }]) && egal(rapport.ancienneDirect, rapport.ancienneDirect2), [rapport.ancienneDirect, rapport.ancienneDirect2]);
// --- a gateway that answers local_only (the panel is not on its machine)
await fausse("/__mode?ailleurs");
await js("await new Promise(r => setTimeout(r, 0))");
await pause(12500);   // the panel asks a gateway that refused again only after a while
await rafraichir();
e = rapport.ailleurs = await lire();
verifier("local_only shown in the gateway's words", e.bloc.note === "connections are set from the machine itself only: use its administration page" && e.bloc.ajouter === "disabled", e.bloc);
await fausse("/__mode?ok");
await pause(12500);
await rafraichir();

// ============================================================ 390 px
await ecran(390, 844, true);
await ouvrir();
e = await lire();
verifier("390: same connections, no overflow", !e.deborde && egal(Object.keys(e.connexions), ["oldollama"]) && e.bloc.note === null, e.bloc);
// add, by real clicks at this width
await clic("#ajouter"); await jusqua("$('fiche').open");
await clic("js:[...document.querySelectorAll('#f-adresses button')].find(b => b.textContent === 'LM Studio')");
f = await fiche();
verifier("390: the form fits", f.large <= 390 && !f.deborde && f.adresse === "http://127.0.0.1:1234/v1", f);
await capture(`${IMAGES}/panneau-windows-390-ajout.png`, false);
await clic("#f-valider"); await fini();
e = await lire();
verifier("390: added", "lmstudio" in e.connexions && /^answers/.test(e.connexions.lmstudio.etat), e.connexions);
// a refusal at this width
await clic("#ajouter"); await jusqua("$('fiche').open");
await ecrire("#f-nom", "Far away"); await ecrire("#f-adresse", "http://203.0.113.9:1234/v1");
await clic("#f-valider"); await fini();
f = await fiche();
verifier("390: refusal word for word, the form still fits", f.ouverte && f.erreur === PAS_LOCALE && f.large <= 390 && !f.deborde, f);
await capture(`${IMAGES}/panneau-windows-390-refus.png`, false);
await clic("#f-annuler");
// test, choose, move, edit, remove at this width
await sansToasts();
await clic(outil("test", "lmstudio")); await fini();
verifier("390: test", /^LM Studio answered in \d+ ms: 3 models found\.$/.test(await dernierToast()), await toasts());
await choisirDans(`${CHAT} select`, "@lmstudio/gemma-4-e4b");
await clic(`${CHAT} .ligne button`); await fini();
await choisirDans(`${k("lmstudio")} [data-cle="canal:lmstudio/qwen3.5-9b-instruct"]`, "translation"); await fini();
await clic(`${k("oldollama")} [data-cle="oeil:oldollama/translategemma:4b"]`); await fini();
await clic(outil("edit", "oldollama")); await jusqua("$('fiche').open");
await ecrire("#f-nom", "Ollama on the PC");
await clic("#f-valider"); await fini();
e = await lire();
verifier("390: choose, move, hide and edit by real clicks", e.canaux.Chat.etat === "connected" && e.canaux.Chat.via === "LM Studio" && e.canaux.Chat.puce === "gemma-4-e4b" && e.connexions.lmstudio.modeles[1].startsWith("qwen3.5-9b-instruct -> translation") &&
  e.connexions.oldollama.modeles[1] === "translategemma:4b -> Hidden (hidden)" && e.connexions.oldollama.nom === "Ollama on the PC" && !e.deborde, e);
await pause(6500); await sansToasts(); await rafraichir();
await capture(`${IMAGES}/panneau-windows-390.png`);
await clic(outil("remove", "oldollama")); await jusqua("$('question').open");
verifier("390: the question fits", (await js("$('question').getBoundingClientRect().width")) <= 390, null);
await clic("#q-oui"); await fini();
e = await lire();
verifier("390: removed", egal(Object.keys(e.connexions), ["lmstudio"]) && !e.deborde, Object.keys(e.connexions));

// --- a program with a kind of its own: the form follows the kind
await clic("#ajouter"); await jusqua("$('fiche').open");
const genre = nom => clic(`js:[...document.querySelectorAll('#f-genres .option')].find(o => o.textContent.startsWith('${nom}'))`);
await genre("FreeVideo");
f = await fiche();
verifier("kinds: FreeVideo says what its key is, and its channels are ticked", egal(f.canaux, ["video*", "image*"]) &&
  /agent\/token/.test(await js("$('f-cle-aide').textContent")) && f.large <= 390 && !f.deborde, f);
await genre("WanGP");
await clic("js:document.querySelector('#f-adresses button')");
f = await fiche();
verifier("kinds: WanGP's address, channels, and what to switch on first", f.adresse === "http://127.0.0.1:8000/mcp" && f.nom === "WanGP" &&
  egal(f.canaux, ["image*", "video*", "music*", "sound*"]) && /Enable MCP/.test(await js("$('f-genres').textContent")), f);
await capture(`${IMAGES}/panneau-windows-390-wangp.png`, false);
await clic("#f-valider"); await fini();
e = await lire();
recu = await fausse("/__recues");
verifier("kinds: sent with its kind", egal(recu.recues.filter(r => r[0] === "POST").at(-1), ["POST", "/moawee/v1/connections",
  { id: "wangp", name: "WanGP", kind: "wangp", address: "http://127.0.0.1:8000/mcp", channels: ["image", "video", "music", "sound"] }]), recu.recues.at(-1));
verifier("kinds: its card names the channels it adds", egal(e.connexions.wangp.pilules, ["WanGP"]) && e.connexions.wangp.faits.Channels === "Image, Video, Music, Sound" &&
  egal(e.connexions.wangp.modeles, ["gen_image -> image", "gen_video -> video", "gen_song -> music", "small_sfx -> sound"]) && !e.deborde, e.connexions.wangp);
await clic(outil("edit", "wangp")); await jusqua("$('fiche').open");
verifier("kinds: a connection keeps its own", (await js("document.querySelectorAll('#f-genres .option').length")) === 1 && (await fiche()).genre.startsWith("WanGP"), null);
await clic("#f-annuler");

verifier("the key never came back", !(await fuite()), null);
rapport.erreursConsole = o.erreurs.filter(x => !voulues(x));
verifier("no console error", rapport.erreursConsole.length === 0, rapport.erreursConsole);
writeFileSync(`${ICI}/windows.json`, JSON.stringify(rapport, null, 1));
const rates = Object.values(rapport.verifs).filter(v => v !== "ok").length;
console.log(`${Object.keys(rapport.verifs).length - rates} ok of ${Object.keys(rapport.verifs).length}`);
process.exitCode = rates ? 1 : 0;
await o.fermer();
