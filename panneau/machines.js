// The machines that work together: the star view, and the settings of the machine that is clicked. One file for two
// pages, which give it their own way to reach the panel (`monter`): the administration page (index.html) and the app
// (../interface/ui/app.js). What both draw with is here too: icons, controls, the question asked before a change.
//
// The names of the machines, and what they say of themselves, come from other machines: they are only ever shown as text.
const MACHINES = (() => {
"use strict";

// Line icons on a 24 px grid, drawn with the current colour.
const TRAITS = {
  marche: '<path d="M12 3v9"/><path d="M6.7 7a8 8 0 1 0 10.6 0"/>',
  relance: '<path d="M20 12a8 8 0 1 1-2.34-5.66L20 8.7"/><path d="M20 4v4.7h-4.7"/>',
  ouvert: '<rect class="plein" x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7.5a4 4 0 0 1 7.6-1.7"/>' +
    '<path class="trou" d="M12 15v2"/>',
  ferme: '<rect class="plein" x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7.5a4 4 0 0 1 8 0V11"/>' +
    '<path class="trou" d="M12 15v2"/>',
  flamme: '<path class="plein" d="M12 3c1 3.5 5.5 6 5.5 11a5.5 5.5 0 0 1-11 0c0-2 1-3.5 2-4.5.3 1.5 1 2.3 1.8 2.5C10 9 10.5 5.5 12 3z"/>' +
    '<path class="trou" d="M12 19.3a2.2 2.2 0 0 0 2.2-2.2c0-1.2-1-2.2-2.2-3.6-1.2 1.4-2.2 2.4-2.2 3.6a2.2 2.2 0 0 0 2.2 2.2z"/>',
  porte: '<path d="M6 21V4h12v17"/><path d="M3 21h18"/><path d="M14.5 12v1.5"/>',
  sens: '<circle cx="12" cy="12" r="8.5"/><path d="M5.5 12h13" stroke-width="3"/>',
  curseurs: '<path d="M4 7h9"/><path d="M17 7h3"/><path d="M4 17h3"/><path d="M11 17h9"/><circle cx="15" cy="7" r="2"/>' +
    '<circle cx="9" cy="17" r="2"/>',
  prise: '<path d="M9 3v5"/><path d="M15 3v5"/><path d="M6.5 8h11v3.5a5.5 5.5 0 0 1-11 0z"/><path d="M12 17v4"/>',
  plus: '<path d="M12 5v14"/><path d="M5 12h14"/>',
  pouls: '<path d="M3 12h4l2.5-7 5 14 2.5-7h4"/>',
  crayon: '<path d="M4 20h4L19.5 8.5l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/>',
  corbeille: '<path d="M4 7h16"/><path d="M9.5 7V4h5v3"/><path d="M6.5 7l.9 13h9.2l.9-13"/><path d="M10 11v5.5"/><path d="M14 11v5.5"/>',
  oeil: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/>',
  oeilbarre: '<path d="M4 4l16 16"/><path d="M9.9 5.8A8.6 8.6 0 0 1 12 5.5c6 0 9.5 6.5 9.5 6.5a17 17 0 0 1-2.9 3.7"/>' +
    '<path d="M6.3 7.4A16.5 16.5 0 0 0 2.5 12S6 18.5 12 18.5a8.7 8.7 0 0 0 4-1"/><path d="M10 10a2.8 2.8 0 0 0 4 4"/>',
  haut: '<path d="M12 19V5"/><path d="M6 11l6-6 6 6"/>',
  chevron: '<path d="M9 6l6 6-6 6"/>',
  croix: '<path d="M6 6l12 12"/><path d="M18 6L6 18"/>',
  // The machines: the one the others are tied to, then what they are.
  centre: '<circle cx="12" cy="12" r="3.2"/><path d="M12 8.8V4"/><path d="M14.8 13.6l4.1 2.4"/><path d="M9.2 13.6L5.1 16"/>',
  boite: '<rect x="3.5" y="7" width="17" height="10" rx="2.5"/><path d="M7 12h.01"/><path d="M11 12h6"/>',
  ecran: '<rect x="3" y="4.5" width="18" height="12" rx="2"/><path d="M9 20h6"/><path d="M12 16.5V20"/>',
  telephone: '<rect x="7" y="2.5" width="10" height="19" rx="2.5"/><path d="M11 18.5h2"/>'};
const SYSTEMES = {android:"Android", linux:"Linux", windows:"Windows", macos:"macOS", darwin:"macOS"};
const FORMES = {android:"telephone", windows:"ecran", macos:"ecran", darwin:"ecran"};
// What a channel does, in a word, in the order of the page.
const VERBES = {stt:"Listen", translation:"Translate", llm:"Chat", tts:"Speak"};

const $ = id => document.getElementById(id);
const n = v => Number(v).toLocaleString("en-US");
const mb = v => `${n(v)} MB`;
const majuscule = t => t.charAt(0).toUpperCase() + t.slice(1);
const pluriel = (nombre, mot) => `${n(nombre)} ${mot}${nombre === 1 ? "" : "s"}`;
const depuis = s => s < 90 ? `${n(s)} s` : s < 5400 ? `${n(Math.round(s / 60))} min` : s < 129600 ? `${n(Math.round(s / 3600))} h` : `${n(Math.round(s / 86400))} days`;

function el(balise, attributs = {}, ...enfants) {
  const noeud = document.createElement(balise);
  for (const [cle, valeur] of Object.entries(attributs)) {
    if (cle === "text") noeud.textContent = valeur;
    else noeud.setAttribute(cle, valeur);
  }
  noeud.append(...enfants);
  return noeud;
}

const svg = (balise, attributs) => {
  const noeud = document.createElementNS("http://www.w3.org/2000/svg", balise);
  for (const [cle, valeur] of Object.entries(attributs)) noeud.setAttribute(cle, valeur);
  return noeud;
};

// An icon says nothing by itself, unless it is given a name: then it stands for that word.
function icone(trait, nom) {
  const dessin = svg("svg", {class:"icone", viewBox:"0 0 24 24", ...(nom ? {role:"img", "aria-label":nom} : {"aria-hidden":"true"})});
  dessin.innerHTML = TRAITS[trait];
  return dessin;
}

// A button with its icon before its label.
function outil(trait, texte, attributs, action) {
  const b = el("button", {class:"outil", type:"button", ...attributs}, icone(trait), el("span", {text:texte}));
  b.onclick = action;
  return b;
}

// The three kinds of channel of /api/etat: "service" when this machine has a service for it, "relie" when it has none
// but a connection serves the channel, "absent" when nothing serves it.
const sorte = s => s.en_place ? "service" : s.connecte || (s.connectes || []).length ? "relie" : "absent";

// The choices of a channel: its models, or for speech the voices of its engines.
function optionsDe(s) {
  if (!("voix" in s))
    return s.modeles.map(m => ({cle:m.id, modele:m.id, absent:!m.installed, nom:m.name,
      texte:m.name + (m.memory_mb ? ` · ${mb(m.memory_mb)}` : "")}));
  return s.modeles.flatMap(m => (m.voices || []).map(v => ({cle:`${m.id}|${v.id}`, modele:m.id, voix:v.id,
    groupe:m.name, absent:!v.installed, nom:majuscule(v.id),
    texte:majuscule(v.id) + (v.language ? ` (${v.language})` : "")})));
}

// What a machine takes, in a line: « Loads in 5.4 s here · writes 17, reads 87 tokens/s ».
function mesureDite(m) {
  if (!m) return "Not measured on this machine yet.";
  const dits = [];
  if (m.load_s) dits.push(`Loads in ${m.load_s} s here`);
  if (m.write_tps) dits.push(`writes ${Math.round(m.write_tps)}, reads ${Math.round(m.read_tps)} tokens/s`);
  if (m.realtime_factor) dits.push(`${m.realtime_factor}× real time`);
  return dits.join(" · ");
}

// What the section is made of. The forms: a code for a new machine; what this machine needs to join one, a name, who
// serves a model; a question.
const STRUCTURE = `
<div class="entete milieu">
  <h2 id="t-machines">Machines</h2>
  <div class="droite"><span class="doux" id="reliees"></span>
    <button class="outil" id="m-rejoindre" type="button" hidden>Join another machine</button>
    <button class="outil" id="m-ajouter" type="button" hidden>Add a machine</button></div>
</div>
<p class="doux intro">The apps talk to the main machine, which passes requests on to the others. Choose a machine to see its settings.</p>
<div class="note" id="sansmachines" hidden></div>
<div class="vue" id="machines" hidden>
  <div class="etoile" id="etoile">
    <svg class="branches" aria-hidden="true"></svg>
    <ul class="noeuds" aria-label="Machines"></ul>
    <div class="accueil" id="m-accueillir" hidden></div>
  </div>
  <dialog class="volet" id="volet">
    <div class="volet-haut"><b>Settings</b></div>
    <div id="v-corps"></div>
  </dialog>
</div>

<dialog id="d-code" aria-labelledby="c-titre">
  <div class="fiche">
    <header><h3 id="c-titre">Add a machine</h3></header>
    <div class="trouvees"><b>Found on your network</b>
      <ul class="confies" id="c-trouvees"></ul>
      <p class="doux" id="c-aucune">None yet. A machine shows up here within seconds once its own page says that another
        machine may manage it.</p></div>
    <p class="alerte" id="c-ouverte" hidden>This page has no password: anybody on your network can add a machine too, and a machine that is added hears what it is given to do.</p>
    <p><b>Or with a code.</b> On the other machine, open MoaWee's administration page, choose <b>Join another machine</b>, and give this code:</p>
    <p class="code" id="c-code"></p>
    <p class="doux" id="c-aide"></p>
    <footer><button type="button" id="c-fermer">Close</button></footer>
  </div>
</dialog>

<dialog id="d-machine" aria-labelledby="m-titre">
  <form class="fiche" id="m-form" autocomplete="off">
    <header><h3 id="m-titre"></h3></header>
    <p class="doux" id="m-aide"></p>
    <label class="champ" id="m-code-l"><b>Code</b>
      <input type="text" id="m-code" maxlength="40" spellcheck="false" autocapitalize="characters" placeholder="J7KQ-2M9X-TR4C"></label>
    <label class="champ" id="m-adresse-l"><b>Its address<small>optional: it is looked for at home</small></b>
      <input type="text" id="m-adresse" maxlength="120" spellcheck="false" inputmode="url" placeholder="192.168.1.40"></label>
    <label class="champ" id="m-nom-l"><b>Name<small id="m-nom-aide"></small></b>
      <input type="text" id="m-nom" maxlength="60"></label>
    <fieldset class="champ" id="m-repli-l"><legend id="m-repli-titre"></legend>
      <label class="option"><input type="radio" name="m-repli" value="oui"><span><b>Another machine takes over</b>
        <small id="m-repli-qui"></small></span></label>
      <label class="option"><input type="radio" name="m-repli" value="non"><span><b>The request is refused</b>
        <small>No other machine loads the model.</small></span></label>
    </fieldset>
    <fieldset class="champ" id="m-ordre-l"><legend>Who answers: the first one that can</legend>
      <ol class="ordre" id="m-ordre"></ol>
    </fieldset>
    <fieldset class="champ" id="m-accueil-l"><legend>Another MoaWee on your network may manage this machine</legend>
      <label class="option"><input type="radio" name="m-accueil" value="off"><span><b>Only with a code</b>
        <small>Somebody comes here and gives the code of the other machine.</small></span></label>
      <label class="option"><input type="radio" name="m-accueil" value="open"><span><b>Yes, without a password</b>
        <small>One click there is enough, for anybody on your network.</small></span></label>
      <label class="option"><input type="radio" name="m-accueil" value="password"><span><b>Yes, with a password</b>
        <small>It is asked once, on the other machine.</small></span></label>
    </fieldset>
    <label class="champ" id="m-passe-l"><b id="m-passe-titre">Password</b>
      <input type="password" id="m-passe" maxlength="200" autocomplete="off"></label>
    <p class="alerte" id="m-erreur" role="alert" hidden></p>
    <footer><button type="button" id="m-annuler">Cancel</button>
      <button class="primaire" type="submit" id="m-valider"></button></footer>
  </form>
</dialog>

<dialog id="question" aria-labelledby="q-titre">
  <form class="fiche" id="q-form">
    <header><h3 id="q-titre"></h3></header>
    <p id="q-texte" style="font-size:14.5px"></p>
    <footer><button type="button" id="q-non">Cancel</button>
      <button class="primaire" type="submit" id="q-oui">Remove</button></footer>
  </form>
</dialog>`;

/* Puts the section in `racine`. `hote` is the page:
     lire()       what GET /api/machines says, or null when a session is needed; it throws when nothing answers
     changer(method, path, body, after)
                  sends a change to the panel, gives its answer {ok, sortie} to `after`, then reads everything again
     etat()       the last /api/etat, or null
     occupe()     is a change being sent? The buttons are then disabled
     toast(text, failed), adresse() (of the machine asked, for a code), visible() (is the section on screen?)
     apres()      called when the machines were read
     canaux()     optional: shows the page's own cards for the channels of this machine
     ici          optional: what to call this machine where the page is not on it, as in the app */
function monter(racine, hote) {
  racine.classList.add("mw");
  racine.innerHTML = STRUCTURE;
  const vue = $("machines"), etoile = $("etoile"), dessin = etoile.querySelector(".branches"), liste = etoile.querySelector(".noeuds"),
    volet = $("volet"), corps = $("v-corps"), toasts = $("toasts");
  const {changer, etat, occupe, toast} = hote;
  let reseau = null;        // last answer of /api/machines
  let demandes = 0, lue = 0, lues = 0;  // questions asked, the last one answered, and when the last was asked
  let choisie = null;       // whose settings are open: "centre", "ici" (this machine, not in the middle) or the id of another
  let peint = null;         // what the settings were last drawn from
  let perdu = null;         // the control that had the focus when a change disabled it
  const noeuds = {};        // key -> the nodes of its card in the star
  const deplies = new Set();  // the channels whose settings are unfolded

  // A control of a card: an icon above its short label. What it says and shows is set by regler().
  function commande(action) {
    const b = el("button", {class:"cmd", type:"button", disabled:""});
    b.texte = el("span");
    b.append(b.dessin = icone("marche"), b.texte);
    // A control that cannot be used keeps its place and tells why, also where there is no pointer to hover.
    b.onclick = () => b.raison ? toast(b.raison, true) : action();
    return b;
  }

  // o: {icone, texte, nom (accessible name), bulle, presse (for a switch), classe, raison (why it cannot be used)}
  function regler(b, o) {
    if (b.trait !== o.icone) b.dessin.innerHTML = TRAITS[b.trait = o.icone];
    b.texte.textContent = o.texte;
    b.setAttribute("aria-label", o.nom);
    b.title = o.raison || o.bulle;
    b.raison = o.raison || "";
    b.className = "cmd" + (o.presse ? " on" : "") + (o.classe ? " " + o.classe : "") + (b.raison ? " bloque" : "");
    if ("presse" in o) b.setAttribute("aria-pressed", String(!!o.presse));
    if (b.raison) b.setAttribute("aria-disabled", "true");
    else b.removeAttribute("aria-disabled");
    if (!occupe()) b.disabled = false;
  }

  // The same for a button of another shape: greyed when there is a reason, which a click says.
  function empecher(b, raison) {
    if (!raison) return b;
    b.classList.add("bloque");
    b.setAttribute("aria-disabled", "true");
    b.title = raison;
    b.onclick = () => toast(raison, true);
    return b;
  }

  // The one dialog that asks before something is done.
  function poserQuestion(titre, texte, oui, faire) {
    $("q-titre").textContent = titre;
    $("q-texte").textContent = texte;
    $("q-oui").textContent = oui;
    $("q-form").onsubmit = ev => {
      ev.preventDefault();
      $("question").close();
      faire();
    };
    $("question").showModal();
  }

  const dire = r => toast(r.sortie, !r.ok);

  // ---------------------------------------------------------------- reading

  async function rafraichir() {
    const numero = ++demandes;
    lues = Date.now();
    let lu;
    try {
      lu = await hote.lire();
      if (!lu) return;
    } catch {
      lu = {status:"absent", message:"The administration server is unreachable: the machines cannot be read."};
    }
    if (numero < lue) return;  // a later question was answered first
    lue = numero;
    // Nothing answers: what was known stays on screen, said to be old.
    if (lu.status !== "ok") lu = {machines:[], asking:[], detected:[], assigned:[], ...reseau, status:lu.status, message:lu.message};
    // The code shown was used: the machine it was for is there.
    const connues = new Set((reseau ? reseau.machines : []).map(m => m.id));
    const nouvelle = $("d-code").open && reseau && lu.machines.find(m => !connues.has(m.id));
    if (nouvelle) {
      $("d-code").close();
      toast(`${nouvelle.name} has joined.`);
    }
    for (const m of lu.machines)  // away since before the start: only its models are known, not what it calls its channels
      for (const c of m.channels) c.name = c.name || (((etat() || {}).canaux || {})[c.id] || {}).nom || VERBES[c.id] || c.id;
    reseau = lu;
    afficher();
    if (hote.apres) hote.apres();
  }

  // The machines a model was given to, in the order they are asked, and the one that answers now.
  const ordreDe = un => [un.node, ...(un.then || [])].map(id => reseau.machines.find(m => m.id === id)).filter(Boolean);
  const repondant = un => ordreDe(un).find(m => m.online) || ordreDe(un)[0];
  const aLeModele = (m, modele) => m.channels.some(c => (c.own || []).includes(modele));
  const jaiLeModele = modele => mesCanaux().some(([, s]) => s.modeles.some(m => m.id === modele && m.installed));

  // Who takes over from the machine that serves a model, in a sentence.
  function relais(un) {
    if (!un.fallback) return "requests are refused";
    const suite = ordreDe(un).slice(1).map(m => m.name);
    if (jaiLeModele(un.model)) suite.push(hote.ici || "this machine");
    else suite.push(...reseau.machines.filter(m => !ordreDe(un).includes(m) && aLeModele(m, un.model)).map(m => m.name));
    return suite.length ? `${suite.join(", then ")} ${suite.length > 1 ? "take" : "takes"} over` : "no other machine has this model";
  }

  // The model of a channel that another machine serves: {nom, repli, enligne, apres}, or null.
  function confieDe(s) {
    const un = reseau && reseau.assigned.find(a => a.model === s.modele);
    const la = un && repondant(un);
    if (!la) return null;
    const suite = ordreDe(un).slice(ordreDe(un).indexOf(la) + 1).map(m => m.name);
    return {nom:la.name, repli:un.fallback, enligne:la.online,
      apres:suite.length ? `, then by ${suite.join(", ")}, and here when none of them can` : ", and here while it is away"};
  }

  const mesCanaux = () => Object.entries((etat() || {}).canaux || {}).filter(([, s]) => sorte(s) !== "absent");
  const nomDuModele = ident => {
    for (const s of Object.values((etat() || {}).canaux || {}))
      for (const m of s.modeles) if (m.id === ident) return m.name;
    return ident;
  };
  const adresseMachine = m => `/api/machines/${encodeURIComponent(m.id)}`;
  const monNom = () => reseau.name || "This machine";

  // ---------------------------------------------------------------- the star

  const rang = Object.keys(VERBES);
  const ordinal = i => ["1st", "2nd", "3rd"][i - 1] || `${i}th`;
  // The place of a machine in the order of a model: 2 for the first one to take over, 0 when it is not in it.
  const rangDe = (m, modele) => {
    const un = reseau.assigned.find(a => a.model === modele);
    return un ? ordreDe(un).findIndex(x => x.id === m.id) + 1 : 0;
  };
  const verbes = canaux => canaux.map(c => [rang.includes(c.id) ? rang.indexOf(c.id) : rang.length,
    (VERBES[c.id] || c.name) + (c.rang ? ` (${ordinal(c.rang)} in line)` : "")])
    .sort((a, b) => a[0] - b[0]).map(c => c[1]);
  const delai = m => m.rtt_ms === null ? "" : ` · ${n(Math.max(1, Math.round(m.rtt_ms)))} ms`;
  const dernierSigne = m => m.last_seen_s === null ? "not heard since the main machine started" : `last heard ${depuis(m.last_seen_s)} ago`;

  // This machine, as its own page knows it: what it serves, and what it could.
  function moi() {
    const e = etat(), sert = [], peut = [];
    for (const [id, s] of mesCanaux()) {
      if (s.ferme) continue;
      const confie = s.connecte ? null : confieDe(s), un = {id, name:s.nom};
      const ici = s.modeles.some(m => m.id === s.modele && m.installed);
      if (!confie || (confie.repli && !confie.enligne && ici)) sert.push(un);
      else if (ici) peut.push(un);
    }
    return {nom:monNom(), icone:"boite", memoire:e && e.memoire ? [e.memoire.dispo, e.memoire.total] : null, sert:verbes(sert), peut:verbes(peut)};
  }

  // What the star shows: {centre, autour}, one description per card, the main machine in the middle.
  function plan() {
    const role = "Main machine";
    if (reseau.host) {  // this machine works for another, and knows nothing of the others there
      const h = reseau.host, bien = h.status === "online", moi_ = moi();
      return {centre:{cle:"centre", role, nom:h.name || "Its main machine", icone:"boite", etat:bien ? "connected" : h.status || "not connected", classe:bien ? "enligne" : "absente"},
        // What of its models is used is decided there: here, only what it can do is known.
        autour:[{...moi_, cle:"ici", ici:true, sert:null, peut:[...moi_.sert, ...moi_.peut], etat:bien ? "connected" : "not connected", classe:bien ? "enligne" : "absente"}]};
    }
    const autour = reseau.machines.map(m => {
      const assignes = m.channels.filter(c => !c.off && reseau.assigned.some(a => a.model === c.model && (a.node === m.id || repondant(a) === m)));
      return {cle:m.id, nom:m.name, icone:FORMES[m.os] || "boite", etat:m.online ? "online" + delai(m) : `away · ${dernierSigne(m)}`,
        classe:m.online ? "enligne" : "absente", occupee:m.online && m.requests > 0,
        memoire:m.memory_mb === null || m.memory_free_mb === null ? null : [m.memory_free_mb, m.memory_mb],
        sert:verbes(assignes), peut:verbes(m.channels.filter(c => !c.off && !assignes.includes(c)).map(c => ({...c, rang:rangDe(m, c.model)})))};
    });
    for (const a of reseau.asking)
      autour.push({cle:"demande:" + a.id, nom:a.name || "A machine", icone:"boite", etat:"asks to join", classe:"trouvee",
        bouton:() => outil("plus", "Let it in", {"data-cle":`accepter:${a.id}`, "aria-label":`Let ${a.name || "this machine"} in`}, () =>
          changer("POST", `/api/machines/${encodeURIComponent(a.id)}/accept`, {}, dire))});
    for (const d of trouvees())
      autour.push({cle:"trouvee:" + d.id, nom:d.name || "A machine", icone:"boite", classe:"trouvee",
        etat:"found on your network", detail:[d.address, d.adoption === "password" ? "asks for its password" : ""].filter(Boolean).join(" · "),
        bouton:() => boutonPrendre(d, "carte")});
    if (!autour.length)
      autour.push({cle:"invitation", nom:"No other machine yet", icone:"plus", classe:"trouvee", detail:"A phone, a PC or a board at home that runs MoaWee can do part of the work.",
        bouton:() => {
          const b = outil("plus", "Add a machine", {"data-cle":"premiere"}, donnerUnCode);
          b.classList.add("primaire");
          return b;
        }});
    return {centre:{...moi(), cle:"centre", role, ici:true, etat:reseau.machines.length ? "online" : "works alone", classe:"enligne"}, autour};
  }

  // A card of the star is built once; afterwards only its texts change: neither a click nor the focus is lost.
  function creer(d) {
    const c = {};
    const clic = !d.bouton;
    c.boite = clic ? el("button", {class:"noeud", type:"button", "data-libre":"", "data-noeud":d.cle, "aria-controls":"volet", "aria-expanded":"false"})
      : el("div", {class:"noeud", "data-noeud":d.cle});
    if (clic) c.boite.onclick = () => choisie === d.cle ? volet.close() : ouvrir(d.cle);
    c.nom = el("span", {class:"nom"});
    c.ici = el("span", {class:"ici", text:hote.ici || "this machine", hidden:""});
    c.etat = el("span", {class:"dit"});
    c.detail = el("span", {class:"peut", hidden:""});
    c.libre = el("span");
    c.jauge = el("i");
    c.memoire = el("span", {class:"memoire", hidden:""}, c.libre, el("span", {class:"jauge", "aria-hidden":"true"}, c.jauge));
    c.sert = el("span", {class:"sert", hidden:""});
    c.peut = el("span", {class:"peut", hidden:""});
    c.icone = el("span", {class:"qui"}, icone(d.icone), c.nom);
    if (d.role || d.ici) c.boite.append(el("span", {class:"titres"}, ...(d.role ? [el("span", {class:"role"}, icone("centre"), el("span", {text:d.role}))] : []), c.ici));
    c.boite.append(c.icone, c.etat, c.detail, c.memoire, c.sert, c.peut);
    if (d.bouton) c.boite.append(d.bouton());
    c.racine = el("li", {}, c.boite);
    return c;
  }

  function peindre(c, d) {
    const dire = (noeud, texte) => {
      if (noeud.textContent !== texte) noeud.textContent = texte;
      noeud.hidden = !texte;
    };
    c.boite.className = "noeud" + (d.role ? " principale" : "") + (d.classe ? " " + d.classe : "");
    if (c.trait !== d.icone) c.icone.firstChild.innerHTML = TRAITS[c.trait = d.icone];
    dire(c.nom, d.nom);
    c.ici.hidden = !d.ici;
    dire(c.etat, d.etat || "");
    dire(c.detail, d.detail || "");
    c.memoire.hidden = !d.memoire;
    if (d.memoire) {
      const [libre, total] = d.memoire;
      dire(c.libre, `${mb(libre)} free of ${n(total)}` + (d.classe === "absente" && !d.ici ? " when last heard" : ""));
      c.jauge.style.width = `${total ? Math.min(100, Math.max(0, 100 * (1 - libre / total))).toFixed(1) : 0}%`;
    }
    const dit = d.classe === "absente" ? ["Once back, serves ", "Served nothing yet"] : ["Serves ", "Serves nothing yet"];
    const sert = JSON.stringify([d.sert || null, dit]);
    if (c.vus !== sert) {
      c.vus = sert;
      c.sert.replaceChildren(...(d.sert ? [el("span", {text:dit[d.sert.length ? 0 : 1]}), ...d.sert.map(v => el("b", {text:v}))] : []));
    }
    c.sert.hidden = !d.sert;
    dire(c.peut, d.peut && d.peut.length ? `${d.sert && d.sert.length ? "Can also serve" : "Can serve"} ${d.peut.join(", ")}` : "");
    if (c.boite.tagName === "BUTTON") c.boite.setAttribute("aria-expanded", String(choisie === d.cle));
    c.branche = d;
  }

  function dessinerEtoile() {
    const {centre, autour} = plan(), voulus = [centre, ...autour];
    for (const cle of Object.keys(noeuds))
      if (!voulus.some(d => d.cle === cle)) {
        noeuds[cle].racine.remove();
        delete noeuds[cle];
      }
    voulus.forEach((d, i) => {
      const c = noeuds[d.cle] || (noeuds[d.cle] = creer(d));
      peindre(c, d);
      if (liste.children[i] !== c.racine) liste.insertBefore(c.racine, liste.children[i] || null);
    });
    // Around the middle: right, left, right… each side centred on it. On a narrow screen the style ignores this.
    const droite = Math.ceil(autour.length / 2), gauche = autour.length - droite, rangs = 2 * Math.max(droite, 1);
    liste.classList.toggle("un", autour.length === 1);
    const placer = (d, colonne, ligne, hauteur) => { noeuds[d.cle].racine.style.gridArea = `${ligne} / ${colonne} / span ${hauteur}`; };
    placer(centre, gauche ? 2 : 1, 1, rangs);
    autour.forEach((d, i) => placer(d, i % 2 ? 1 : gauche ? 3 : 2, (i % 2 ? droite - gauche : 0) + 2 * Math.floor(i / 2) + 1, 2));
    liste.querySelectorAll("div.noeud button").forEach(b => { b.disabled = occupe(); });
    tracer();
  }

  // The branches, from where the cards stand.
  function tracer() {
    const cadre = etoile.getBoundingClientRect(), au = noeuds.centre;
    if (!cadre.width || !au) return;
    const place = c => {
      const b = c.boite.getBoundingClientRect();
      return {g:b.left - cadre.left, d:b.right - cadre.left, h:b.top - cadre.top, b:b.bottom - cadre.top, y:(b.top + b.bottom) / 2 - cadre.top};
    };
    const r = v => v.toFixed(1), c = place(au), etroit = vue.dataset.forme === "etroit", traits = [];
    let joint = c.b;  // on a narrow screen, where the last branch left the trunk
    for (const racine of [...liste.children].slice(1)) {
      const noeud = Object.values(noeuds).find(un => un.racine === racine);
      const p = place(noeud), d = noeud.branche;
      let chemin;
      if (etroit) {  // down along the left edge, then to the card
        const x = p.g - 18;
        chemin = `M${r(x)} ${r(d.classe === "enligne" ? c.b : joint)}V${r(p.y - 10)}Q${r(x)} ${r(p.y)} ${r(x + 10)} ${r(p.y)}H${r(p.g)}`;
        joint = p.y - 10;
      } else {
        const [a, z] = p.g > c.d ? [c.d, p.g] : [c.g, p.d], milieu = (a + z) / 2;
        chemin = `M${r(a)} ${r(c.y)}C${r(milieu)} ${r(c.y)} ${r(milieu)} ${r(p.y)} ${r(z)} ${r(p.y)}`;
      }
      traits.push([d.classe === "enligne" ? 1 : 0, d.classe, chemin]);
      if (d.occupee) traits.push([2, "passe", chemin]);
    }
    traits.sort((a, b) => a[0] - b[0]);  // where they share a stretch, the live ones on top
    const signe = JSON.stringify(traits);
    if (dessin.signe === signe) return;  // the movement along a branch is not started again
    dessin.signe = signe;
    dessin.replaceChildren(...traits.map(([, classe, chemin]) => svg("path", {class:classe, d:chemin})));
  }

  // ---------------------------------------------------------------- forms

  // One form for four things: only the fields of its mode are shown. "faire" gets what was given.
  function ouvrirMachine(o, faire) {
    $("m-titre").textContent = o.titre;
    $("m-aide").textContent = o.aide || "";
    $("m-aide").hidden = !o.aide;
    for (const champ of ["code", "adresse", "nom", "repli", "passe", "accueil"]) $(`m-${champ}-l`).hidden = !(champ in o);
    for (const champ of ["code", "adresse", "nom", "passe"]) $(`m-${champ}`).value = "";
    for (const champ of ["code", "adresse", "nom"]) $(`m-${champ}`).value = o[champ] || "";
    $("m-passe-titre").textContent = o.passe || "";
    $("m-passe").required = "passe" in o;
    document.querySelectorAll("[name=m-accueil]").forEach(r => {
      r.checked = r.value === o.accueil;
      r.onchange = () => {  // its own password is asked for with the choice that needs one
        const avec = $("m-form").elements["m-accueil"].value === "password";
        $("m-passe-l").hidden = !avec;
        $("m-passe").required = avec;
      };
    });
    if ("accueil" in o) document.querySelector("[name=m-accueil]").onchange();
    $("m-code").required = "code" in o;
    $("m-nom").required = "nom" in o && !("code" in o);
    $("m-nom-aide").textContent = "code" in o ? "optional: how the other one shows this machine" : "";
    $("m-repli-titre").textContent = o.repli || "";
    document.querySelectorAll("[name=m-repli]").forEach(r => { r.checked = r.value === (o.garde === false ? "non" : "oui"); });
    $("m-repli-qui").textContent = o.qui || "";
    let rangs = o.ordre || [];
    const ordonner = () => {
      $("m-ordre-l").hidden = !rangs.length || document.querySelector("[name=m-repli][value=non]").checked;
      const ici = rangs.findIndex(r => r.ici);
      $("m-ordre").replaceChildren(...rangs.map((r, i) => {
        const vain = ici >= 0 && i > ici, monter = outil("haut", "", {"data-cle":`monter:${r.id}`, "aria-label":`Ask ${r.nom} sooner`}, () => {
          rangs = rangs.map((un, k) => k === i - 1 ? r : k === i ? rangs[i - 1] : un);
          ordonner();
          const la = [...$("m-ordre").querySelectorAll("button")];
          (la.find(b => b.dataset.cle === `monter:${r.id}` && !b.disabled) || la.find(b => !b.disabled) || $("m-valider")).focus();
        });
        monter.disabled = !i || r.ici && i === 1;  // for this machine to come first, the model is taken back
        return el("li", vain ? {class:"inutile"} : {}, el("span", {class:"rang", text:vain ? "–" : String(i + 1)}),
          el("span", {class:"nom"}, el("b", {text:r.nom}), el("small", {text:!i ? "keeps the model in memory" : r.ici ? "answers when those above cannot"
            : vain ? `never asked: ${rangs[ici].nom} answers before` : "loads the model when it is needed"})), monter);
      }));
    };
    ordonner();
    document.querySelectorAll("[name=m-repli]").forEach(r => { r.onchange = ordonner; });
    $("m-valider").textContent = o.valider;
    $("m-erreur").hidden = true;
    $("m-form").onsubmit = ev => {
      ev.preventDefault();
      const repli = document.querySelector("[name=m-repli]:checked");
      faire({code:$("m-code").value.trim(), adresse:$("m-adresse").value.trim(), nom:$("m-nom").value.trim(),
        repli:repli && repli.value === "oui", ordre:rangs, passe:$("m-passe").value, accueil:$("m-form").elements["m-accueil"].value});
    };
    $("d-machine").showModal();
  }

  // Sends a change from the form: it stays open on a refusal, with what was typed.
  function envoyerMachine(methode, chemin, donnees) {
    $("m-erreur").hidden = true;
    changer(methode, chemin, donnees, r => {
      if (r.ok) {
        $("d-machine").close();
        return toast(r.sortie);
      }
      $("m-erreur").textContent = r.sortie;
      $("m-erreur").hidden = false;
    });
  }

  // The machines at home that allow another one to manage them, each with its button.
  const trouvees = () => (reseau.detected || []).filter(d => d.id && d.adoption);

  function prendre(d) {
    const nom = d.name || "that machine", chemin = `/api/machines/${encodeURIComponent(d.id)}/accept`;
    $("d-code").close();
    if (d.adoption !== "password") {
      toast(`Asking ${nom}…`);
      return changer("POST", chemin, {}, dire);
    }
    ouvrirMachine({titre:`Add ${nom}`, valider:"Add", passe:`Password of ${nom}`,
      aide:"The one chosen on that machine, to let another one manage it."}, donne => envoyerMachine("POST", chemin, {password:donne.passe}));
  }

  const boutonPrendre = (d, ou) => outil("plus", "Add", {"data-cle":`prendre:${ou}:${d.id}`, "aria-label":`Add ${d.name || "this machine"}`}, () => prendre(d));

  function listerTrouvees() {
    const la = trouvees();
    $("c-aucune").hidden = la.length > 0;
    $("c-ouverte").hidden = reseau.protected;
    const vues = JSON.stringify(la);
    if ($("c-trouvees").vues === vues) return;
    $("c-trouvees").vues = vues;
    $("c-trouvees").replaceChildren(...la.map(d => el("li", {}, el("span", {class:"nom"}, el("b", {text:d.name || "A machine"}),
      el("small", {text:[d.address, d.adoption === "password" ? "asks for its password" : ""].filter(Boolean).join(" · ")})), boutonPrendre(d, "code"))));
  }

  // May another machine manage this one? Kept by the gateway; the password itself is never kept.
  const ACCUEILS = {off:"Another machine needs a code to manage this one.",
    open:"Any MoaWee on your network may manage this machine, without a password.",
    password:"A MoaWee on your network that knows this machine's password may manage it."};

  function reglerAccueil() {
    ouvrirMachine({titre:"Managing this machine", valider:"Save", accueil:reseau.adoption, passe:"Its password, 12 characters at least",
      aide:"The machine that manages this one sends it work, and may load, change or close its channels."}, donne =>
      envoyerMachine("POST", "/api/machines/adoption", {mode:donne.accueil, ...(donne.accueil === "password" ? {password:donne.passe} : {})}));
  }

  function donnerUnCode() {
    changer("POST", "/api/machines/code", {}, r => {
      if (!r.ok) return toast(r.sortie, true);
      $("c-code").textContent = r.code;
      $("c-aide").textContent = `It works once, for ${n(Math.round(r.expires_in_s / 60))} minutes. If the other machine does not find this ` +
        `one, give it this address too: ${hote.adresse()}. This window closes when it has joined.`;
      listerTrouvees();
      $("d-code").showModal();
    });
  }

  function confier(m, canal) {
    const nom = nomDuModele(canal.model), ici = jaiLeModele(canal.model);
    const avant = reseau.assigned.find(a => a.model === canal.model), deja = !!avant && avant.node === m.id;
    // This machine always answers when it has the model: those under it in the list are never asked.
    // Told apart by their id: a reading made since the button was drawn gave new objects.
    const suite = avant ? ordreDe(avant).filter(x => x.id !== m.id) : [];
    const autres = reseau.machines.filter(x => x.id !== m.id && !suite.includes(x) && aLeModele(x, canal.model));
    const range = x => ({id:x.id, nom:x.name}), moi_ = {id:"", ici:true, nom:majuscule(hote.ici || "this machine")};
    ouvrirMachine({titre:`${nom} on ${m.name}`, ...(suite.length || autres.length ? {ordre:[m, ...suite].map(range).concat(ici ? [moi_] : [], autres.map(range))} : {}), valider:deja ? "Save" : "Use it there",
      aide:deja ? `${m.name} serves ${nom}.` : `${m.name} loads ${nom} and keeps it in memory.` + (ici ? " This machine stops using its own." : ""),
      repli:`When ${m.name} is away`, garde:avant ? avant.fallback : true,
      qui:suite.length || autres.length ? "In the order below: nothing is lost." : ici ? "This one: nothing is lost, and its own model is loaded when that happens."
        : "One that has this model, if there is one. This machine does not have it."},
      donne => {
        const fin = donne.ordre.findIndex(r => r.ici), ordre = donne.ordre.slice(0, fin < 0 ? undefined : fin).map(r => r.id);
        envoyerMachine("PUT", "/api/placement", {model:canal.model, node:donne.repli && ordre[0] || m.id, fallback:donne.repli,
          ...(donne.repli && ordre.length ? {then:ordre.slice(1)} : {})});
      });
  }

  // ---------------------------------------------------------------- the settings of a machine

  // What /api/action calls the settings a channel of another machine has.
  const ordreIci = (canal, [cle, valeur]) => cle === "loaded" ? {service:canal.service, action:valeur ? "on" : "off"}
    : cle === "model" ? {canal:canal.id, modele:valeur.split("|")[0], ...(valeur.includes("|") ? {voix:valeur.split("|")[1]} : {})}
    : {canal:canal.id, [{locked:"verrou", warm:"arme", off:"ferme"}[cle]]:valeur};

  // The channels of this machine, in the shape of those of another one.
  const canauxIci = () => mesCanaux().map(([id, s]) => ({id, name:s.nom, service:s.service, model:s.modele, via:s.connecte ? `${s.connecte.nom} (${s.connecte.titre})` : "",
    loaded:s.actif === true, locked:s.verrou === true, warm:s.arme === true, off:s.ferme === true, managed:s.en_place === true, connected:!s.en_place || !!s.connecte,
    measured:s.mesure || null, active:"voix" in s ? `${s.modele}|${s.voix}` : s.modele,
    choices:s.choix ? optionsDe(s).filter(o => !o.absent).map(o => ({value:o.cle, text:o.nom})) : []}));

  // The settings of a channel, here or on another machine: the same, sent through this one.
  function reglagesCanal(m, canal, un) {
    const envoyer = ordre => m.ici ? changer("POST", "/api/action", ordreIci(canal, Object.entries(ordre)[0]), dire)
      : changer("PUT", `${adresseMachine(m)}/channels/${encodeURIComponent(canal.id)}`, ordre, dire);
    const la = m.ici ? "" : " there", loin = m.online ? "" : `${m.name} is away: this waits until it is back.`;
    const clos = canal.off ? `${canal.name} is closed${la}: open it first.` : "";
    const relie = canal.connected ? `Another program serves ${canal.name} on ${m.name}: there is nothing to load or lock.` : "";
    const e = etat() || {}, muet = !m.ici || e.etats ? "" : e.passerelle === "absente" ? "The gateway is not answering" : "Needs a newer gateway";
    const bouton = (quoi, o) => {
      const b = commande(() => envoyer(o.corps));
      regler(b, {...o, raison:loin || o.raison});
      b.dataset.cle = `${quoi}:${m.id}:${canal.id}`;
      return b;
    };
    const boite = el("div", {class:"reglages"});
    const verrou = canal.locked ? `${canal.name} is locked${la}: unlock it first.` : "";
    if (canal.choices.length > 1) {
      const actif = canal.choices.find(c => c.value === canal.active);
      const choix = el("select", {"aria-label":`Model of ${canal.name} on ${m.name}`, "data-cle":`modele:${m.id}:${canal.id}`},
        ...(actif ? [] : [el("option", {value:"", disabled:"", text:"Choose a model"})]), ...canal.choices.map(c => el("option", {value:c.value, text:c.text})));
      choix.value = choix.dataset.lu = actif ? canal.active : "";
      choix.empeche = !!loin;
      const valider = el("button", {class:"primaire", text:"Choose", type:"button", "data-cle":`choisir:${m.id}:${canal.id}`});
      valider.onclick = () => choix.value === choix.dataset.lu ? toast(`${actif ? actif.text : "Nothing"} is already chosen for ${canal.name}${la}.`)
        : envoyer({model:choix.value});
      boite.append(el("div", {class:"ligne"}, choix, empecher(valider, loin || (m.ici ? verrou : ""))));
    }
    boite.append(el("div", {class:"commandes quatre", role:"group", "aria-label":`${canal.name} on ${m.name}`},
      bouton("charger", {icone:"marche", texte:canal.loaded ? "Unload" : "Load", nom:`${canal.loaded ? "Unload" : "Load"} ${canal.name} on ${m.name}`,
        classe:canal.loaded ? "marche" : "arret", corps:{loaded:!canal.loaded},
        raison:m.ici && canal.loaded ? verrou : relie || clos || (!canal.managed ? `${m.name} does not start this engine itself.` : "") || (canal.loaded ? verrou : ""),
        bulle:canal.loaded ? "Free its memory. The next request loads it again." : "Load it now."}),
      bouton("verrouiller", {icone:canal.locked ? "ferme" : "ouvert", texte:"Lock", nom:`Lock ${canal.name} on ${m.name}`, presse:canal.locked,
        corps:{locked:!canal.locked}, raison:muet || (canal.locked ? "" : relie || clos), bulle:canal.locked ? "Locked. Click to unlock."
          : "Never unload it to make room for another."}),
      bouton("garder", {icone:"flamme", texte:"Keep warm", nom:`Keep ${canal.name} warm on ${m.name}`, presse:canal.warm,
        corps:{warm:!canal.warm}, raison:muet || (canal.warm ? "" : relie || clos), bulle:canal.warm ? "Kept warm. Click to switch off."
          : "Load it when that machine starts, and again whenever it fits."}),
      bouton("fermer", {icone:canal.off ? "sens" : "porte", texte:canal.off ? "Open" : "Close", nom:`${canal.off ? "Open" : "Close"} ${canal.name} on ${m.name}`,
        presse:canal.off, corps:{off:!canal.off}, raison:muet || (canal.off ? "" : verrou),
        bulle:canal.off ? "Closed: it holds no memory and serves nothing. Click to open it." : "Unload it, and send it nothing until you open it again."})));
    if (un) boite.append(el("div", {class:"ligne"},
      el("p", {class:"doux", text:`While ${m.name} is away, ${relais(un)}.`}),
      outil("crayon", "Change", {"data-cle":`relais:${m.id}:${canal.id}`,
        "aria-label":`Change what happens to ${canal.name} while ${m.name} is away`}, () => confier(m, canal))));
    if (canal.off && un) boite.append(el("p", {class:"doux", text:un.fallback ? `Meanwhile, ${relais(un)}.`
      : `Requests for ${nomDuModele(canal.model)} are refused meanwhile: open it, or take it back.`}));
    return boite;
  }

  const fait = (titre, valeur) => el("div", {}, el("dt", {text:titre}), el("dd", {text:valeur}));
  // The load says how many cores are asked for: above their number, work waits.
  const charge = (load, cores) => load === null || load === undefined || !cores ? []
    : [fait("Processor load", `${n(Math.round(100 * load / cores))}%` + (load > cores ? " · overloaded" : ""))];
  const libre = (dispo, total) => fait("Memory free", !total ? "—" : typeof dispo === "number" ? `${n(dispo)} of ${mb(total)}` : `— of ${mb(total)}`);

  // A channel in the settings of a machine: what it runs, and its settings once unfolded. "bouton" gives or takes back its work.
  function ligneCanal(m, canal, details, enPlus, un) {
    const cle = `${m.id}:${canal.id}`, ouvert = deplies.has(cle);
    const plus = outil("curseurs", "Settings", {"data-cle":`regler:${cle}`, "aria-expanded":String(ouvert),
      "aria-label":`Settings of ${canal.name} on ${m.name}`}, () => {
      if (!deplies.delete(cle)) deplies.add(cle);
      afficher(true);
    });
    return el("li", {}, el("span", {class:"nom"}, el("b", {text:canal.name}), document.createTextNode(` · ${canal.via || nomDuModele(canal.model)}`),
      el("small", {text:details.filter(Boolean).join(" · ")})), ...enPlus(plus), ...(ouvert ? [reglagesCanal(m, canal, un)] : []));
  }

  const fiche = (m, os, classe, etat, outils, ...reste) => el("article", {class:"carte connexion " + classe, "data-id":m.id},
    el("header", {}, el("div", {class:"sonnom"}, el("span", {class:"point"}), el("h3", {text:m.name}), el("span", {class:"etat", text:etat})),
      ...(os ? [el("span", {class:"moteur", text:os})] : []), ...(outils.length ? [el("div", {class:"outils"}, ...outils)] : [])), ...reste);

  function carteMachine(m) {
    const quoi = [SYSTEMES[m.os] || m.os, m.cores ? pluriel(m.cores, "core") : ""].filter(Boolean).join(" · ");
    const lignes = m.channels.map(canal => {
      const un = reseau.assigned.find(a => a.node === m.id && a.model === canal.model), nom = nomDuModele(canal.model);
      const bouton = un
        ? outil("relance", "Take it back", {"data-cle":`rendre:${m.id}:${canal.id}`, "aria-label":`Take ${nom} back from ${m.name}`},
            () => changer("PUT", "/api/placement", {model:canal.model, node:null}, dire))
        : empecher(outil("prise", "Use it there", {"data-cle":`confier:${m.id}:${canal.id}`, "aria-label":`Use ${nom} on ${m.name}`,
            title:`Requests for ${canal.name} go to ${m.name}`}, () => confier(m, canal)),
            !m.online ? `${m.name} is away: this waits until it is back.` : canal.off ? `${canal.name} is closed there: open it first.` : "");
      return ligneCanal(m, {...canal, active:canal.model, choices:canal.own.map(id => ({value:id, text:nomDuModele(id)}))},
        // Its machine says what it holds every 10 s: just after the choice, nothing is claimed.
        [canal.past ? "" : canal.off ? "closed" : canal.loaded ? "in memory" : un ? "" : "not loaded", canal.locked ? "locked" : "", canal.warm ? "kept warm" : "",
          mesureDite(canal.measured).replace(" here", ""), un ? `while it is away, ${relais(un)}` : rangDe(m, canal.model) ? `${ordinal(rangDe(m, canal.model))} in line` : ""],
        plus => [...(un && m.online ? [el("span", {class:"puce", text:"in use"})] : []), plus, bouton], un);
    });
    return fiche(m, quoi, m.online ? "repond" : "muet", m.online ? "online" + delai(m) : "away",
      [outil("crayon", "Rename", {"data-cle":`nommer:${m.id}`, "aria-label":`Rename ${m.name}`}, () =>
        ouvrirMachine({titre:`Rename ${m.name}`, valider:"Rename", nom:m.name}, donne =>
          envoyerMachine("PUT", adresseMachine(m), {name:donne.nom}))),
      outil("corbeille", "Remove", {"data-cle":`oter:${m.id}`, "aria-label":`Remove ${m.name}`}, () =>
        poserQuestion(`Remove ${m.name}?`, "Its key stops working at once, and this machine serves its own models again. " +
          "It can be added again.", "Remove", () => changer("DELETE", adresseMachine(m), undefined, dire)))],
      ...(m.online ? [] : [el("p", {class:"loin", text:`Away, ${dernierSigne(m)}. Below is the last that is known of it; what is greyed waits until it is back.`})]),
      el("dl", {class:"faits k"}, libre(m.memory_free_mb, m.memory_mb),
        ...(m.online ? charge(m.load, m.cores) : []), ...(m.online && m.requests !== null ? [fait("Requests now", n(m.requests))] : []), fait("Joined", m.joined || "—")),
      lignes.length ? el("ul", {class:"confies"}, ...lignes) : el("p", {class:"doux", text:m.online ? "It serves no channel." : "Its channels are not known until it is back."}));
  }

  // This machine: its own channels, set through the panel as everywhere on the page.
  function carteIci() {
    const e = etat(), m = {ici:true, id:"ici", name:monNom(), online:true}, s = (e || {}).systeme || {};
    const lignes = canauxIci().map(canal => {
      const confie = canal.via ? null : confieDe({modele:canal.model});
      return ligneCanal(m, canal, [confie ? `served by ${confie.nom} now` + (confie.repli ? confie.apres : "") : "",
        canal.off ? "closed" : canal.connected ? "served through a connection" : canal.loaded ? "in memory" : "not loaded",
        canal.locked ? "locked" : "", canal.warm ? "kept warm" : "", canal.measured ? mesureDite(canal.measured).replace(" here", "") : ""],
        plus => [plus, ...(confie ? [outil("relance", "Take it back", {"data-cle":`reprendre:${canal.id}`, "aria-label":`Take ${nomDuModele(canal.model)} back from ${confie.nom}`},
          () => changer("PUT", "/api/placement", {model:canal.model, node:null}, dire))] : [])]);
    });
    return fiche(m, s.coeurs ? pluriel(s.coeurs, "core") : "", "repond", hote.ici || "this machine",
      hote.canaux ? [outil("curseurs", "All about its channels", {"data-cle":"canaux", title:"Their cards on this page: restart, voices, connected models, benchmark"}, () => {
        if (volet.modal) volet.close();
        hote.canaux();
      })] : [],
      ...(e && e.memoire ? [el("dl", {class:"faits k"}, libre(e.memoire.dispo, e.memoire.total), ...charge((s.charge || [])[0], s.coeurs))] : []),
      lignes.length ? el("ul", {class:"confies"}, ...lignes) : el("p", {class:"doux", text:e ? "No channel is set up on this machine." : "Its channels are being read…"}));
  }

  // On the page of a machine that works for another: that other one, as far as it is known here.
  function carteHote() {
    const h = reseau.host, bien = h.status === "online", nom = h.name || "the main machine";
    return fiche({id:"centre", name:nom}, "", bien ? "repond" : "muet", bien ? "connected" : h.status || "not connected",
      [outil("corbeille", "Leave", {"data-cle":"quitter", "aria-label":`Leave ${nom}`}, () =>
        poserQuestion(`Leave ${nom}?`, "This machine stops doing its work. It can join again with a new code.", "Leave", () =>
          changer("POST", "/api/machines/leave", {}, dire)))],
      ...(h.error ? [el("p", {class:"alerte", text:h.error})] : []),
      el("dl", {class:"faits k"}, fait("Address", h.address || "—")),
      el("p", {class:"doux", text:`This machine works for ${nom}: the apps talk to it, and it passes requests on. Its settings and the other machines are on its own page.`}));
  }

  function dessinerVolet(force) {
    if (choisie === null) return;
    const m = reseau.machines.find(m => m.id === choisie);
    const connu = choisie === "centre" || (choisie === "ici" ? !!reseau.host : !!m);
    if (!connu) return volet.close();  // it was removed
    const loin = choisie === "centre" && reseau.host, ici = !m && !loin, e = etat();
    const donnees = JSON.stringify([choisie, occupe(), loin || m || [reseau.name, e && [e.canaux, e.memoire, e.systeme, e.etats, e.passerelle]], reseau.assigned,
      reseau.machines.map(m => [m.id, m.name]), Object.values((e || {}).canaux || {}).map(s => s.modeles)]);
    // Drawn again when what it shows changed, never under a list being read.
    const actif = document.activeElement, dedans = corps.contains(actif);
    if (!force && (donnees === peint || (dedans && actif.tagName === "SELECT"))) return;
    peint = donnees;
    const cle = dedans ? actif.dataset.cle : actif === document.body ? perdu : null;
    const choix = [...corps.querySelectorAll("select[data-cle]")].filter(s => s.value !== s.dataset.lu).map(s => [s.dataset.cle, s.value]);
    corps.replaceChildren(loin ? carteHote() : m ? carteMachine(m) : carteIci());
    volet.setAttribute("aria-label", `Settings of ${loin ? loin.name : m ? m.name : monNom()}`);
    corps.querySelectorAll("button, select").forEach(b => { b.disabled = occupe() || b.empeche === true; });
    const retrouver = cle => [...corps.querySelectorAll("[data-cle]")].find(noeud => noeud.dataset.cle === cle);
    for (const [sa, valeur] of choix) {  // a choice being made is kept
      const s = retrouver(sa);
      if (s && [...s.options].some(o => o.value === valeur)) s.value = valeur;
    }
    // The focus comes back to the control that had it, after the change that disabled it too.
    const meme = cle && retrouver(cle);
    if (meme) meme.focus({preventScroll:true});
    perdu = meme && document.activeElement !== meme ? cle : null;
  }

  function ouvrir(cle) {
    const change = choisie !== cle;
    choisie = cle;
    perdu = null;
    if (change) corps.replaceChildren();
    dessinerVolet(true);
    montrer();
    dessinerEtoile();
    if (vue.dataset.forme === "moyen") volet.scrollIntoView({block:"nearest"});
  }

  // Beside the star or under it, the star can still be used; on a phone the settings take the whole screen.
  function montrer() {
    const modal = vue.dataset.forme === "etroit";
    if (volet.open && volet.modal !== modal) volet.close();
    vue.classList.add("ouverte");
    if (volet.open) return;
    volet.modal = modal;
    if (modal) {
      volet.showModal();
      if (toasts) volet.append(toasts);  // what is above the page hides them otherwise
    } else {
      if (toasts && volet.contains(toasts)) document.body.append(toasts);
      volet.show();
    }
    volet.scrollTop = 0;
  }

  volet.addEventListener("close", () => {
    if (volet.open) return;  // shown again at once, in its other shape
    if (toasts && volet.contains(toasts)) document.body.append(toasts);
    const quitte = choisie;
    choisie = null;
    vue.classList.remove("ouverte");
    if (!reseau) return;
    dessinerEtoile();
    // Back to the card it came from, or to the middle when that machine is gone.
    if (document.activeElement === document.body || volet.contains(document.activeElement))
      (noeuds[quitte] || noeuds.centre).boite.focus({preventScroll:true});
  });
  document.addEventListener("keydown", ev => {  // over the whole screen, the browser does it
    if (ev.key === "Escape" && volet.open && !volet.modal && !ev.defaultPrevented && !document.querySelector("dialog:modal")) volet.close();
  });

  // ---------------------------------------------------------------- the section

  // "force": after an action, or a click that changes what is unfolded.
  function afficher(force) {
    if (!reseau) return;
    const ok = reseau.status === "ok";
    $("sansmachines").hidden = ok;
    $("sansmachines").textContent = ok ? "" : reseau.message;
    // A machine has others that work for it, or works for one: never both.
    $("m-ajouter").hidden = !ok || !!reseau.host;
    $("m-rejoindre").hidden = !ok || reseau.role !== "standalone";
    $("m-ajouter").disabled = $("m-rejoindre").disabled = occupe();
    if ($("d-code").open) listerTrouvees();
    const la = reseau.machines.filter(m => m.online).length;
    $("reliees").textContent = reseau.machines.length ? `${n(la)} of ${n(reseau.machines.length)} online` : "";
    vue.hidden = !reseau.role;  // nothing was ever read
    if (vue.hidden) return;
    vue.classList.toggle("perimee", !ok);
    const accueil = ok && reseau.role !== "host" && ACCUEILS[reseau.adoption] || "";
    $("m-accueillir").hidden = !accueil;
    $("m-accueillir").firstChild.textContent = accueil;
    $("m-accueillir").lastChild.disabled = occupe();
    dessinerEtoile();
    dessinerVolet(force);
  }

  // Three shapes, from the room there is: the settings beside the star, under it, or over the whole of a narrow screen.
  function mesurer() {
    const large = racine.clientWidth;
    if (!large) return;
    const forme = large >= 1040 ? "large" : large >= 640 ? "moyen" : "etroit";
    if (vue.dataset.forme !== forme) {
      vue.dataset.forme = forme;
      if (volet.open) montrer();
    }
    tracer();
  }

  $("m-accueillir").append(el("span", {class:"doux"}), outil("crayon", "Change", {"data-cle":"accueil", "aria-label":"Change who may manage this machine"}, reglerAccueil));
  $("volet").querySelector(".volet-haut").append(outil("croix", "Close", {id:"v-fermer", "data-libre":""}, () => volet.close()));
  $("m-ajouter").prepend(icone("plus"));
  $("m-rejoindre").prepend(icone("prise"));
  $("m-ajouter").onclick = donnerUnCode;
  $("m-rejoindre").onclick = () => ouvrirMachine({titre:"Join another machine", valider:"Join", code:"", adresse:"", nom:"",
    aide:"This machine will do part of the other one's work. On the other one, choose Add a machine to get a code."}, donne =>
    envoyerMachine("POST", "/api/machines/join", {code:donne.code, address:donne.adresse, name:donne.nom}));
  $("m-annuler").onclick = () => $("d-machine").close();
  $("c-fermer").onclick = () => $("d-code").close();
  $("d-code").addEventListener("close", () => { $("c-code").textContent = ""; });
  $("q-non").onclick = () => $("question").close();
  const oeil = new ResizeObserver(mesurer);
  oeil.observe(racine);
  oeil.observe(liste);
  mesurer();
  // Every 10 s, every 2 s while a code is shown.
  setInterval(() => { if ($("d-code").open || hote.visible() && Date.now() - lues > 9000) rafraichir(); }, 2000);

  return {rafraichir, afficher, confieDe, commande, regler, poserQuestion, get reseau() { return reseau; },
    // Another server is asked from now on: nothing of the last one stays.
    oublier() {
      reseau = null;
      lue = ++demandes;
      vue.hidden = true;
      if (volet.open) volet.close();
    }};
}

return {monter, el, icone, outil, n, mb, majuscule, pluriel, mesureDite, optionsDe, sorte};
})();
