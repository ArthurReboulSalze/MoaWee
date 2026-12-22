"""The Linux bench (machine.py: fake systemd, fake ctl commands, the panel's real code),
with the fake gateway that knows the connections (gateway.py) in place of the bench's own.
For what a connection changes on a machine that has its own services."""
import sys
from pathlib import Path

ICI = Path(__file__).resolve().parent
sys.path.insert(0, str(ICI))
import machine as banc    # noqa: E402  (plays the Linux machine, and forces serveur.WINDOWS off)
import gateway as fausse  # noqa: E402

monde = fausse.Monde(lambda: {c: {"name": banc.TITRES[c], "model": banc.MODELES[c][0], "models": list(banc.MODELES[c]),
                                  "streaming": banc.GRAINS[c], "loaded": banc.ETATS[banc.SERVICE[c]]["actif"]}
                              for c in banc.TITRES})
banc.Passerelle = fausse.handler(monde)

if __name__ == "__main__":
    banc.remise()
    srv = banc.serveur.Serveur(("127.0.0.1", banc.PORT), banc.Essai)
    print(f"panel (Linux play) : http://127.0.0.1:{banc.PORT} · fake gateway with connections : {banc.PORT_PASSERELLE}", flush=True)
    srv.serve_forever()
