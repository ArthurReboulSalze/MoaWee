// Two real gateways, each with its panel: the second allows another machine to manage it, the first takes it
// with its password, sets its channels, gives it a model to serve, takes it back, removes it; then lets it in
// with a code. What is claimed is asked of the gateways and of the engines' ports.
import { writeFileSync } from "node:fs";
import { ouvrirOnglet } from "./browser.mjs";
const BENCH = process.env.MOAWEE_BENCH, FIRST = Number(process.env.BENCH_BROWSER);
const HOST = `http://127.0.0.1:${FIRST + 1}/`, PHONE = `http://127.0.0.1:${FIRST + 3}/`;
const GATEWAY = `http://127.0.0.1:${FIRST + 2}/moawee/v1`, STT_THERE = FIRST + 14 + 2, STT_HERE = FIRST + 10 + 2;
const host = await ouvrirOnglet(), phone = await ouvrirOnglet();
const report = {};
const check = (name, ok, detail) => { report[name] = ok ? "ok" : { FAILED: detail }; if (!ok) console.log("FAILED:", name, JSON.stringify(detail)); };
const answers = port => fetch(`http://127.0.0.1:${port}/health`, { signal: AbortSignal.timeout(1500) }).then(() => true, () => false);
const get = path => fetch(GATEWAY + path).then(r => r.json());
const open = async (tab, url) => { await tab.cdp("Page.navigate", { url }); await tab.jusqua("typeof machines !== 'undefined' && machines.reseau !== null && dernier !== null", "the machines are read"); };
const toast = tab => tab.js("[...document.querySelectorAll('.toast')].pop()?.textContent ?? null");
const over = async tab => { await tab.jusqua("!occupe", "change over"); await tab.js("await rafraichirMachines()"); await tab.pause(250); };
const type = async (tab, field, words) => { await tab.js(`$('${field}').value = ''; $('${field}').focus()`); await tab.taper(words); };
const shown = (tab, id) => tab.js(`!$('${id}').hidden`);
const section = tab => tab.js("$('s-machines').innerText");
// The card of a machine in the star opens its settings, unless they are open.
const see = async (tab, who) => { if (!(await tab.js(`document.querySelector("[data-noeud='${who}']").getAttribute('aria-expanded') === 'true'`))) await tab.clic(`[data-noeud='${who}']`); await tab.pause(150); };

await host.ecran(1280, 900, false); await phone.ecran(390, 844, true);
await open(host, HOST);
check("a machine alone says so, and offers both ways", /works alone/.test(await section(host)) && !(await host.js("$('volet').open")) && await shown(host, "m-ajouter") && await shown(host, "m-rejoindre"), await section(host));

