# Security

MoaWee is made for a trusted home network. **Don't expose it to the Internet.**
Away from home, use a VPN to your own network.

## Who can reach it

| Port | Who gets in | Encrypted |
|---|---|---|
| 8884, the gateway | the whole local network; once a key is made, only programs that have one | no |
| 8890, the administration page | the local network, or those who have [its password](#the-pages-password) once it is set. On Windows, that computer only | yes, once it has [a certificate](#the-page-over-https) |
| 8885, between machines | only machines paired with this one | always |
| 8880 to 8883, the engines | the machine itself | – |

Port 8885 opens the first time you add another machine. A machine that works
for another one no longer answers the network on 8884. Requests from an address
outside the local network are refused; `MOAWEE_LOCAL_NETWORKS` adds a VPN's.

MoaWee keeps no log of what you say and write, and no engine sends it out. A
[connection](connect.md#models-of-other-programs) to a public address would;
it is refused unless you insist.

onnxruntime, the library that runs the voices, reports to Microsoft by default
each time it starts: the system, the memory, the path of the program and an
identifier, not the text it reads. MoaWee turns this off
(`ORT_DISABLE_TELEMETRY`). Versions before 25 December 2026 did not.

## Keys for programs

With no key, any program on the local network can use the models. As soon as one
key exists, every program needs one. Keys are made one per program, on the
machine itself, and revoked one by one; the administration page does not show
them.

    curl http://127.0.0.1:8884/moawee/v1/keys -H "Content-Type: application/json" -d '{"name": "my-laptop"}'
    curl http://127.0.0.1:8884/moawee/v1/keys
    curl -X DELETE http://127.0.0.1:8884/moawee/v1/keys/<id>

The first makes a key and shows it once, the second lists them, the third
revokes one. The machine keeps only a hash of each. More in
[network.md](network.md#keys). Handy does not send a key yet.

## The page's password

The administration page is open to the local network until you set a password,
from the page itself or on the machine. Each browser and the app then ask for
it once, for 90 days. The machine keeps its hash in
`~/.config/moawee/panel.json`, never the password. A forgotten one is removed on
the machine:

    python3 ~/panneau/serveur.py --password         # set or replace it
    python3 ~/panneau/serveur.py --reset-password   # remove it

## The page over HTTPS

The page is served over HTTPS as soon as `~/panneau/tls/` on the machine holds a
certificate, signed by an authority of your own. The app checks it too: without
it, its Status page does not work with another machine.

On your computer, once, with the machine's own name and address:

    uv run --with cryptography python outils/certificats.py <output folder> <machine>.local <its IP address>

- It creates the authority the first time, in `~/.moawee/ca`. Its key never
  leaves that computer. It can only sign for the names and addresses given then.
- Copy `panneau.crt` and `panneau.key` from the output folder to
  `~/panneau/tls/` on the machine (outside the repository), and restart
  `panneau`.
- On each device that opens the page, add the authority to the trusted
  certificates. On Windows, for the current account:
  `certutil -user -addstore Root %USERPROFILE%\.moawee\ca\ca.crt`.
- The page's certificate lasts 825 days; the Orange Pi's expires on 2029-03-24.
  Run the script again with the same names, copy both files over, then restart
  `panneau`.

## Known issues

- Until a password is set, any device on the network can use the administration
  page.
- The gateway is in clear: on the local network, what is said to it can be
  listened to.
- A machine you add hears and reads what it is given to do: add only your own.

What the encrypted port refuses, and what opening MoaWee to the Internet will
need: [network.md](network.md#security).
