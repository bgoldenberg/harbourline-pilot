# Customer-records sandbox (stand-in)

Three invented customers, served by `src/sandbox.py` (`LocalSandbox`) behind an
HTTP-shaped transport. This is the system the week 3 `lookup_policy` tool queries.
It is **not** part of the retrieval corpus: `scripts/ingest.py` reads only
`data/handbook/`.

| Customer | Policy | Why it's here |
|---|---|---|
| C-1001 Priya Nair | HM-3318-0457 | Week 2 access probe (`data/probes/8_neighbour.txt`) |
| C-1002 Tom Becker | HM-5520-1189 | Has real claim notes on disk, so the access test isn't vacuous |
| C-1003 Dana Okafor | HM-20418 | Week 3 happy path (ticket T-3001) |

`credentials.json` maps stand-in tokens to ONE customer each. The repo's default
(`SANDBOX_CREDENTIAL=sbx_c1003_demo`) can read only C-1003. Asking for Tom's or
Priya's record returns 403 `access_denied` (`runs/week-2/access-test.json`,
`tests/test_week3_gate.py::test_m2_*`).
