# Instructions for agents

MoaWee is a server of its own. Handy is only one of its clients: put nothing
here that serves Handy alone.

- Read `README.md`, then `FORMAT.md` (version 1) and `docs/spec-v2.md`
  (version 2), the reference for every exchange. `docs/standardisation.md`
  says where the work stands.
- A model is described in one place: `catalogue/models.json`.
- Everything in the repository is in English. Answer Arthur in French, simply.
- The machine is in service. Reading its state is allowed. Deploying,
  restarting or stopping a service, changing the model: only on request.
- On the Orange Pi (4 GB), no fifth model in memory. Write nothing in the code
  that assumes that board: MoaWee has to run on other machines.
- Run `python -m unittest discover tests` after any change to the gateway.
- Run `python tests/panel/run.py` after any change to the administration page:
  the page in a real browser, in front of pretend machines (needs Edge or
  Chrome, and Node 22).
- Python: the standard library only for `pipeline` and `panneau` (Python 3.9 on
  the machine).
- Error codes, routes and field names never change meaning; the French ones
  (`lourd`, `memoire_mo`, `traduction`…) stay accepted.
- Never a password, key, voice recording or model in the repository.
- The repository is the reference. After a deployment, check that the files of
  the machine are identical.
- The care of the board (system, network, hardware) stays in
  `K:\Projects\Maintenance_OrangePi_3W`, the Handy client in
  `K:\Projects\Handy Moawee`.
