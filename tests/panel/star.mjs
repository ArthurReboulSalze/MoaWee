// The star view with none, one, several and ten machines, on the page of a main machine and of another: what it
// shows, that a click opens the settings of that machine and sends them to that machine, the keyboard, the refreshes,
// the widths. The gateway is star.py: what it was asked to change is read back from it.
import { writeFileSync } from "node:fs";
import { ouvrirOnglet } from "./browser.mjs";
const BENCH = process.env.MOAWEE_BENCH, FIRST = Number(process.env.BENCH_BROWSER);
const PAGE = `http://127.0.0.1:${FIRST + 1}/`, GATEWAY = `http://127.0.0.1:${FIRST + 2}`;
const t = await ouvrirOnglet();
const { js, clic, pause, jusqua, touche, capture, ecran, cdp } = t;
const report = {};
const check = (name, ok, detail) => { report[name] = ok ? "ok" : { FAILED: detail }; if (!ok) console.log("FAILED:", name, JSON.stringify(detail)); };
const asked = () => fetch(GATEWAY + "/__asked").then(r => r.json());
const show = async (mode, width = 1280, height = 900) => {
  await ecran(width, height, width < 500);
  await fetch(`${GATEWAY}/__show?${mode}`);
  await cdp("Page.navigate", { url: PAGE });
  await jusqua("typeof machines !== 'undefined' && machines.reseau && dernier && Object.keys(dernier.canaux).length", "read");
  await pause(350);
};
const again = () => js("await machines.rafraichir(), await rafraichir()").then(() => pause(100));
const over = async () => { await jusqua("!occupe", "change over"); await pause(150); };
const card = who => js(`document.querySelector("[data-noeud='${who}']")?.innerText ?? null`);
const branches = () => js("[...document.querySelectorAll('.branches path')].map(p => p.getAttribute('class'))");
const focus = () => js("document.activeElement.dataset.noeud || document.activeElement.dataset.cle || document.activeElement.id || document.activeElement.tagName");
// No card over another or out of the page, and every branch from the main machine to the edge of a card.
const drawn = () => js(`(() => {
  const wrong = [], cards = [...document.querySelectorAll(".noeud")].map(e => e.getBoundingClientRect()), frame = $("etoile").getBoundingClientRect();
  if (document.documentElement.scrollWidth > innerWidth) wrong.push("wider than the screen");
  cards.forEach((a, i) => { if (a.left < 0 || a.right > innerWidth) wrong.push("out " + i);
    cards.slice(i + 1).forEach((b, k) => { if (a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom) wrong.push("over " + i + " " + (i + 1 + k)); }); });
  const near = (p, b) => p.x > b.left - 4 && p.x < b.right + 4 && p.y > b.top - 4 && p.y < b.bottom + 4;
  const ends = [...document.querySelectorAll(".branches path:not(.passe)")].map(p => { const e = p.getPointAtLength(p.getTotalLength()); return { x: e.x + frame.left, y: e.y + frame.top }; });
  cards.slice(1).forEach((b, i) => { if (!ends.some(e => near(e, b))) wrong.push("no branch to " + (i + 1)); });
  return wrong; })()`);

// Nobody else.
await show("alone");
check("alone: the main machine, in words", /Main machine[^]*this machine[^]*Shelf board[^]*works alone[^]*MB free[^]*Serves[^]*Listen[^]*Translate[^]*Chat[^]*Speak/.test(await card("centre")), await card("centre"));
check("alone: an invitation to add one", /No other machine yet/.test(await card("invitation")) && await js("!!document.querySelector('[data-cle=premiere]')"), await card("invitation"));
check("alone: drawn right", !(await drawn()).length, await drawn());
await clic("[data-cle=premiere]"); await over();
check("it gives a code", await js("$('d-code').open && $('c-code').textContent === 'AAAA-BBBB-CCCC'"), null);
await clic("#c-fermer");

// One.
await show("one");
check("one machine: its card", /^Old phone\s+online · 12 ms\s+3,120 MB free of 5,600\s+Serves nothing yet\s+Can serve Listen, Translate, Chat, Speak$/.test((await card("old-phone")).trim()), await card("old-phone"));
check("one machine: a whole branch", (await branches()).join() === "enligne" && !(await drawn()).length, [await branches(), await drawn()]);

