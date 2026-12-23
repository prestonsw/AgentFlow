import asyncio
import copy
import json

import pytest

from agentflow import demo, schemas
from agentflow.backends import AgentError, Result
from agentflow.orchestrator import GATES, Run, load_org
from agentflow.state import compare


class Backend(demo.ScriptedBackend):
    """The scripted agents, recording their prompts, with chosen answers replaced or failing."""

    def __init__(self, change=None):
        super().__init__(pace=0)
        self.change, self.calls = change or {}, []

    async def run(self, system, prompt, schema, web, activity):
        name = next(k for k in vars(schemas) if getattr(schemas, k) is schema)
        self.calls.append((name, system, prompt, web))
        result = await super().run(system, prompt, schema, web, activity)
        data = copy.deepcopy(result.data)
        if name in self.change:
            data = self.change[name](data)
        assert schemas.problems(schema, data) == []
        return Result(data)


def new(tmp_path, gates=()):
    return Run.create(tmp_path, demo.QUESTION, load_org(), "scripted", list(gates), scripted=True)


def finish(tmp_path, change=None):
    async def go():
        run, backend = new(tmp_path), Backend(change)
        await run.start(backend, demo.fetch)
        return run, backend
    return asyncio.run(go())


async def until(test):
    for _ in range(2000):
        if test():
            return
        await asyncio.sleep(0.002)
    raise AssertionError("it never happened")


def test_a_whole_run(tmp_path):
    run, _ = finish(tmp_path)
    s = run.state
    assert s["status"] == "done"
    assert {k: c["verdict"] for k, c in s["claims"].items()} == {
        "C1": "survived", "C2": "survived", "C3": "survived", "C4": "contested", "C5": "killed", "C6": "survived"}
    assert s["evidence"]["E102"]["status"] == "not_found"  # the invented quote
    assert s["claims"]["C2"]["original"].startswith("Millstone will sell its loaf for $6.00")
    assert s["claims"]["C2"]["evidence"] == ["X01"]        # now rests on what the challenger found
    assert sorted(s["answer"]["dissent_ids"]) == ["D3", "R1", "R2"]
    assert s["teams"]["b"]["dropped"][0]["finding_id"] == "F303"
    assert s["baseline"]["probability"] == 35 and compare(s)["single"]["quotes"] == 3


def test_teams_are_independent_and_judges_do_not_see_team_names(tmp_path):
    _, backend = finish(tmp_path)
    a, b = (e["explanation"] for e in demo.FRAME["explanations"])
    for name, system, prompt, _ in backend.calls:
        if name in ("FINDINGS", "TEAM_POSITION"):
            assert (a in prompt) != (b in prompt)
        if name in ("CHALLENGES", "REVIEW", "RULINGS", "ANSWER"):
            assert "Team A" not in prompt and "Team B" not in prompt and a not in prompt
        if name == "BASELINE":
            assert a not in prompt and b not in prompt


def test_a_saved_run_opens_the_same(tmp_path):
    run, _ = finish(tmp_path)
    assert Run.load(run.folder).state == run.state


def test_a_claim_without_verified_evidence_cannot_survive(tmp_path):
    def nothing_new(data):
        for r in data["responses"]:
            r["evidence_ids"] = []
        return data
    run, _ = finish(tmp_path, {"RESPONSES": nothing_new})
    claim = run.state["claims"]["C2"]  # still on the misleading flyer quote
    assert claim["evidence"] == ["E302"]
    assert claim["verdict"] == "contested" and "verified" in claim["rule_note"]


def test_a_conceded_claim_is_killed_and_kept_out_of_the_answer(tmp_path):
    def spare(data):
        for r in data["rulings"]:
            r["verdict"] = "survived"
        return data
    run, _ = finish(tmp_path, {"RULINGS": spare, "ANSWER": lambda d: {**d, "claim_ids": ["C5", "C1", "C9"]}})
    assert run.state["claims"]["C5"]["verdict"] == "killed"
    assert run.state["answer"]["claim_ids"] == ["C1"]


