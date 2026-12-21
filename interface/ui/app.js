"use strict";

const { invoke, Channel } = window.__TAURI__.core;
const $ = id => document.getElementById(id);
// Dans l'ordre d'affichage.
const NOMS = { transcription: "Transcription", plamo: "Traduction", chat: "Discussion", voix: "Voix" };
// Langues que les voix savent dire.
const LANGUES_VOIX = ["fr", "en", "es", "de", "it", "nl", "pl", "vi", "zh", "ja", "ko", "ar"];

let serveur = localStorage.getItem("serveur") || "orangepizero3w.local";

// ---------------------------------------------------------------- appels

const passerelle = (methode, chemin, corps) =>
  invoke("appel", { serveur, cible: "passerelle", methode, chemin, corps });
const panneau = (methode, chemin, corps) =>
  invoke("appel", { serveur, cible: "panneau", methode, chemin, corps });

function flux(chemin, corps, recevoir) {
  const canal = new Channel();
  canal.onmessage = recevoir;
  return invoke("flux", { serveur, chemin, corps, canal });
}

/** Une réponse de modèle de texte, morceau par morceau ; rend le texte entier. */
async function ecrire(demande, sur_texte) {
  let texte = "";
  await flux("/v1/chat/completions", { ...demande, stream: true }, evenement => {
    const morceau = evenement.choices?.[0]?.delta?.content;
    if (!morceau) return;
    texte += morceau;
    sur_texte(texte, morceau);
  });
  return texte;
}

function toast(texte, erreur) {
  const t = document.createElement("div");
  t.className = "toast" + (erreur ? " erreur" : "");
  t.textContent = texte;
  $("toasts").append(t);
  setTimeout(() => t.remove(), erreur ? 10000 : 5000);
}

async function copier(texte) {
  if (!texte.trim()) return toast("rien à copier");
  try {
    await navigator.clipboard.writeText(texte);
    toast("copié");
  } catch (erreur) {
    toast("copie impossible : " + erreur, true);
  }
}

/** Interrupteur gardé d'une ouverture à l'autre ; rend « est-il actif ? ». */
function bascule(bouton, cle, eteint) {
  const regler = actif => {
    bouton.setAttribute("aria-checked", actif);
    bouton.querySelector("use").setAttribute("href", actif ? "#i-voix" : "#i-voix-off");
    localStorage.setItem(cle, actif ? "1" : "");
  };
  regler(localStorage.getItem(cle) === "1");
  bouton.onclick = () => {
    const actif = bouton.getAttribute("aria-checked") !== "true";
    regler(actif);
    if (!actif && eteint) eteint();
  };
  return () => !bouton.disabled && bouton.getAttribute("aria-checked") === "true";
}

/** Ce qu'un modèle « pense » (<think>…</think>) ne s'affiche ni ne se lit. */
const sansPensee = t => t.replace(/<think>[^]*?(?:<\/think>|$)/g, "").replace(/<\/?think>/g, "");

// ---------------------------------------------------------------- vues

function vue(nom) {
  document.querySelectorAll("nav button").forEach(b => b.classList.toggle("actif", b.dataset.vue === nom));
  document.querySelectorAll("main > section").forEach(s => s.hidden = s.id !== "vue-" + nom);
  if (nom === "discussion" && !$("modelechat").options.length) chargerModeles();
}
document.querySelectorAll("nav button").forEach(b => b.onclick = () => vue(b.dataset.vue));

// ---------------------------------------------------------------- état

const historique = [];
let occupe = false;   // une action sur un service est en cours
let cartes = "";

function courbe(points) {
  if (points.length < 2) return "";
  return points.map((p, i) =>
    `${(i * 300 / (points.length - 1)).toFixed(1)},${(56 - 52 * p / 100).toFixed(1)}`).join(" ");
}

let lecture = false;
async function rafraichir() {
  if (lecture) return;
  lecture = true;
  const vise = serveur;
  try {
    const e = await panneau("GET", "/api/etat");
    if (vise === serveur) afficher(e);
  } catch (erreur) {
    if (vise !== serveur) return;
    $("liaison").classList.remove("ok");
    $("pilule").textContent = "serveur injoignable";
    $("pilule").title = String(erreur);
    $("services").innerHTML = "";
    cartes = "";
    const carte = document.createElement("div");
    carte.className = "carte";
    carte.textContent = String(erreur);
    $("services").append(carte);
  } finally {
    lecture = false;
  }
}