// Several: one at work, one away, one not heard since the start, one found, one that asks.
await show("several");
await capture(`${BENCH}/several.png`, false);
check("what each serves", /Serves\s+Chat\s+Can also serve Listen, Translate, Speak/.test(await card("old-phone")) && /Serves\s+Listen\s+Translate\s+Speak\s+Can also serve Chat/.test(await card("centre")), [await card("old-phone"), await card("centre")]);
check("one that is away says since when", /away · last heard 2 h ago/.test(await card("study-pc")) && /away · not heard since the main machine started/.test(await card("attic-board")), [await card("study-pc"), await card("attic-board")]);
const kinds = await branches();
check("whole, broken and dotted branches", ["enligne", "passe", "absente", "trouvee"].map(k => kinds.filter(x => x === k).length).join() === "1,1,2,2", kinds);
check("a machine that is found is not a button, but has one", await js(`(() => { const c = document.querySelector("[data-noeud^='trouvee:']"); return c.tagName === "DIV" && c.querySelectorAll("button").length === 1; })()`), null);
check("names are text, never markup", (await js(`document.querySelector("[data-noeud='demande:a1'] .nom").textContent`)) === "<b>Bold</b> guest" && (await js("document.querySelectorAll('.noeud .nom *').length")) === 0, null);
check("several: drawn right", !(await drawn()).length, await drawn());

// A click, and settings that reach that machine and no other.
await clic("[data-noeud=old-phone]"); await pause(200);
check("the settings open beside the star, which stays", await js("$('volet').open && !$('volet').matches(':modal') && $('etoile').getBoundingClientRect().right <= $('volet').getBoundingClientRect().left && $('volet').getAttribute('aria-label') === 'Settings of Old phone'"), null);
check("the machine is marked", await js("[...document.querySelectorAll('.noeud[aria-expanded=true]')].map(e => e.dataset.noeud).join() === 'old-phone'"), null);
check("beside the settings: drawn right", !(await drawn()).length, await drawn());
await clic("[data-cle='regler:old-phone:stt']"); await pause(150);
await capture(`${BENCH}/several-open.png`, false);
for (const [button, body] of [["verrouiller", { locked: true }], ["garder", { warm: true }]]) {
  await clic(`[data-cle='${button}:old-phone:stt']`); await over();
  const last = (await asked()).pop();
  check(`${button} reaches that machine`, JSON.stringify(last) === JSON.stringify(["PUT", "nodes/old-phone/channels/stt", body]), last);
}
check("the button that was used keeps the focus", (await focus()) === "garder:old-phone:stt", await focus());
await clic("[data-cle='garder:old-phone:stt']"); await over();
await clic("[data-cle='verrouiller:old-phone:stt']"); await over();
await clic("[data-cle='charger:old-phone:stt']"); await over();
check("unloaded there, and the star is still there", JSON.stringify((await asked()).pop()) === '["PUT","nodes/old-phone/channels/stt",{"loaded":false}]' && await js("$('volet').open"), await asked());
await clic("[data-noeud=study-pc]"); await pause(200);
check("another click changes machine", (await js("$('volet').querySelector('h3').textContent")) === "Study PC" && /last heard 2 h ago/.test(await js("$('volet').innerText")), await js("$('volet').innerText"));
const before = (await asked()).length;
await clic("[data-cle='confier:study-pc:llm']");
check("what waits for it is greyed, and says why", (await asked()).length === before && await js("document.querySelector(\"[data-cle='confier:study-pc:llm']\").getAttribute('aria-disabled') === 'true'") && /Study PC is away/.test(await js("[...document.querySelectorAll('.toast')].pop().textContent")), null);
await clic("[data-cle='regler:study-pc:llm']"); await pause(150);
check("so are its settings", await js("[...$('volet').querySelectorAll('.cmd')].every(b => b.getAttribute('aria-disabled') === 'true') && $('volet').querySelector('select').disabled"), null);
await capture(`${BENCH}/away.png`, false);
await clic("[data-cle='rendre:study-pc:translation']"); await over();
check("its work can still be taken back", !(await fetch(GATEWAY + "/moawee/v1/placement").then(r => r.json())).assigned.some(a => a.node === "study-pc"), null);
await clic("[data-noeud=attic-board]"); await pause(200);
check("one not heard since the start still shows its models", /Text to speech · Piper/.test(await js("$('volet').innerText")) && !/not loaded/.test(await js("$('volet').innerText")), await js("$('volet').innerText"));