// The second machine allows it, with a password of its own.
await open(phone, PHONE);
check("nobody may manage a machine that did not say so", /needs a code to manage this one/.test(await section(phone)), await section(phone));
await phone.clic("[data-cle=accueil]"); await phone.pause(200);
check("its password is asked for only with the choice that needs one", await phone.js("$('m-passe-l').hidden && document.querySelector('[name=m-accueil]:checked').value === 'off'"), null);
await phone.clic("[name=m-accueil][value=password]"); await phone.pause(100);
await type(phone, "m-passe", "eleven char"); await phone.clic("#m-valider"); await over(phone);
check("a short one is refused in the form", await phone.js("$('d-machine').open && !$('m-erreur').hidden"), await phone.js("$('m-erreur').textContent"));
await phone.capture(`${BENCH}/allow-390.png`, false);
await type(phone, "m-passe", "blue garden gate"); await phone.clic("#m-valider"); await over(phone);
check("the choice is kept and said", !(await phone.js("$('d-machine').open")) && /knows this machine's password may manage it/.test(await section(phone)), await section(phone));

// The first one finds it and takes it.
await host.clic("#m-ajouter"); await host.jusqua("$('d-code').open", "the dialog is open");
await host.jusqua("document.querySelector('#c-trouvees button')", "the machine is found");
check("it says that this page has no password", await shown(host, "c-ouverte"), null);
await host.capture(`${BENCH}/found.png`, false);
await host.clic("#c-trouvees button"); await host.pause(200);
check("its password is asked for", await host.js("$('d-machine').open && !$('d-code').open && !$('m-passe-l').hidden"), null);
await type(host, "m-passe", "red garden gate"); await host.clic("#m-valider"); await over(host);
check("a wrong one is refused in the form", (await host.js("$('d-machine').open")) && /password/i.test(await host.js("$('m-erreur').textContent")) && (await get("/nodes")).nodes.length === 0, await host.js("$('m-erreur').textContent"));
await type(host, "m-passe", "blue garden gate"); await host.clic("#m-valider"); await over(host);
check("the right one takes it", !(await host.js("$('d-machine').open")) && (await get("/nodes")).nodes.length === 1, await toast(host));
await host.jusqua("machines.reseau.machines[0]?.channels.length === 4", "its profile arrived");
const taken = await host.js("machines.reseau.machines[0].id"), of = (what, channel) => `[data-cle='${what}:${taken}:${channel}']`;
const there = channel => get("/nodes").then(n => n.nodes[0].capabilities.channels[channel]);
const channelOf = async channel => { await over(host); return there(channel); };

// Its channels, set from the first.
await see(host, taken);
await host.clic(of("regler", "stt")); await host.pause(200);
await host.clic(of("charger", "stt")); await over(host); await host.jusqua(`machines.reseau.machines[0].channels.find(c => c.id === "stt").loaded`, "loaded there");
check("a channel is loaded there", await answers(STT_THERE) && !(await answers(STT_HERE)), await toast(host));
await host.clic(of("verrouiller", "stt"));
check("locked", (await channelOf("stt")).locked === true, await toast(host));
check("and then neither unloaded nor closed", await host.js(`['charger', 'fermer'].every(q => document.querySelector("[data-cle='" + q + ":${taken}:stt']").getAttribute('aria-disabled') === 'true')`), null);
await host.clic(of("verrouiller", "stt")); await over(host);
await host.clic(of("fermer", "stt"));
let state = await channelOf("stt");
check("closed: nothing in memory, nothing served", state.off === true && !(await answers(STT_THERE)), [state, await toast(host)]);
check("no model is put on a closed channel", await host.js(`document.querySelector("[data-cle='confier:${taken}:stt']").getAttribute('aria-disabled') === 'true'`), null);
await phone.jusqua("await rafraichir(), document.querySelector('#canaux .canal .etat').textContent === 'closed'", "its own page says it");
check("the machine's own page says it", /closed/.test(await phone.js("document.querySelector('#canaux .canal .etat').textContent")), await phone.js("document.querySelector('#canaux .canal').innerText"));
await host.capture(`${BENCH}/settings.png`);
await host.clic(of("fermer", "stt")); state = await channelOf("stt");
check("open again", !state.off, state);
await host.clic(of("regler", "llm")); await host.pause(200);
await host.js(`document.querySelector("${of("modele", "llm")}").value = "qwen3.5-2b"`);
await host.pause(3500);  // the page has been read again meanwhile
check("a choice being made is not lost", (await host.js(`document.querySelector("${of("modele", "llm")}").value`)) === "qwen3.5-2b", null);
await host.clic(of("choisir", "llm")); state = await channelOf("llm");
check("its model is changed from here", state.model === "qwen3.5-2b", [state, await toast(host)]);
await host.ecran(390, 844, true); await host.pause(300);
check("no sideways scrolling with the settings open", await host.js("document.documentElement.scrollWidth <= innerWidth"), await host.js("[document.documentElement.scrollWidth, innerWidth]"));
await host.capture(`${BENCH}/settings-390.png`); await host.ecran(1280, 900, false);

// Removed, and allowed no more: from here on, with a code.
await host.clic("[data-cle^='oter:']"); await host.pause(200); await host.clic("#q-oui"); await over(host);
await phone.jusqua("await rafraichirMachines(), machines.reseau.host?.status === 'revoked'", "the machine hears it");
await phone.clic("[data-cle=accueil]"); await phone.pause(200); await phone.clic("[name=m-accueil][value=off]"); await phone.clic("#m-valider"); await over(phone);
await see(phone, "centre"); await phone.clic("[data-cle='quitter']"); await phone.pause(200); await phone.clic("#q-oui"); await over(phone);

// The page may have a password too.
await host.js("ouvrirPorte('poser')");
for (const field of ["p-nouveau", "p-encore"]) await type(host, field, "a password");
await host.clic("#p-valider"); await host.jusqua("!$('porte').open", "password set"); await over(host);
await host.clic("#m-ajouter"); await host.jusqua("$('d-code').open", "the code is shown");
await host.jusqua("$('c-trouvees').childElementCount === 0", "nothing is found any more");
check("with a password on the page, no warning; and nothing is found any more", !(await shown(host, "c-ouverte")) && await shown(host, "c-aucune"), null);
const code = await host.js("$('c-code').textContent");
check("a code is given", /^[A-Z0-9]{4}(-[A-Z0-9]{4}){2}$/.test(code), code);
await host.capture(`${BENCH}/code.png`);

await open(phone, PHONE);  // the same browser: signed in there too, the two benches share their password file
await phone.clic("#m-rejoindre"); await phone.pause(200);
await type(phone, "m-code", "AAAA-BBBB-CCCC"); await type(phone, "m-adresse", `127.0.0.1:${FIRST + 5}`); await type(phone, "m-nom", "<b>Phone</b>");
await phone.clic("#m-valider"); await over(phone);
check("a wrong code is refused in the form, which keeps what was typed", (await phone.js("$('d-machine').open && !$('m-erreur').hidden")) && /code is wrong/.test(await phone.js("$('m-erreur').textContent")) &&
  (await phone.js("$('m-nom').value")) === "<b>Phone</b>", await phone.js("$('m-erreur').textContent"));
await type(phone, "m-code", code); await phone.clic("#m-valider"); await over(phone);
check("the right one is taken", !(await phone.js("$('d-machine').open")) && /Main machine[^]*this machine/i.test(await section(phone)) && !(await shown(phone, "m-ajouter")) && !(await shown(phone, "m-rejoindre")), await section(phone));
await phone.capture(`${BENCH}/phone.png`);
await host.jusqua("!$('d-code').open", "the code closes by itself");
check("the host sees it come", /<b>Phone<\/b> has joined/.test(await toast(host)), await toast(host));
await host.jusqua("machines.reseau.machines[0]?.channels.length === 4", "its profile arrived"); await host.pause(300);
const id = await host.js("machines.reseau.machines[0].id");
check("its name is text, never markup", (await host.js(`document.querySelector("[data-noeud='${id}'] .nom").textContent`)) === "<b>Phone</b>" && (await host.js("$('etoile').querySelectorAll('.nom *').length")) === 0, null);
await host.capture(`${BENCH}/host.png`);

await see(host, id); await host.clic("[data-cle^='nommer:']"); await host.pause(200); await type(host, "m-nom", "Galaxy"); await host.clic("#m-valider"); await over(host);
check("renamed", (await host.js(`document.querySelector("[data-noeud='${id}'] .nom").textContent`)) === "Galaxy" && (await get("/nodes")).nodes[0].name === "Galaxy", await section(host));

const use = `[data-cle='confier:${id}:stt']`, back = `[data-cle='rendre:${id}:stt']`;
await host.clic(use); await host.pause(200);
check("another machine takes over unless the user says no", await host.js("$('d-machine').open && document.querySelector('[name=m-repli]:checked').value === 'oui'"), null);
await host.capture(`${BENCH}/assign.png`);
await host.clic("#m-valider"); await over(host);
let placed = (await get("/placement")).assigned;
check("the model is served there, and in memory", placed.length === 1 && placed[0].node === id && placed[0].fallback === true && await answers(STT_THERE) && !(await answers(STT_HERE)), [placed, await toast(host)]);
check("the toast says it", (await toast(host)) === "Cohere Transcribe 2.0 Nano is served by Galaxy.", await toast(host));
check("the channel's card says it too", /Served by Galaxy now, and here while it is away/.test(await host.js("document.querySelector('#canaux .canal').innerText")), await host.js("document.querySelector('#canaux .canal').innerText"));
await host.capture(`${BENCH}/assigned.png`);
if (!(await host.js(`!!document.querySelector("[data-cle='relais:${id}:stt']")`))) { await host.clic(`[data-cle='regler:${id}:stt']`); await host.pause(200); }
const away = `[data-cle='relais:${id}:stt']`;
await host.clic(away); await host.pause(200); await host.clic("[name=m-repli][value=non]"); await host.clic("#m-valider"); await over(host);
check("it can be turned off later", (await get("/placement")).assigned[0].fallback === false && /requests for Cohere .* are refused/.test(await toast(host)), await toast(host));
await host.clic(away); await host.pause(200);
check("and the dialog shows what was chosen", await host.js("document.querySelector('[name=m-repli]:checked').value === 'non'"), null);
await host.capture(`${BENCH}/away.png`, false);
await host.clic("[name=m-repli][value=oui]"); await host.clic("#m-valider"); await over(host);
check("and on again", (await get("/placement")).assigned[0].fallback === true && await answers(STT_THERE), [await toast(host), await host.js("$('m-erreur').textContent")]);
await host.ecran(390, 844, true); await host.pause(300);
check("no sideways scrolling on a phone", await host.js("document.documentElement.scrollWidth <= innerWidth"), await host.js("[document.documentElement.scrollWidth, innerWidth]"));
await host.capture(`${BENCH}/assigned-390.png`); await host.ecran(1280, 900, false);
await host.clic(back); await over(host);
check("taken back", (await get("/placement")).assigned.length === 0 && /served by this machine again/.test(await toast(host)), await toast(host));

await host.clic("[data-cle^='oter:']"); await host.pause(200); await host.clic("#q-oui"); await over(host);
check("removed", (await get("/nodes")).nodes.length === 0 && /works alone/.test(await section(host)) && !(await host.js("$('volet').open")), await section(host));
await phone.jusqua("await rafraichirMachines(), machines.reseau.host?.status === 'revoked'", "the phone hears it");
await see(phone, "centre"); await phone.clic("[data-cle='quitter']"); await phone.pause(200); await phone.clic("#q-oui"); await over(phone);
check("and it can leave", /works alone/.test(await section(phone)) && await shown(phone, "m-rejoindre"), await section(phone));
check("no console error", host.erreurs.length + phone.erreurs.length === 0, [host.erreurs, phone.erreurs]);
writeFileSync(`${BENCH}/machines.json`, JSON.stringify(report, null, 1));
const missed = Object.values(report).filter(v => v !== "ok").length;
console.log(`${Object.keys(report).length - missed} ok of ${Object.keys(report).length}`);
process.exitCode = missed ? 1 : 0;
await host.fermer(); await phone.fermer();