function afficher(e) {
  const util = e.memoire.total - e.memoire.dispo;
  const pct = Math.round(100 * util / e.memoire.total);
  historique.push(pct);
  if (historique.length > 120) historique.shift();
  $("liaison").classList.add("ok");
  $("pilule").textContent = `${e.memoire.dispo} Mo libres`;
  $("pilule").title = serveur;
  $("voixserveur").textContent = e.voix;
  if (document.activeElement !== $("choixvoix")) $("choixvoix").value = e.voix;
  $("modele").textContent = e.services.chat.actif ? e.modele.replace(/\.gguf$/, "") : "aucun";

  const nouvelles = Object.keys(NOMS).map(nom => [nom, e.services[nom]]).filter(([, s]) => s).map(([nom, s]) => `
    <div class="carte">
      <h3><span class="point ${s.actif ? "ok" : ""}"></span>${NOMS[nom]}</h3>
      <div class="det">${s.actif ? "en marche" : s.auto ? "éteint" : "désactivé"}${s.rss ? ` · ${Number(s.rss)} Mo` : ""} · démarrage : ${s.auto ? "oui" : "non"}</div>
      <div class="boutons">
        <button ${s.actif ? "disabled" : ""} data-service="${nom}" data-action="on">Allumer</button>
        <button ${s.actif ? "" : "disabled"} data-service="${nom}" data-action="off">Éteindre</button>
        <button data-service="${nom}" data-action="redemarrer">Redémarrer</button>
        <button ${s.auto ? "disabled" : ""} data-service="${nom}" data-action="activer">Activer</button>
        <button ${s.auto ? "" : "disabled"} data-service="${nom}" data-action="desactiver">Désactiver</button>
      </div>
    </div>`).join("");
  // Ne redessiner que si quelque chose change : sinon un clic peut tomber entre deux.
  if (!occupe && nouvelles !== cartes) {
    cartes = nouvelles;
    $("services").innerHTML = nouvelles;
  }

  $("memgros").innerHTML = `${pct} <small>% de ${Number(e.memoire.total)} Mo</small>`;
  $("memdet").textContent = `${util} Mo utilisées · ${e.memoire.dispo} Mo libres`;
  $("courbe").innerHTML =
    `<polyline points="${courbe(historique)}" fill="none" stroke="#3fb68b" stroke-width="2"/>`;
  $("swapdet").textContent = `swap : ${e.memoire.swap_util} / ${e.memoire.swap_total} Mo`;
  const s = e.systeme;
  $("sysdet").textContent =
    `température : ${s.temp === null ? "?" : s.temp + " °C"}\n` +
    `charge : ${s.charge.map(c => c.toFixed(2)).join(" / ")}\n` +
    `allumé depuis : ${Math.floor(s.uptime / 3600)} h ${Math.floor(s.uptime % 3600 / 60)} min`;
}

async function agir(corps) {
  occupe = true;
  document.querySelectorAll("#vue-etat button").forEach(b => b.disabled = true);
  try {
    const r = await panneau("POST", "/api/action", corps);
    toast(r.sortie || (r.ok ? "fait" : "échec"), !r.ok);
  } catch (erreur) {
    toast(String(erreur), true);
  } finally {
    occupe = false;
    cartes = "";
    document.querySelectorAll("#vue-etat > .haut button, #choisirvoix").forEach(b => b.disabled = false);
    rafraichir();
  }
}

$("services").onclick = e => {
  const b = e.target.closest("button[data-service]");
  if (!b) return;
  const { service, action } = b.dataset;
  if (action === "desactiver" &&
      !confirm(`${NOMS[service]} restera éteint même après redémarrage. Continuer ?`)) return;
  agir({ service, action });
};
document.querySelectorAll("[data-tout]").forEach(b =>
  b.onclick = () => agir({ service: "tout", action: b.dataset.tout }));
$("choisirvoix").onclick = () => agir({ service: "voix", choisir: $("choixvoix").value });

// ---------------------------------------------------------------- voix

const file = [];          // phrases en attente d'être jouées
let tour = 0;             // « Couper la voix » change de tour : ce qui reste de l'ancien est jeté
let demandes = Promise.resolve();
let attendues = 0;
let son = null;

function boutonsStop() {
  const actif = attendues > 0 || son !== null || file.length > 0;
  document.querySelectorAll(".stop").forEach(b => b.hidden = !actif);
}

function couperVoix() {
  tour++;
  file.length = 0;
  if (son) son.pause(), son.fini();
  boutonsStop();
}
document.querySelectorAll(".stop").forEach(b => b.onclick = couperVoix);

