# Scenario fixtures

Each `S0x.json` is what the Adiresy API answered when an agent worked through
one question of `questions.csv`, recorded by the API's own scenario tests on a
made-up town by the Adiresy API's own scenario tests. They hold no real data
and no keys.

`tests/test_scenarios.py` replays them: the MCP tools must call the same
endpoints in the same order and turn the answers into the right text. When the
API changes shape, record again and copy the files here.
