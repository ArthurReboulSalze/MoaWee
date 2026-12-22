// Two real gateways, each with its panel: the first lets the second in with a code, gives it a model to
// serve, takes it back, removes it. What is claimed is asked of the gateways and of the engines' ports.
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
const open = async (tab, url) => { await tab.cdp("Page.navigate", { url }); await tab.jusqua("typeof reseau !== 'undefined' && reseau !== null && dernier !== null", "the machines are read"); };
const toast = tab => tab.js("[...document.querySelectorAll('.toast')].pop()?.textContent ?? null");
const over = async tab => { await tab.jusqua("!occupe", "change over"); await tab.js("await rafraichirMachines()"); await tab.pause(250); };
const type = async (tab, field, words) => { await tab.js(`$('${field}').value = ''; $('${field}').focus()`); await tab.taper(words); };
const shown = (tab, id) => tab.js(`!$('${id}').hidden`);
const section = tab => tab.js("$('machines').innerText");

await host.ecran(1280, 900, false); await phone.ecran(390, 844, true);
await open(host, HOST);
check("a machine alone says so, and offers both ways", /works alone/.test(await section(host)) && await shown(host, "m-ajouter") && await shown(host, "m-rejoindre"), await section(host));
await host.clic("#m-ajouter");
check("no machine is let in before the page has a password", (await host.js("$('porte').open")) && /password/.test(await toast(host)), await toast(host));
let r = await host.js("await fetch('/api/machines/code', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'}).then(r => r.json())");
check("nor by asking the server", r.ok === false && r.code === "password_first" && (await get("/network")).role === "standalone", r);
for (const field of ["p-nouveau", "p-encore"]) await type(host, field, "a password");
await host.clic("#p-valider"); await host.jusqua("!$('porte').open", "password set"); await over(host);

await host.clic("#m-ajouter"); await host.jusqua("$('d-code').open", "the code is shown");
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
check("the right one is taken", !(await phone.js("$('d-machine').open")) && /This machine works for/.test(await section(phone)) && !(await shown(phone, "m-ajouter")) && !(await shown(phone, "m-rejoindre")), await section(phone));
await phone.capture(`${BENCH}/phone.png`);
await host.jusqua("!$('d-code').open", "the code closes by itself");
check("the host sees it come", /<b>Phone<\/b> has joined/.test(await toast(host)), await toast(host));
await host.jusqua("reseau.machines[0]?.channels.length === 4", "its profile arrived"); await host.pause(300);
check("its name is text, never markup", (await host.js("$('machines').querySelector('h3').textContent")) === "<b>Phone</b>" && (await host.js("$('machines').querySelectorAll('h3 b').length")) === 0, null);
const id = await host.js("reseau.machines[0].id");
await host.capture(`${BENCH}/host.png`);

await host.clic("[data-cle^='nommer:']"); await host.pause(200); await type(host, "m-nom", "Galaxy"); await host.clic("#m-valider"); await over(host);
check("renamed", (await host.js("$('machines').querySelector('h3').textContent")) === "Galaxy" && (await get("/nodes")).nodes[0].name === "Galaxy", await section(host));

const use = `[data-cle='confier:${id}:stt']`, back = `[data-cle='rendre:${id}:stt']`;
await host.clic(use); await host.pause(200);
check("nothing is chosen for the user when it goes away", await host.js("$('d-machine').open && !document.querySelector('[name=m-repli]:checked')"), null);
await host.clic("#m-valider"); await host.pause(200);
check("and the choice is asked for", await host.js("$('d-machine').open") && (await get("/placement")).assigned.length === 0, await get("/placement"));
await host.capture(`${BENCH}/assign.png`);
await host.clic("[name=m-repli][value=oui]"); await host.clic("#m-valider"); await over(host);
let placed = (await get("/placement")).assigned;
check("the model is served there, and in memory", placed.length === 1 && placed[0].node === id && placed[0].fallback === true && await answers(STT_THERE) && !(await answers(STT_HERE)), [placed, await toast(host)]);
check("the toast says it", (await toast(host)) === "Cohere Transcribe 2.0 Nano is served by Galaxy.", await toast(host));
check("the channel's card says it too", /Served by Galaxy now, and here while it is away/.test(await host.js("document.querySelector('#canaux .canal').innerText")), await host.js("document.querySelector('#canaux .canal').innerText"));
await host.capture(`${BENCH}/assigned.png`);
await host.ecran(390, 844, true); await host.pause(300);
check("no sideways scrolling on a phone", await host.js("document.documentElement.scrollWidth <= innerWidth"), await host.js("[document.documentElement.scrollWidth, innerWidth]"));
await host.capture(`${BENCH}/assigned-390.png`); await host.ecran(1280, 900, false);
await host.clic(back); await over(host);
check("taken back", (await get("/placement")).assigned.length === 0 && /served by this machine again/.test(await toast(host)), await toast(host));

await host.clic("[data-cle^='oter:']"); await host.pause(200); await host.clic("#q-oui"); await over(host);
check("removed", (await get("/nodes")).nodes.length === 0 && /works alone/.test(await section(host)), await section(host));
await phone.jusqua("await rafraichirMachines(), reseau.host?.status === 'revoked'", "the phone hears it");
await phone.clic("[data-cle='quitter']"); await phone.pause(200); await phone.clic("#q-oui"); await over(phone);
check("and it can leave", /works alone/.test(await section(phone)) && await shown(phone, "m-rejoindre"), await section(phone));
check("no console error", host.erreurs.length + phone.erreurs.length === 0, [host.erreurs, phone.erreurs]);
writeFileSync(`${BENCH}/machines.json`, JSON.stringify(report, null, 1));
const missed = Object.values(report).filter(v => v !== "ok").length;
console.log(`${Object.keys(report).length - missed} ok of ${Object.keys(report).length}`);
process.exitCode = missed ? 1 : 0;
await host.fermer(); await phone.fermer();