async function jouer() {
  if (son) return;
  while (file.length) {
    const audio = new Audio(URL.createObjectURL(file.shift()));
    son = audio;
    boutonsStop();
    // play() rend la main au début de la lecture : attendre la fin avant la phrase suivante.
    await new Promise(fin => {
      audio.fini = fin;
      audio.onended = audio.onerror = fin;
      audio.play().catch(fin);
    });
    URL.revokeObjectURL(audio.src);
  }
  son = null;
  boutonsStop();
}

/** Met un texte dans la file de lecture ; les demandes partent l'une après l'autre. */
function dire(texte, reglages = {}) {
  if (!/[\p{L}\p{N}]/u.test(texte)) return;
  const monTour = tour;
  attendues++;
  boutonsStop();
  demandes = demandes.then(async () => {
    if (monTour !== tour) return;
    await flux("/v1/audio/speech",
      { ...reglages, input: texte, response_format: "opus", stream_format: "sse" },
      evenement => {
        if (monTour !== tour || evenement.type !== "speech.audio.delta") return;
        const octets = Uint8Array.from(atob(evenement.audio), c => c.charCodeAt(0));
        file.push(new Blob([octets], { type: "audio/ogg" }));
        jouer();
      });
  }).catch(erreur => toast("voix : " + erreur, true))
    .finally(() => { attendues--; boutonsStop(); });
}

$("lire").onclick = () => {
  const texte = $("alire").value.trim();
  if (!texte) return;
  couperVoix();
  const voix = $("voixlire").value;
  dire(texte, { speed: Number($("vitesse").value), ...(voix && { voice: voix }) });
};

// ---------------------------------------------------------------- discussion

const messages = [];
let repond = false;
let discussion = 0;       // « Nouvelle discussion » abandonne la réponse en cours

async function chargerModeles() {
  try {
    const liste = await passerelle("GET", "/v1/models");
    const choix = $("modelechat");
    choix.innerHTML = "";
    for (const m of liste.data.filter(m => m.role === "discussion"))
      choix.add(new Option(m.id + (m.lourd ? " (gros)" : ""), m.id));
    const garde = localStorage.getItem("modeleChat");
    if ([...choix.options].some(o => o.value === garde)) choix.value = garde;
    aideChat();
  } catch (erreur) {
    toast(String(erreur), true);
  }
}

const voixChat = bascule($("chatvoix"), "voixChat", () => couperVoix());
const voixTrad = bascule($("tradvoix"), "voixTrad", () => couperVoix());

function aideChat() {
  const lourd = $("modelechat").selectedOptions[0]?.text.endsWith("(gros)");
  // La voix ne tient pas en mémoire à côté d'un gros modèle : elle le déchargerait.
  $("chatvoix").disabled = lourd;
  $("chatvoix").title = lourd
    ? "Pas de voix avec un gros modèle : il prend toute la mémoire."
    : "La voix du serveur lit la réponse phrase par phrase. Elle se charge à la première phrase.";
  $("aidechat").textContent = lourd
    ? "Un gros modèle se charge seul : la dictée et la voix s'arrêtent le temps de discuter."
    : "";
}
$("modelechat").onchange = () => {
  localStorage.setItem("modeleChat", $("modelechat").value);
  aideChat();
};

function bulle(texte, classe) {
  const d = document.createElement("div");
  d.className = "bulle " + classe;
  d.textContent = texte;
  $("chat").append(d);
  d.scrollIntoView({ block: "end" });
  return d;
}

// Une phrase finie : ponctuation suivie d'un blanc, ou retour à la ligne (pas « 3.5 »).
const PHRASE = /^[^]*?(?:[.!?…]+[»”")\]]*(?=\s)|[。！？]|\n)/;

async function envoyer() {
  const texte = $("saisie").value.trim();
  if (!texte || repond) return;
  if (!$("modelechat").value) await chargerModeles();
  if (!$("modelechat").value) return;
  repond = true;
  $("envoyer").disabled = true;
  $("saisie").value = "";
  couperVoix();
  bulle(texte, "moi");
  messages.push({ role: "user", content: texte });
  const attente = bulle("…", "lui");
  const ici = discussion;
  let dit = 0;          // ce qui est déjà parti vers la voix, dans le texte nettoyé
  const lireLaSuite = (propre, fin) => {
    if (!voixChat()) { dit = propre.length; return; }   // coupée en route : on reprend à la phrase suivante
    let reste = propre.slice(dit), m;
    while ((m = reste.match(PHRASE))) {
      dire(m[0].trim());
      dit += m[0].length;
      reste = reste.slice(m[0].length);
    }
    if (fin) dire(reste.trim());
  };
  try {
    const reponse = sansPensee(await ecrire(
      { model: $("modelechat").value, messages, max_tokens: 400 },
      entier => {
        if (ici !== discussion) return;
        const propre = sansPensee(entier);
        attente.textContent = propre || "…";
        attente.scrollIntoView({ block: "end" });
        lireLaSuite(propre, false);
      })).trim();
    if (ici !== discussion) return;
    attente.textContent = reponse || "(réponse vide)";
    messages.push({ role: "assistant", content: reponse });
    lireLaSuite(reponse, true);
  } catch (erreur) {
    if (ici !== discussion) return;
    attente.className = "bulle err";
    attente.textContent = String(erreur);
    messages.pop();   // la question sans réponse ne reste pas dans l'historique
    $("saisie").value = texte;
  } finally {
    repond = false;
    $("envoyer").disabled = false;
    rafraichir();
  }
}
$("envoyer").onclick = envoyer;
$("saisie").onkeydown = e => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) e.preventDefault(), envoyer();
};
$("nouvelle").onclick = () => {
  discussion++;
  messages.length = 0;
  $("chat").innerHTML = "";
  couperVoix();
};

