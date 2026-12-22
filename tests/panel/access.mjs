// The page's password in headless Edge, with real clicks and typing, on the Linux play (machine.py):
// set, asked for by another browser, wrong, changed, signed out; at 1280 px, then at 390 px.
import { writeFileSync } from "node:fs";
import { ouvrirOnglet } from "./browser.mjs";
const BASE = `http://127.0.0.1:${process.env.BENCH_PANEL}`, BENCH = process.env.MOAWEE_BENCH;
const o = await ouvrirOnglet();
const { js, clic, pause, jusqua, taper, touche, capture, ecran, cdp } = o;
const report = {};
const check = (name, ok, detail) => { report[name] = ok ? "ok" : { FAILED: detail }; if (!ok) console.log("FAILED:", name, JSON.stringify(detail)); };
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const open = async () => { await cdp("Page.navigate", { url: BASE + "/" }); await jusqua("typeof protege !== 'undefined' && protege !== null", "page loaded"); await pause(500); };
const otherBrowser = () => cdp("Network.clearBrowserCookies");   // one that has no session
const read = () => js(`({ note: !$("sansmotdepasse").hidden, button: !$("acces").hidden, form: $("porte").open, mode,
  title: $("p-titre").textContent, fields: ["actuel", "nouveau", "encore"].filter(c => !$("p-" + c + "-l").hidden),
  filled: ["actuel", "nouveau", "encore"].some(c => $("p-" + c).value), error: $("p-erreur").hidden ? null : $("p-erreur").textContent,
  known: dernier !== null, inert: document.querySelector("main").inert, cookie: document.cookie,
  focus: document.activeElement.id, toast: [...document.querySelectorAll(".toast")].pop()?.textContent ?? null,
  wide: $("porte").getBoundingClientRect().width, overflow: document.documentElement.scrollWidth > innerWidth || $("porte").scrollWidth > $("porte").clientWidth})`);
const fill = async (field, text) => { await clic(`#p-${field}`); await js(`$("p-${field}").select()`); await taper(text); };
const send = async () => { await clic("#p-valider"); await jusqua("!$('p-valider').disabled", "answer"); await pause(500); };

await ecran(1280, 900, false);
await open();
let s = await read();
check("no password: open, said so, no password button", s.note && !s.button && !s.form && s.known, s);
await capture(`${BENCH}/access-none.png`);

await clic("#proteger");
await fill("nouveau", "correct horse"); await fill("encore", "correct house"); await send();
s = await read();
check("two different entries: said, nothing set", s.form && /different/.test(s.error) && (await js("(await (await fetch('/api/access')).json()).password")) === false, s);
await fill("encore", "correct horse"); await send();
s = await read();
check("set: this browser stays in, the note is gone, nothing left in the form", !s.form && !s.note && s.button && s.known && !s.filled && s.toast === "The password is set.", s);
check("the session cannot be read by the page", s.cookie === "", s.cookie);

await otherBrowser(); await open();
s = await read();
check("another browser: only the form, nothing of the machine", s.form && s.mode === "entrer" && !s.known && s.inert && !s.button && !s.note && same(s.fields, ["actuel"]) && s.focus === "p-actuel", s);
for (let i = 0; i < 2; i++) await touche("Escape", "Escape", 27); await touche("Escape", "Escape", 27); await pause(300);
s = await read();
check("Escape does not go around it", s.form && s.mode === "entrer" && s.inert && !s.known, s);
await open();
await capture(`${BENCH}/access-sign-in.png`, false);
await fill("actuel", "not this one"); await send();
s = await read();
check("wrong password: said, still closed", s.form && s.error === "Wrong password." && !s.known, s);
await fill("actuel", "correct horse"); await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, text: "\r" }); await pause(1500);
s = await read();
check("right password, sent with Enter: the page opens", !s.form && s.known && !s.inert && s.button, s);

await otherBrowser(); await js("await rafraichir()"); await pause(500);
s = await read();
check("a session that ends while the page is open brings the form back", s.form && s.mode === "entrer" && s.inert, s);
await fill("actuel", "correct horse"); await send();

await clic("#acces");
s = await read();
check("the password button: change or sign out", s.form && s.mode === "changer" && same(s.fields, ["actuel", "nouveau", "encore"]), s);
await fill("actuel", "wrong"); await fill("nouveau", "another one"); await fill("encore", "another one"); await send();
s = await read();
check("changing it needs the current one", s.form && s.error === "Wrong password.", s);
await fill("actuel", "correct horse"); await send();
s = await read();
check("changed, still in", !s.form && s.toast === "The password is changed." && s.known, s);
await clic("#acces"); await clic("#p-annuler");
check("cancel closes the form", !(await read()).form, null);
await clic("#acces"); await clic("#p-sortir"); await pause(1500);
s = await read();
check("signed out: the form, nothing left behind", s.form && s.mode === "entrer" && !s.known, s);

await ecran(390, 844, true);
await open();
s = await read();
check("390: the form fits", s.form && s.wide <= 390 && !s.overflow, s);
await capture(`${BENCH}/access-sign-in-390.png`, false);
await fill("actuel", "another one"); await send();
s = await read();
check("390: signed in, no overflow", !s.form && s.known && !s.overflow, s);
await clic("#acces"); await pause(300);
check("390: the longer form fits", (await read()).wide <= 390 && !(await read()).overflow, null);
await capture(`${BENCH}/access-change-390.png`, false);

// The browser logs each 401 it is given: they are what is tested here.
const errors = o.erreurs.filter(e => !e.includes("status of 401"));
check("no console error", errors.length === 0, errors);
writeFileSync(`${BENCH}/access.json`, JSON.stringify(report, null, 1));
const missed = Object.values(report).filter(v => v !== "ok").length;
console.log(`${Object.keys(report).length - missed} ok of ${Object.keys(report).length}`);
process.exitCode = missed ? 1 : 0;
await o.fermer();