def test_dissent_survives_an_agent_that_forgets_it(tmp_path):
    run, _ = finish(tmp_path, {"REVIEW": lambda d: {"reviews": []}, "ANSWER": lambda d: {**d, "dissent": "None."}})
    assert set(run.state["answer"]["dissent_ids"]) == {"D1", "D2", "D3", "R1", "R2"}  # D4 died with C5


def test_agents_cannot_point_at_things_that_do_not_exist(tmp_path):
    def stray(data):
        data["claims"][0]["finding_ids"] += ["F999", "F401"]
        return data

    def steal(data):
        data["responses"][0]["evidence_ids"] += ["S01", "E999"]
        data["responses"].append({**data["responses"][0], "claim_id": "C99"})
        return data
    run, _ = finish(tmp_path, {"TEAM_POSITION": stray, "RESPONSES": steal})
    s = run.state
    assert s["status"] == "done"
    assert s["claims"]["C1"]["finding_ids"] == ["F101"] and s["claims"]["C1"]["evidence"] == ["E101"]


def test_numbers_are_kept_in_range(tmp_path):
    run, _ = finish(tmp_path, {"ANSWER": lambda d: {**d, "probability": 130, "low": 90, "high": 10}})
    assert [run.state["answer"][k] for k in ("probability", "low", "high")] == [100, 10, 100]


def test_you_can_step_in_at_each_gate(tmp_path):
    async def go():
        run, backend = new(tmp_path, GATES), Backend()
        run.start(backend, demo.fetch)
        at = lambda g: until(lambda: (run.state["gate"] or {}).get("name") == g)
        await at("frame")
        assert [c[0] for c in backend.calls] == ["FRAME"]  # nothing else has been paid for
        with pytest.raises(ValueError):
            run.decide("frame", {"proposition": " "})
        with pytest.raises(ValueError):
            run.decide("rule", {})
        run.decide("frame", {**demo.FRAME, "proposition": "My own statement."})
        await at("challenge")
        with pytest.raises(ValueError):
            run.decide("challenge", {"challenges": [{"claim_id": "C77", "text": "x"}]})
        run.decide("challenge", {"challenges": [{"claim_id": "C6", "text": "Openings slip."}]})
        await at("rule")
        with pytest.raises(ValueError):
            run.decide("rule", {"overrides": [{"claim_id": "C4", "verdict": "killed", "reason": ""}]})
        run.decide("rule", {"overrides": [{"claim_id": "C4", "verdict": "killed", "reason": "One town."}]})
        await run.task
        return run, backend
    run, backend = asyncio.run(go())
    prompts = {name: prompt for name, _, prompt, _ in backend.calls}
    assert "My own statement." in prompts["BASELINE"]
    assert "Openings slip." in prompts["RULINGS"]
    assert "Dunmore" not in prompts["ANSWER"]  # killed by you, so the answer never sees it
    assert run.state["claims"]["C4"]["ruled_by"] == "You"
    assert "Y1" in run.state["answer"]["dissent_ids"]


def test_resume_does_not_repeat_finished_work(tmp_path):
    async def go():
        def broken(data):
            raise AgentError("rate limit")
        run, first, second = new(tmp_path, ["frame"]), Backend({"CHALLENGES": broken}), Backend()
        run.start(first, demo.fetch)
        await until(lambda: run.state["gate"])
        run.decide("frame", demo.FRAME)
        await run.task
        assert run.state["status"] == "failed" and "Challenger: rate limit" in run.state["error"]
        again = Run.load(run.folder)
        await again.resume(second, demo.fetch)
        return again, second
    run, second = asyncio.run(go())
    assert run.state["status"] == "done"
    assert {"FRAME", "FINDINGS", "TEAM_POSITION"}.isdisjoint(c[0] for c in second.calls)
    assert Run.load(run.folder).state == run.state


def test_stop_then_open_again(tmp_path):
    async def go():
        run = new(tmp_path, ["frame"])
        run.start(Backend(), demo.fetch)
        await until(lambda: run.state["gate"])
        run.stop()
        await run.task
        return run
    run = asyncio.run(go())
    assert run.state["status"] == "stopped" and run.state["gate"] is None
    lines = (run.folder / "events.jsonl").read_text().splitlines()
    assert all(json.loads(line)["type"] for line in lines)