// ---------------------------------------------------------------- traduction

let traduit = false;
async function traduire() {
  const texte = $("source").value.trim();
  if (!texte || traduit) return;
  traduit = true;
  $("traduire").disabled = true;
  couperVoix();
  const sortie = $("resultat");
  const langue = $("langtrad").value;
  sortie.className = "sortie";
  sortie.textContent = "…";
  try {
    const resultat = await ecrire(
      { model: "traduction:" + langue, messages: [{ role: "user", content: texte }] },
      entier => sortie.textContent = entier);
    sortie.textContent = resultat.trim();
    if (voixTrad() && LANGUES_VOIX.includes(langue)) dire(resultat.trim(), { lang: langue });
  } catch (erreur) {
    sortie.className = "sortie err";
    sortie.textContent = String(erreur);
  } finally {
    traduit = false;
    $("traduire").disabled = false;
    rafraichir();
  }
}
$("traduire").onclick = traduire;
$("source").onkeydown = e => {
  if (e.key === "Enter" && e.ctrlKey) e.preventDefault(), traduire();
};
$("copiertrad").onclick = () => copier($("resultat").classList.contains("err") ? "" : $("resultat").textContent);

// ---------------------------------------------------------------- micro

// Un clic commence l'écoute, un clic l'arrête et envoie à la transcription ; Échap annule.
// Pendant l'écoute le bouton devient « Arrêter » avec la durée, et la barre montre le son.
let prise = null;   // l'enregistrement en cours

function etatMicro(bouton, etat, texte) {
  bouton.dataset.etat = etat;
  bouton.querySelector(".lib").textContent = texte;
  bouton.querySelector("use").setAttribute("href",
    etat === "ecoute" ? "#i-stop" : etat === "attente" ? "#i-attente" : "#i-micro");
  bouton.title = etat === "ecoute" ? "Clic : arrêter et transcrire. Échap : annuler."
    : etat === "attente" ? "" : "Clic : commencer à parler.";
}
document.querySelectorAll("button.micro").forEach(b => etatMicro(b, "", "Parler"));

const duree = ms => { const s = Math.floor(ms / 1000); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };

async function microDebut(bouton) {
  const p = prise = { bouton, cible: bouton.dataset.cible, blocs: [], debut: performance.now() };
  etatMicro(bouton, "ecoute", "Arrêter 0:00");
  try {
    p.flux = await navigator.mediaDevices.getUserMedia({ audio: true });
    p.contexte = new AudioContext({ sampleRate: 16000 });   // ce que le serveur attend
    await p.contexte.audioWorklet.addModule("capture.js");
    await p.contexte.resume();
  } catch (erreur) {
    fermer(p);
    prise = null;
    return toast("micro indisponible : " + erreur.message, true);
  }
  if (p.fini) return fermer(p);   // annulé pendant que le micro s'ouvrait
  const noeud = new AudioWorkletNode(p.contexte, "capture", { channelCount: 1, channelCountMode: "explicit" });
  const barre = bouton.closest("section").querySelector(".niveau");
  barre.classList.add("visible");
  let niveau = 0;
  noeud.port.onmessage = e => {
    p.blocs.push(e.data);
    let max = 0;
    for (let i = 0; i < e.data.length; i += 16) max = Math.max(max, Math.abs(e.data[i]));
    niveau = Math.max(niveau * 0.9, max);
    barre.firstElementChild.style.width = Math.min(100, niveau * 500) + "%";
  };
  p.contexte.createMediaStreamSource(p.flux).connect(noeud);
  noeud.connect(p.contexte.destination);   // sortie muette : le nœud ne fait que copier
  p.horloge = setInterval(() => etatMicro(bouton, "ecoute", "Arrêter " + duree(performance.now() - p.debut)), 250);
  p.pret = true;
  if (p.fin) microFin();    // arrêté pendant que le micro s'ouvrait
}

