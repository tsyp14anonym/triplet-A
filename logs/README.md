# Run logs

One log per run. `t12-*` to `t25-*` are the Brain's scenarios against its mocks (`../TESTBOOK.md`); `j1-*` and `j2-*` are joint runs of 7 December 2026.

| Run | Layers | Twin's run log | Brain's side |
|---|---|---|---|
| J1 | real Twin, real Guardian, real Brain | `j1-2026-12-07_12-52-24_INC-0001_*.log` | `j1-brain-*.extract.jsonl` |
| J2 | real Twin and real Brain, the Brain's **mock Guardian** | `j2-*_INC-0001` to `INC-0004_*.log` | `j2-brain-*.extract.jsonl` |

**Reading the J2 headers.** The Twin's header calls the Brain `(stand-in)`: that is the default in `twin/twin.conf`, used when the gateway is started on its own, as `brain/scripts/with_twin.sh` does. The process that answered is the real Brain (each dispatch quotes its rule). The Guardian was `brain/mocks/guardian` on port 8766, which trusts every reading; the `guardian` address in the header is the Twin's setting and nothing listened there.

**`*.extract.jsonl`** holds the Brain's incident, decision, action and refusal events of that run, copied unchanged from its hash-chained log. Routine readings and verdicts are left out, so an extract does not verify as a chain.

**Checking a scenario log** (from `brain/`): `uv run brain verify-log ../logs/t13-*Z.jsonl` checks its hash chain and the Brain's seven promises; `uv run brain audit verify <log>` checks the chain and, with `BRAIN_HMAC_SECRET` set to the development secret in `brain/src/brain/scenario.py` (`DEV_SECRETS`), the signed head. To replay a run use `brain/logs/canonical/`.

**T19** reports three units that "never came home". That is the case under test: the Guardian has gone silent, so the Brain does not trust the arrest report and keeps the units out. `--partial` skips that end-of-run promise.