// The main machine's own channels.
await clic("[data-noeud=centre]"); await pause(200); await clic("[data-cle='regler:ici:stt']"); await pause(150);
await clic("[data-cle='verrouiller:ici:stt']"); await over();
check("the middle opens this machine's own settings", JSON.stringify((await asked()).pop()) === '["PUT","channels/stt",{"locked":true}]', (await asked()).pop());
check("the cards of the page say the same", await js("!cartes.stt.verrouille.hidden"), null);

// The refreshes: a choice being made, the focus and the open settings stay.
await clic("[data-noeud=old-phone]"); await pause(150); await clic("[data-cle='regler:old-phone:llm']"); await pause(150);
await js(`(() => { const s = document.querySelector("[data-cle='modele:old-phone:llm']"); s.value = "qwen3.5-2b"; document.querySelector("[data-cle='choisir:old-phone:llm']").focus(); })()`);
await fetch(`${GATEWAY}/moawee/v1/nodes/old-phone`, { method: "PATCH", body: JSON.stringify({ rtt_ms: 77, name: "Older phone" }) });
await again();
check("a refresh keeps the settings open, the choice and the focus", /Older phone/.test(await card("old-phone")) && /77 ms/.test(await js("$('volet').innerText")) && (await js(`document.querySelector("[data-cle='modele:old-phone:llm']").value`)) === "qwen3.5-2b" && (await focus()) === "choisir:old-phone:llm", [await focus(), await js("$('volet').innerText")]);
await clic("[data-cle='nommer:old-phone']"); await pause(100); await js("$('m-nom').value = ''"); await t.taper("Half a na"); await again();
check("nor is what is being typed lost", await js("$('d-machine').open && $('m-nom').value === 'Half a na' && document.activeElement.id === 'm-nom'"), await focus());
await touche("Escape", "Escape", 27); await pause(150);
check("Escape closes the form, not the settings under it", await js("!$('d-machine').open && $('volet').open"), null);
const line = await js("document.querySelector('.branches .passe') === (window.kept = document.querySelector('.branches .passe'))"); await again();
check("what moves along a branch is not started again", line && await js("document.querySelector('.branches .passe') === kept"), null);

// The keyboard.
await js("document.querySelector('[data-noeud=old-phone]').focus()"); await touche("Escape", "Escape", 27); await pause(150);
check("Escape closes the settings", await js("!$('volet').open && !document.querySelector('.noeud[aria-expanded=true]')"), null);
check("and the focus is on the machine", (await focus()) === "old-phone", await focus());
await js("document.querySelector('[data-noeud=centre]').focus()"); await touche("Tab", "Tab", 9);
check("Tab goes from the middle to the machines", (await focus()) === "old-phone", await focus());
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, text: "\r" }); await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 }); await pause(200);
check("Enter opens the settings, and the focus goes there", await js("$('volet').open && $('volet').contains(document.activeElement)"), await focus());
await touche("Escape", "Escape", 27); await pause(150);
check("Escape comes back to the machine", (await focus()) === "old-phone", await focus());

// Nothing answers for a while: what was known stays, and is said to be old.
await clic("[data-noeud=old-phone]"); await pause(150);
await js("window.fetch = (f => (u, o) => String(u) === '/api/machines' ? Promise.reject(new Error('down')) : f(u, o))(window.fetch)"); await again();
check("a failed reading closes nothing", await js("$('volet').open && !$('sansmachines').hidden && $('machines').classList.contains('perimee')") && /Older phone/.test(await card("old-phone")), null);

// Removed: asked first, and its settings close.
await show("several"); await clic("[data-noeud=old-phone]"); await pause(150);
await clic("[data-cle='oter:old-phone']"); await pause(100);
check("removing is asked first", await js("$('question').open") && !(await asked()).length, null);
await clic("#q-oui"); await over();
check("then done, and the settings close", (await asked()).some(a => a.join() === "DELETE,nodes/old-phone,[object Object]") && await js("!$('volet').open") && (await card("old-phone")) === null, await asked());

