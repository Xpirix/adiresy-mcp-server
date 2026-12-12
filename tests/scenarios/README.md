# Scenario fixtures

Each `S0x.json` is what the Adiresy API answered when an agent worked through
one question of `questions.csv`, recorded by the API's own scenario tests on a
made-up town (`backend/apps/api/test_scenarios.py` in the Adiresy repository,
run with `SCENARIO_RECORD=1`). No real data or keys.

`tests/test_scenarios.py` replays them: the MCP tools must call the same
endpoints in the same order and turn the answers into the right text. When the
API changes shape, record again and copy the files here.
