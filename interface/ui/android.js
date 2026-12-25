"use strict";
// On Android (../android) there is no Tauri: the same calls go through MoaWeeAndroid, which the app adds to the
// page. Anywhere else this file does nothing.
if (window.MoaWeeAndroid) {
  const enCours = new Map();
  let suivant = 1;
  class Channel { onmessage = () => {}; }

  const base64 = octets => {
    let texte = "";
    for (let i = 0; i < octets.length; i += 32768) texte += String.fromCharCode(...octets.subarray(i, i + 32768));
    return btoa(texte);
  };

  window.__TAURI__ = { core: { Channel, invoke: (commande, demande, options) => new Promise((ok, rate) => {
    const id = suivant++;
    const { canal, ...reste } = demande instanceof Uint8Array ? { ...options.headers, audio: base64(demande) } : demande;
    enCours.set(id, { ok, rate, canal });
    MoaWeeAndroid.call(id, commande, JSON.stringify(reste));
  }) } };

  window.MoaWeeAnswer = dit => {
    const appel = enCours.get(dit.id);
    if (!appel) return;
    if ("event" in dit) return appel.canal?.onmessage(dit.event);
    enCours.delete(dit.id);
    if ("error" in dit) appel.rate(dit.error); else appel.ok(dit.ok);
  };

  /** The back gesture: true if something was open and is now closed. */
  window.MoaWeeBack = () => {
    const ouvert = [...document.querySelectorAll("dialog[open]")].pop();   // the last one is on top
    ouvert?.close();
    return !!ouvert;
  };

  Object.defineProperty(navigator, "clipboard", { value: { writeText: async texte => MoaWeeAndroid.copy(texte) } });
  document.documentElement.classList.add("android");
}