// Ten machines.
await show("many");
check("ten machines: drawn right", (await js("document.querySelectorAll('.noeud').length")) === 11 && !(await drawn()).length, await drawn());
await capture(`${BENCH}/many.png`);
await clic("[data-noeud=machine-10]"); await pause(250);
check("ten machines with settings open: drawn right", !(await drawn()).length, await drawn());

// Several machines have a model: who is asked first, and who comes next.
await show("order");
const rows = () => js("[...document.querySelectorAll('#m-ordre li')].map(l => l.querySelector('.rang').textContent + ' ' + l.querySelector('b').textContent)").then(r => r.join(", "));
const placed = async () => (await asked()).filter(a => a[1] === "placement").pop()?.[2].assigned;
await clic("[data-noeud=old-phone]"); await pause(200); await clic("[data-cle='regler:old-phone:llm']"); await pause(150);
check("it says who takes over now", /While Old phone is away, this machine takes over\./.test(await js("$('volet').innerText")), await js("$('volet').innerText"));
await again();  // the buttons are those from before this reading
await clic("[data-cle='relais:old-phone:llm']"); await pause(200);
check("the order as it is: this machine answers before the others", (await rows()) === "1 Old phone, 2 This machine, – Desk PC, – Study PC", await rows());
check("the first cannot go up, nor this machine above it", await js("[...document.querySelectorAll('#m-ordre button')].map(b => b.disabled).join()") === "true,true,false,false", null);
await clic("[data-cle='monter:desk-pc']"); await pause(100);
check("one goes up, and keeps the focus", (await rows()) === "1 Old phone, 2 Desk PC, 3 This machine, – Study PC" && (await focus()) === "monter:desk-pc", [await rows(), await focus()]);
await capture(`${BENCH}/order.png`, false);
await clic("[name=m-repli][value=non]"); await pause(100);
check("without another machine, there is no order", await js("$('m-ordre-l').hidden"), null);
await clic("[name=m-repli][value=oui]"); await pause(100); await clic("#m-valider"); await over();
check("the order is sent", JSON.stringify(await placed()) === '[{"model":"lfm3-1.7b","node":"old-phone","fallback":true,"then":["desk-pc"]}]', await placed());
check("and said", /While Old phone is away, Desk PC, then this machine take over\./.test(await js("$('volet').innerText")) && /Can also serve Chat \(2nd in line\)|Can serve Chat \(2nd in line\)/.test(await card("desk-pc")), [await js("$('volet').innerText"), await card("desk-pc")]);
check("the channel's card says it too", /Served by Old phone now, then by Desk PC, and here when none of them can\./.test(await js("$('canaux').innerText")), await js("$('canaux').innerText"));
await fetch(`${GATEWAY}/moawee/v1/nodes/old-phone`, { method: "PATCH", body: JSON.stringify({ status: "offline" }) }); await again();
check("the next one serves while the first is away", /Serves\s+Chat/.test(await card("desk-pc")), await card("desk-pc"));
await fetch(`${GATEWAY}/moawee/v1/nodes/old-phone`, { method: "PATCH", body: JSON.stringify({ status: "online" }) }); await again();
await clic("[data-cle='relais:old-phone:llm']"); await pause(200); await clic("[data-cle='monter:desk-pc']"); await pause(100); await clic("#m-valider"); await over();
check("another one can come first", JSON.stringify(await placed()) === '[{"model":"lfm3-1.7b","node":"desk-pc","fallback":true,"then":["old-phone"]}]', await placed());
await show("order", 375, 812); await clic("[data-noeud=old-phone]"); await pause(250); await clic("[data-cle='regler:old-phone:llm']"); await pause(150); await clic("[data-cle='relais:old-phone:llm']"); await pause(200);
check("the order fits a phone", await js("$('d-machine').scrollWidth <= $('d-machine').clientWidth && [...document.querySelectorAll('#m-ordre button')].every(b => b.getBoundingClientRect().height >= 40)"), await js("[...document.querySelectorAll('#m-ordre button')].map(b => b.getBoundingClientRect().height)"));
await capture(`${BENCH}/order-375.png`, false); await ecran(1280, 900, false);

