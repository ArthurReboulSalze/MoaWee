// A machine without systemd (a phone, Windows): the real panel in front of the real gateway, which starts
// the engines itself. Every button is a real click, and what runs is asked of the engines' own ports.
import { writeFileSync } from "node:fs";
import { ouvrirOnglet } from "./browser.mjs";
const BENCH = process.env.MOAWEE_BENCH, BASE = `http://127.0.0.1:${process.env.BENCH_PANEL}`;
const FIRST = Number(process.env.BENCH_ENGINES), PORTS = { tts: FIRST, translation: FIRST + 1, stt: FIRST + 2, llm: FIRST + 3 };
const o = await ouvrirOnglet();
const { js, clic, pause, jusqua, capture, ecran, cdp } = o;
const report = {};
const check = (name, ok, detail) => { report[name] = ok ? "ok" : { FAILED: detail }; if (!ok) console.log("FAILED:", name, JSON.stringify(detail)); };
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const up = async () => (await Promise.all(Object.entries(PORTS).map(async ([c, p]) =>
  await fetch(`http://127.0.0.1:${p}/health`, { signal: AbortSignal.timeout(1500) }).then(() => c, () => null)))).filter(Boolean).sort();
const card = c => `#canaux .canal:nth-child(${{ stt: 1, tts: 2, translation: 3, llm: 4 }[c]})`;
const button = (c, which) => `${card(c)} .cmd:nth-child(${{ power: 1, restart: 2, lock: 3, warm: 4 }[which]})`;
const done = async () => { await jusqua("!occupe && !document.querySelector('.attente')", "action over"); await js("await rafraichir()"); await pause(250); };
const press = async selector => { await js("document.querySelectorAll('.toast').forEach(t => t.remove())"); await clic(selector); await done();
  return js("[...document.querySelectorAll('.toast')].pop()?.textContent ?? null"); };
const choose = async (c, value) => { await js(`(() => { const s = document.querySelector('${card(c)} select'); s.value = '${value}'; s.dispatchEvent(new Event('change', {bubbles:true})); })()`);
  return press(`${card(c)} .ligne button`); };
const state = () => js(`Object.fromEntries(Object.entries(dernier.canaux).map(([c, s]) => [c, {placed: s.en_place, on: s.actif, locked: s.verrou, warm: s.arme, model: s.modele}]))`);

await ecran(1280, 900, false);
await cdp("Page.navigate", { url: BASE + "/" });
await jusqua("typeof dernier !== 'undefined' && dernier !== null && document.querySelectorAll('.canal .cmd').length === 20", "four cards with their controls");
let s = await state();
check("four channels to drive, none running", Object.values(s).every(c => c.placed && !c.on) && same(await up(), []), [s, await up()]);

let said = await press(button("stt", "power"));
check("Start loads the engine", said === "Speech to text is ready." && same(await up(), ["stt"]) && (await state()).stt.on, [said, await up()]);
said = await press("#charger");
check("Load all: everything but the chat", same(await up(), ["stt", "translation", "tts"]), [said, await up()]);
said = await press(button("llm", "power"));
check("the chat joins the translation: this machine's memory takes both", same(await up(), ["llm", "stt", "translation", "tts"]), [said, await up()]);
const line = c => js(`document.querySelector('${card(c)} .mesure .doux').textContent`);
check("the card says how long the model took to load", /^Loads in [\d.]+ s here$/.test(await line("llm")), await line("llm"));
await clic(`${card("llm")} .mesure button`); await pause(200);
check("a benchmark is asked first", (await js("$('question').open")) && /Measure LFM3 1.7B\?/.test(await js("$('q-titre').textContent")), null);
await clic("#q-non");
await clic(`${card("llm")} .mesure button`); await pause(200);
said = await press("#q-oui");
const cores = (await js("dernier.systeme.coeurs")), best = Math.max(1, Math.floor(cores / 4) || 1);
check("the benchmark keeps the fastest settings, and the models are back", /^LFM3 1\.7B: writes [\d.]+ and reads \d+ tokens a second, best with \d+ and \d+ threads\. These settings are used from now on\.$/.test(said) &&
  said.includes(`and ${cores} threads`) && same(await up(), ["llm", "stt", "translation", "tts"]), [said, best, await up()]);
check("the card shows them", /tokens\/s$/.test(await line("llm")), await line("llm"));
await capture(`${BENCH}/engines-measured.png`);
said = await choose("llm", "qwen3.5-2b");
check("another chat model, loaded at once", said === "Chat is set to Qwen3.5 2B." && (await state()).llm.model === "qwen3.5-2b" && (await up()).includes("llm"), [said, await state()]);
said = await choose("tts", "piper|tom");
check("another voice", said === "Text to speech is set to Tom.", said);
await press(button("stt", "lock"));
said = await press("#decharger");
check("Unload all leaves the locked one", same(await up(), ["stt"]) && /Left loaded, locked: Speech to text/.test(said), [said, await up()]);
said = await press(button("stt", "power"));
check("Stop is refused on a locked channel", /unlock it before stopping/.test(said) && same(await up(), ["stt"]), said);
said = await press(button("stt", "restart"));
check("Restart is not", said === "Speech to text is ready." && same(await up(), ["stt"]), said);
await press(button("stt", "lock"));
said = await press(button("translation", "warm"));
check("Keep warm loads it now, and the card says so", said === "Translation is kept warm." && (await up()).includes("translation") && (await state()).translation.on, [said, await up()]);
await js("document.documentElement.scrollTop = 0"); await capture(`${BENCH}/engines-1280.png`);

writeFileSync(`${BENCH}/home/chat/models/Qwen3.5-2B-Q4_0.gguf`, "damaged");
said = await press(button("llm", "power"));
check("an engine that will not start says why, in its own words", /this model file is damaged/.test(said), said);
check("no console error", o.erreurs.length === 0, o.erreurs);
writeFileSync(`${BENCH}/engines.json`, JSON.stringify(report, null, 1));
const missed = Object.values(report).filter(v => v !== "ok").length;
console.log(`${Object.keys(report).length - missed} ok of ${Object.keys(report).length}`);
process.exitCode = missed ? 1 : 0;
await o.fermer();