function fermer(p) {
  clearInterval(p.horloge);
  p.flux?.getTracks().forEach(t => t.stop());
  p.contexte?.close();
  etatMicro(p.bouton, "", "Parler");
  p.bouton.closest("section").querySelector(".niveau").classList.remove("visible");
}

function microAnnuler() {
  const p = prise;
  if (!p) return;
  prise = null;
  p.fini = true;
  if (p.pret) fermer(p);
  toast("écoute annulée");
}

function wav(blocs, taux) {
  let max = 0;
  for (const b of blocs) for (const v of b) max = Math.max(max, Math.abs(v));
  if (max < 0.002) return null;
  const gain = max < 0.5 ? Math.min(10, 0.7 / max) : 1;   // un micro faible est remonté
  const total = blocs.reduce((n, b) => n + b.length, 0);
  const vue = new DataView(new ArrayBuffer(44 + total * 2));
  const texte = (o, s) => { for (let k = 0; k < s.length; k++) vue.setUint8(o + k, s.charCodeAt(k)); };
  texte(0, "RIFF"); vue.setUint32(4, 36 + total * 2, true); texte(8, "WAVE");
  texte(12, "fmt "); vue.setUint32(16, 16, true); vue.setUint16(20, 1, true); vue.setUint16(22, 1, true);
  vue.setUint32(24, taux, true); vue.setUint32(28, taux * 2, true); vue.setUint16(32, 2, true);
  vue.setUint16(34, 16, true); texte(36, "data"); vue.setUint32(40, total * 2, true);
  let o = 44;
  for (const b of blocs) for (const v of b) {
    vue.setInt16(o, Math.max(-1, Math.min(1, v * gain)) * 32767, true);
    o += 2;
  }
  return new Uint8Array(vue.buffer);
}

async function microFin() {
  const p = prise;
  if (!p) return;
  if (!p.pret) { p.fin = true; return; }
  prise = null;
  const taux = p.contexte.sampleRate;
  fermer(p);
  const audio = wav(p.blocs, taux);
  if (!audio) return toast("rien entendu : le micro ne capte pas de son", true);
  const dictee = p.cible === "dictee";
  etatMicro(p.bouton, "attente", "Transcription…");
  p.bouton.disabled = true;
  try {
    const texte = await invoke("transcrire", audio, { headers: {
      serveur,
      langue: dictee ? $("langdictee").value : "fr",
      nettoyer: dictee && $("nettoyer").checked ? "1" : "0",
    } });
    if (!texte) return toast("aucun mot reconnu");
    const cible = $(p.cible);
    cible.value = (cible.value ? cible.value.trimEnd() + " " : "") + texte;
    cible.focus();
  } catch (erreur) {
    toast("transcription : " + erreur, true);
  } finally {
    p.bouton.disabled = false;
    etatMicro(p.bouton, "", "Parler");
    rafraichir();
  }
}

document.querySelectorAll("button.micro").forEach(bouton => {
  bouton.onclick = () => {
    if (bouton.dataset.etat === "attente") return;
    if (!prise) microDebut(bouton);
    else if (prise.bouton === bouton) microFin();
    else toast("un autre micro écoute déjà", true);
  };
});
document.addEventListener("keydown", e => {
  if (e.key === "Escape" && prise) e.preventDefault(), microAnnuler();
});

$("copier").onclick = () => copier($("dictee").value);
$("effacer").onclick = () => $("dictee").value = "";

// ---------------------------------------------------------------- réglages

$("adresse").value = serveur;
$("enregistrer").onclick = async () => {
  serveur = $("adresse").value.trim();
  $("adresse").value = serveur;
  localStorage.setItem("serveur", serveur);
  historique.length = 0;
  cartes = "";
  $("modelechat").innerHTML = "";
  $("essai").textContent = "essai en cours…";
  const essayer = (nom, appel) => appel.then(
    () => `✓ ${nom} répond`,
    erreur => `✗ ${nom} : ${erreur}`);
  const lignes = await Promise.all([
    essayer("la passerelle (port 8884)", passerelle("GET", "/health")),
    essayer("le panneau (port 8890)", panneau("GET", "/health")),
  ]);
  $("essai").textContent = lignes.join("\n");
  rafraichir();
};
$("adresse").onkeydown = e => { if (e.key === "Enter") $("enregistrer").click(); };

rafraichir();
setInterval(() => { if (!document.hidden && !occupe) rafraichir(); }, 5000);