// The page of a machine that works for another.
await show("node");
check("the other one is in the middle", /Main machine[^]*Living room board[^]*connected/.test(await card("centre")) && !/this machine/i.test(await card("centre")), await card("centre"));
check("this one is tied to it, and said to be this one", /this machine[^]*Shelf board[^]*Can serve Listen/.test(await card("ici")) && (await js("document.querySelectorAll('.noeud').length")) === 2, await card("ici"));
await clic("[data-noeud=centre]"); await pause(200);
check("the middle says where it is, and offers to leave", /192\.0\.2\.10[^]*own page/.test(await js("$('volet').innerText")) && await js("!!document.querySelector('[data-cle=quitter]')"), await js("$('volet').innerText"));
await capture(`${BENCH}/node.png`, false);
await clic("[data-noeud=ici]"); await pause(200); await clic("[data-cle='regler:ici:llm']"); await pause(150); await clic("[data-cle='fermer:ici:llm']"); await over();
check("its own channels are set from its own card", JSON.stringify((await asked()).pop()) === '["PUT","channels/llm",{"off":true}]', (await asked()).pop());

// A phone, and what lies between.
for (const mode of ["alone", "one", "several", "many", "node"]) {
  await show(mode, 375, 812);
  check(`${mode}, 375 wide: drawn right`, !(await drawn()).length, await drawn());
  await js("$('s-machines').scrollIntoView()"); await capture(`${BENCH}/${mode}-375.png`, false);
}
await show("several", 375, 812);
await clic("[data-noeud=old-phone]"); await pause(250);
check("on a phone the settings take the screen", await js("$('volet').matches(':modal') && $('volet').getBoundingClientRect().width === innerWidth && $('volet').scrollWidth <= $('volet').clientWidth"), null);
await clic("[data-cle='regler:old-phone:stt']"); await pause(150);
check("and everything there can be hit with a finger", !(await js("[...$('volet').querySelectorAll('button, select')].filter(b => b.getBoundingClientRect().height < 40).map(b => b.textContent)")).length, null);
await capture(`${BENCH}/several-375-open.png`, false);
await clic("[data-cle='garder:old-phone:stt']"); await over();
check("a phone's click reaches the machine, and its answer is seen", JSON.stringify((await asked()).pop()) === '["PUT","nodes/old-phone/channels/stt",{"warm":true}]' && await js("$('volet').contains($('toasts'))"), await asked());
await ecran(1280, 900, false); await pause(300);
check("turned into a wide screen, they are beside the star", await js("$('volet').open && !$('volet').matches(':modal') && $('toasts').parentElement === document.body") && !(await drawn()).length, await drawn());
await show("several", 900, 900);
await clic("[data-noeud=old-phone]"); await pause(250);
check("in between they are under it", await js("$('volet').getBoundingClientRect().top >= $('etoile').getBoundingClientRect().bottom") && !(await drawn()).length, await drawn());

// Less movement, and light colours: the page is dark only, but the view takes its colours from it.
await cdp("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "reduce" }] });
check("nothing moves when the system asks for it", (await js("getComputedStyle(document.querySelector('.branches .passe')).animationName")) === "none", null);
await cdp("Emulation.setEmulatedMedia", { features: [] });
await show("several"); await clic("[data-noeud=old-phone]"); await pause(200); await clic("[data-cle='regler:old-phone:stt']"); await pause(100);
await js(`document.body.setAttribute("style", "--fond:#f4f5f7;--carte:#ffffff;--creux:#eef0f3;--bouton:#e6e9ed;--bord:#ccd2d9;--texte:#1a1f25;--doux:#55606c;--vert:#1e7f5c;--rouge:#c0362d;--rose:#c93a5b;--sur-rose:#ffffff;--gris:#7a8490;--ambre:#8a5d00;color-scheme:light")`);
await capture(`${BENCH}/light.png`, false);

const errors = t.erreurs;
check("nothing in the console", !errors.length, errors);
writeFileSync(`${BENCH}/star.json`, JSON.stringify(report, null, 1));
const missed = Object.values(report).filter(v => v !== "ok").length;
console.log(`${Object.keys(report).length - missed} ok of ${Object.keys(report).length}`);
process.exitCode = missed ? 1 : 0;
await t.fermer();
