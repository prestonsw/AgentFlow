"""One research question, from framing to answer.

    frame ─ [you] ─┬─ team A: researchers → team lead ─┐
                   ├─ team B: researchers → team lead ─┴─ challenger ─ [you] ─ teams respond
                   │                       ─ challenger reviews ─ lead rules ─ [you] ─ answer
                   └─ a single agent, alone, on the same question

[you] are the gates: the run waits there for a decision, unless it was started without them.

Rules that do not depend on any agent behaving well are applied in code here:
  * every quote is looked up on its page (checks.py);
  * a claim's evidence comes from its findings, so a team lead cannot add any;
  * a claim with no verified evidence cannot survive, and a conceded one is killed;
  * an objection nobody reviewed still stands, and every standing objection is shown with the
    answer.

Each agent's work and each of your decisions is saved as it arrives, so a run that failed or was
stopped picks up where it left off without paying for the same work twice.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Callable

from . import checks, prompts, schemas
from .backends import AgentError
from .state import apply, new_state, standing, verified

GATES = ["frame", "challenge", "rule"]
DEFAULT_ORG = Path(__file__).parent / "org.json"


def load_org(path: str | Path | None = None) -> dict:
    org = json.loads(Path(path or DEFAULT_ORG).read_text(encoding="utf-8"))
    ids = [t["id"] for t in org["teams"]]
    if len(ids) < 2 or len(set(ids)) != len(ids) or not all(t["researchers"] for t in org["teams"]):
        raise ValueError("an organization needs at least two teams with different ids, "
                         "each with a researcher")
    return org


def percent(value: int) -> int:
    return max(0, min(100, value))


def _write(path: Path, value) -> None:
    """Replace a file in one go, so a crash never leaves half of it."""
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temporary, path)


class Run:
    def __init__(self, folder: Path, on_change: Callable[["Run"], None] = lambda run: None):
        self.folder = Path(folder)
        self.on_change = on_change
        self.meta: dict = {}
        self.state = new_state()
        self.task: asyncio.Task | None = None
        self._decision: asyncio.Future | None = None
        self._log = None

    # ---------------------------------------------------------------- saved runs
    @classmethod
    def create(cls, root: Path, question: str, org: dict, backend_name: str, gates: list[str],
               scripted: bool = False, on_change=lambda run: None) -> "Run":
        question = " ".join(question.split())
        if not question:
            raise ValueError("Write a question first")
        slug = re.sub(r"[^a-z0-9]+", "-", question.lower())[:40].strip("-") or "question"
        folder = Path(root) / f"{time.strftime('%Y%m%d-%H%M%S')}-{slug}-{secrets.token_hex(2)}"
        (folder / "steps").mkdir(parents=True)
        run = cls(folder, on_change)
        run.meta = {"question": question, "org": org, "backend": backend_name, "scripted": scripted,
                    "gates": [g for g in GATES if g in gates]}
        _write(folder / "run.json", run.meta)
        run._begin()
        return run

    @classmethod
    def load(cls, folder: Path, on_change=lambda run: None) -> "Run":
        run = cls(folder, on_change)
        run.meta = json.loads((run.folder / "run.json").read_text(encoding="utf-8"))
        for line in (run.folder / "events.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                break  # the last line can be cut short if the computer went off
            apply(run.state, event)
        if run.state["status"] == "running":
            apply(run.state, {"type": "run.ended", "at": time.time(), "status": "stopped",
                              "error": "The app closed while this was running."})
        return run

    def _begin(self) -> None:
        """Start the event list afresh; saved steps are then replayed into it."""
        if self._log:
            self._log.close()
        self.state = new_state()
        self._log = open(self.folder / "events.jsonl", "w", encoding="utf-8")
        self.emit("run.started", id=self.folder.name, question=self.meta["question"],
                  scripted=self.meta["scripted"], backend=self.meta["backend"], gates=self.meta["gates"],
                  teams=[{"id": t["id"], "name": t["name"], "label": ""} for t in self.meta["org"]["teams"]])

    def emit(self, kind: str, **data) -> None:
        event = {"type": kind, "at": time.time(), **data}
        self._log.write(json.dumps(event, ensure_ascii=False) + "\n")
        self._log.flush()
        apply(self.state, event)
        self.on_change(self)

    async def step(self, key: str, work) -> dict:
        """The saved result of a step, or do it now and save it."""
        path = self.folder / "steps" / f"{key}.json"
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        value = await work()
        _write(path, value)
        return value

    # ---------------------------------------------------------------- running
    @property
    def active(self) -> bool:
        return self.task is not None and not self.task.done()

    def start(self, backend, fetch=checks.fetch_text) -> asyncio.Task:
        if self.active:
            raise ValueError("This run is already going")
        self.backend, self.fetch = backend, fetch
        self.slots = asyncio.Semaphore(self.meta["org"].get("agents_at_once", 4))
        self.task = asyncio.create_task(self._guarded())
        return self.task

    def resume(self, backend, fetch=checks.fetch_text) -> asyncio.Task:
        if self.active or self.state["status"] == "done":
            raise ValueError("This run has nothing to resume")
        self._begin()
        return self.start(backend, fetch)

    def stop(self) -> None:
        if self.active:
            self.task.cancel()

    async def _guarded(self) -> None:
        try:
            await self._research()
        except asyncio.CancelledError:
            self.emit("run.ended", status="stopped", error="You stopped this run.")
        except AgentError as err:
            self.emit("run.ended", status="failed", error=str(err))
        except Exception as err:
            self.emit("run.ended", status="failed", error=f"Something went wrong in the app: {err!r}")
            raise
        else:
            self.emit("run.ended", status="done", error="")

    async def _agent(self, key: str, name: str, role: str, prompt: str, schema: dict,
                     web: bool = False, team: str = "") -> dict:
        async def work():
            async with self.slots:
                self.emit("agent.started", agent=key, name=name, team=team)
                try:
                    result = await self.backend.run(
                        prompts.system(role, web), prompt, schema, web,
                        lambda text: self.emit("agent.activity", agent=key, text=text))
                except AgentError as err:
                    self.emit("agent.failed", agent=key, error=str(err))
                    raise AgentError(f"{name}: {err}") from None
                return {"data": result.data, "usage": result.usage}

        saved = await self.step(key, work)
        if key not in self.state["agents"]:  # replayed from an earlier attempt
            self.emit("agent.started", agent=key, name=name, team=team)
        self.emit("agent.done", agent=key, usage=saved["usage"])
        return saved["data"]

    async def _gather(self, *work) -> list:
        """Run side by side. If one fails, stop the others: their finished steps are saved."""
        tasks = [asyncio.ensure_future(w) for w in work]
        try:
            return await asyncio.gather(*tasks)
        except BaseException:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise

    # ---------------------------------------------------------------- your decisions
    async def _gate(self, name: str) -> dict:
        if name not in self.meta["gates"]:
            return {}

        async def wait():
            self._decision = asyncio.get_running_loop().create_future()
            self.emit("gate.opened", gate=name)
            try:
                return await self._decision
            finally:
                self._decision = None

        opened = not (self.folder / "steps" / f"gate-{name}.json").exists()
        decision = await self.step(f"gate-{name}", wait)
        if opened:
            self.emit("gate.closed", gate=name)
        return decision

    def decide(self, gate: str, decision: dict) -> None:
        """Answer the gate that is open. Raises ValueError, in words for the user, if it can't be used."""
        if not self._decision or self._decision.done() or (self.state["gate"] or {}).get("name") != gate:
            raise ValueError("This step is no longer waiting for you")
        self._decision.set_result(self._checked(gate, decision))

    def _checked(self, gate: str, decision: dict) -> dict:
        def said(value, what: str) -> str:
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Write {what}")
            return value.strip()

        claims = self.state["claims"]
        if gate == "frame":
            count = len(self.state["teams"])
            explanations = decision.get("explanations") or []
            if len(explanations) != count:
                raise ValueError(f"Give {count} starting explanations")
            return {"proposition": said(decision.get("proposition"), "the statement to test"),
                    "yes_means": said(decision.get("yes_means"), "what counts as yes"),
                    "no_means": said(decision.get("no_means"), "what counts as no"),
                    "explanations": [{"label": said(e.get("label"), "a short name for each explanation"),
                                      "explanation": said(e.get("explanation"), "each starting explanation")}
                                     for e in explanations]}
        items = decision.get("challenges" if gate == "challenge" else "overrides") or []
        if any(i.get("claim_id") not in claims for i in items):
            raise ValueError("Pick one of the claims")
        if gate == "challenge":
            return {"challenges": [{"claim_id": i["claim_id"], "text": said(i.get("text"), "your objection")}
                                   for i in items]}
        if any(i.get("verdict") not in ("survived", "contested", "killed") for i in items):
            raise ValueError("Pick a ruling")
        return {"overrides": [{"claim_id": i["claim_id"], "verdict": i["verdict"],
                               "reason": said(i.get("reason"), "a reason for changing the ruling")}
                              for i in items]}

    # ---------------------------------------------------------------- the research itself
    async def _research(self) -> None:
        teams = self.meta["org"]["teams"]
        self.emit("stage", stage="frame")
        frame = await self._agent("frame", "Lead", prompts.FRAMER.format(teams=len(teams)),
                                  prompts.block("question", self.meta["question"]), schemas.FRAME)
        if len(frame["explanations"]) < len(teams):
            raise AgentError("Lead: did not write a starting explanation for every team")
        frame["explanations"] = frame["explanations"][:len(teams)]
        self.emit("framed", frame=frame)
        edits = await self._gate("frame")
        if edits:
            frame = {**frame, **edits}
            self.emit("framed", frame=frame)
        self.brief = prompts.block("question", self.meta["question"]) + "\n\n" + prompts.block(
            "proposition", {k: frame[k] for k in ("proposition", "yes_means", "no_means", "definitions")})
        await self._gather(self._organization(teams, frame), self._single())

    async def _organization(self, teams: list[dict], frame: dict) -> None:
        self.emit("stage", stage="research")
        slot, jobs = 1, []
        for team, explanation in zip(teams, frame["explanations"]):
            jobs.append(self._team(team, explanation, slot))
            slot += len(team["researchers"])
        positions = await self._gather(*jobs)
        self.emit("stage", stage="position")
        self._propose(teams, positions)
        if not self.state["claims"]:
            raise AgentError("Neither team put forward a claim")

        self.emit("stage", stage="challenge")
        await self._challenge()
        yours = await self._gate("challenge")
        for n, item in enumerate(yours.get("challenges", []), 1):
            self.emit("challenge.raised", id=f"Y{n}", claim_id=item["claim_id"], by="You",
                      severity="major", text=item["text"], evidence=[])

        self.emit("stage", stage="respond")
        responses = await self._gather(*(self._respond(t) for t in teams))
        await self._record_responses(teams, responses)

        self.emit("stage", stage="review")
        await self._review()
        self.emit("stage", stage="rule")
        await self._rule()
        yours = await self._gate("rule")
        for item in yours.get("overrides", []):
            self.emit("claim.ruled", claim_id=item["claim_id"], verdict=item["verdict"], by="You",
                      confidence=self.state["claims"][item["claim_id"]]["confidence"],
                      reason=item["reason"], rule_note="")
        self.emit("stage", stage="answer")
        await self._answer()

    async def _add_evidence(self, prefix: str, items: list[dict], by: str, baseline: bool = False) -> list[str]:
        """Record evidence and look each quote up on its page."""
        ids = [f"{prefix}{n:02}" for n in range(1, len(items) + 1)]
        for id_, item in zip(ids, items):
            self.emit("evidence.added", id=id_, evidence=item, by=by, baseline=baseline)

        async def check(id_, item):
            found = await self.step(f"quote-{id_}", lambda: checks.check_quote(
                item["url"], item["quote"], self.fetch))
            self.emit("evidence.checked", id=id_, **found)

        await self._gather(*(check(i, e) for i, e in zip(ids, items)))
        return ids

    async def _team(self, team: dict, explanation: dict, slot: int) -> dict:
        async def researcher(n: int, member: dict):
            number = slot + n
            found = await self._agent(
                f"research-{number}", member["name"], prompts.RESEARCHER.format(lens=member["lens"]),
                self.brief + "\n\n" + prompts.block("your_starting_explanation", explanation["explanation"]),
                schemas.FINDINGS, web=True, team=team["id"])
            quotes = [e for f in found["findings"] for e in f["evidence"]]
            ids = iter(await self._add_evidence(f"E{number}", quotes, member["name"]))
            for i, f in enumerate(found["findings"], 1):
                self.emit("finding.reported", id=f"F{number}{i:02}", team=team["id"], by=member["name"],
                          text=f["text"], confidence=percent(f["confidence"]), falsifier=f["falsifier"],
                          evidence=[next(ids) for _ in f["evidence"]])
            return {k: found[k] for k in ("against_my_brief", "not_found")}

        notes = await self._gather(*(researcher(n, m) for n, m in enumerate(team["researchers"])))
        findings = [f for f in self.state["findings"].values() if f["team"] == team["id"]]
        if not findings:
            raise AgentError(f"{team['name']} found nothing to report")
        shown = [{**{k: f[k] for k in ("id", "text", "confidence", "falsifier")},
                  "evidence": self._evidence(f["evidence"])} for f in findings]
        return await self._agent(
            f"position-{team['id']}", f"{team['name']} lead", prompts.TEAM_LEAD,
            "\n\n".join([self.brief,
                         prompts.block("your_starting_explanation", explanation["explanation"]),
                         prompts.block("findings", shown), prompts.block("researchers_notes", notes)]),
            schemas.TEAM_POSITION, team=team["id"])

    def _evidence(self, ids: list[str]) -> list[dict]:
        out = []
        for id_ in ids:
            e = self.state["evidence"][id_]
            item = {k: e[k] for k in ("id", "url", "title", "publisher", "published", "source_type", "quote")}
            item["program_check"] = e["status"]
            if e["verdict"]:
                item["challenger_check"] = {"verdict": e["verdict"], "note": e["verdict_note"]}
            out.append(item)
        return out

    def _propose(self, teams: list[dict], positions: list[dict]) -> None:
        findings, proposals = self.state["findings"], []
        for team, position in zip(teams, positions):
            mine = {i for i, f in findings.items() if f["team"] == team["id"]}
            used = set()
            for claim in position["claims"]:
                sources = [i for i in dict.fromkeys(claim["finding_ids"]) if i in mine]
                used.update(sources)
                proposals.append((team, claim, sources))
            reasons = {d["finding_id"]: d["reason"] for d in position["dropped"]}
            self.emit("position.taken", team=team["id"],
                      position={"headline": position["headline"], "strongest_rival": position["strongest_rival"],
                                "confidence": percent(position["confidence"])},
                      dropped=[{"finding_id": i, "reason": reasons.get(i, "The team lead gave no reason.")}
                               for i in sorted(mine - used)])
        # Deal the claims out in turn, so a claim's number says nothing about whose it is.
        by_team = [[p for p in proposals if p[0] is t] for t in teams]
        dealt = [q[i] for i in range(max(map(len, by_team), default=0)) for q in by_team if i < len(q)]
        for n, (team, claim, sources) in enumerate(dealt, 1):
            self.emit("claim.proposed", id=f"C{n}", team=team["id"], finding_ids=sources,
                      proposers=list(dict.fromkeys(f"{team['name']} {findings[i]['by'].lower()}" for i in sources))
                      or [f"{team['name']} lead"],
                      text=claim["text"], confidence=percent(claim["confidence"]),
                      matters_because=claim["matters_because"], falsifier=claim["falsifier"],
                      evidence=list(dict.fromkeys(e for i in sources for e in findings[i]["evidence"])))

    def _claims(self, team: str | None = None, others: bool = False) -> list[dict]:
        """Claims as agents see them: without the name of the team."""
        return [{**{k: c[k] for k in ("id", "text", "confidence", "matters_because", "falsifier")},
                 "evidence": self._evidence(c["evidence"])}
                for c in self.state["claims"].values()
                if team is None or (c["team"] == team) != others]

    async def _challenge(self) -> None:
        found = await self._agent("challenge", "Challenger", prompts.CHALLENGER,
                                  self.brief + "\n\n" + prompts.block("claims", self._claims()),
                                  schemas.CHALLENGES, web=True)
        in_use = {e for c in self.state["claims"].values() for e in c["evidence"]}
        for item in found["evidence_checks"]:
            if item["evidence_id"] in in_use:
                self.emit("evidence.reviewed", id=item["evidence_id"], verdict=item["verdict"], note=item["note"])
        real = [c for c in found["challenges"] if c["claim_id"] in self.state["claims"]]
        ids = iter(await self._add_evidence("X", [e for c in real for e in c["counter_evidence"]], "Challenger"))
        for n, item in enumerate(real, 1):
            self.emit("challenge.raised", id=f"D{n}", claim_id=item["claim_id"], by="Challenger",
                      severity=item["severity"], text=item["text"],
                      evidence=[next(ids) for _ in item["counter_evidence"]])

    def _objections(self, claim_ids) -> list[dict]:
        out = []
        for c in self.state["challenges"].values():
            if c["claim_id"] in claim_ids:
                item = {k: c[k] for k in ("id", "claim_id", "severity", "text")}
                item["counter_evidence"] = self._evidence(c["evidence"])
                if c["outcome"]:
                    item.update(outcome=c["outcome"], note=c["note"])
                out.append(item)
        return out

    async def _respond(self, team: dict) -> dict:
        mine = [i for i, c in self.state["claims"].items() if c["team"] == team["id"]]
        return await self._agent(
            f"respond-{team['id']}", f"{team['name']} lead", prompts.RESPONDER,
            "\n\n".join([self.brief, prompts.block("your_claims", self._claims(team["id"])),
                         prompts.block("objections", self._objections(mine)),
                         prompts.block("other_teams_claims", self._claims(team["id"], others=True))]),
            schemas.RESPONSES, web=True, team=team["id"])

    async def _record_responses(self, teams: list[dict], responses: list[dict]) -> None:
        claims = self.state["claims"]
        for number, (team, response) in enumerate(zip(teams, responses), 1):
            answers = {r["claim_id"]: r for r in response["responses"]}
            new = [(r["claim_id"], e) for r in response["responses"] for e in r["new_evidence"]
                   if claims.get(r["claim_id"], {}).get("team") == team["id"]]
            ids = await self._add_evidence(f"N{number}", [e for _, e in new], f"{team['name']} lead")
            for id_ in [i for i, c in claims.items() if c["team"] == team["id"]]:
                claim, r = claims[id_], answers.get(id_)
                if r is None:
                    if self._objections([id_]):
                        self.emit("claim.answered", claim_id=id_, action="defend", text=claim["text"],
                                  confidence=claim["confidence"], reply="The team did not answer the objection.",
                                  evidence=claim["evidence"])
                    continue
                offered = {*claim["evidence"], *(e for o in self.state["challenges"].values()
                                                 if o["claim_id"] == id_ for e in o["evidence"])}
                rests_on = [e for e in dict.fromkeys(r["evidence_ids"]) if e in offered]
                rests_on += [e for e, (claim_id, _) in zip(ids, new) if claim_id == id_]
                self.emit("claim.answered", claim_id=id_, action=r["action"], reply=r["reply"],
                          text=r["text"] if r["action"] == "revise" and r["text"].strip() else claim["text"],
                          confidence=percent(r["confidence"]), evidence=rests_on or claim["evidence"])
        n = 0
        for team, response in zip(teams, responses):
            theirs = [r for r in response["rival_objections"]
                      if r["claim_id"] in claims and claims[r["claim_id"]]["team"] != team["id"]]
            for item in theirs[:2]:
                n += 1
                self.emit("challenge.raised", id=f"R{n}", claim_id=item["claim_id"], by=team["name"],
                          severity=item["severity"], text=item["text"], evidence=[])

    def _case(self) -> list[dict]:
        """Everything said about each claim, for the challenger's review and the lead's ruling."""
        out = []
        for item in self._claims():
            claim = self.state["claims"][item["id"]]
            item["first_proposed_as"] = {"text": claim["original"], "confidence": claim["first_confidence"]}
            item["objections"] = self._objections([item["id"]])
            item["response"] = {"action": claim["action"], "reply": claim["reply"]} if claim["action"] else None
            out.append(item)
        return out

    async def _review(self) -> None:
        if not self.state["challenges"]:
            return
        found = await self._agent("review", "Challenger", prompts.REVIEWER,
                                  self.brief + "\n\n" + prompts.block("claims", self._case()), schemas.REVIEW)
        reviews = {r["challenge_id"]: r for r in found["reviews"]}
        for id_ in list(self.state["challenges"]):
            r = reviews.get(id_, {"outcome": "stands", "note": "The challenger did not review this, so it stands."})
            self.emit("challenge.reviewed", id=id_, outcome=r["outcome"], note=r["note"])

    async def _rule(self) -> None:
        found = await self._agent("rule", "Lead", prompts.JUDGE,
                                  self.brief + "\n\n" + prompts.block("claims", self._case()), schemas.RULINGS)
        rulings = {r["claim_id"]: r for r in found["rulings"]}
        for id_, claim in list(self.state["claims"].items()):
            r = rulings.get(id_, {"verdict": "contested", "confidence": claim["confidence"],
                                  "reason": "The lead did not rule on this claim."})
            verdict, note = r["verdict"], ""
            if claim["action"] == "concede" and verdict != "killed":
                verdict, note = "killed", "The team gave this claim up, so it cannot go into the answer."
            elif verdict == "survived" and not any(verified(self.state["evidence"][e]) for e in claim["evidence"]):
                verdict, note = "contested", "None of its evidence could be verified, so it cannot survive outright."
            self.emit("claim.ruled", claim_id=id_, verdict=verdict, confidence=percent(r["confidence"]),
                      reason=r["reason"], by="Lead", rule_note=note)

    async def _answer(self) -> None:
        claims = self.state["claims"]
        alive = {i for i, c in claims.items() if c["verdict"] != "killed"}
        case = [{**{k: claims[i][k] for k in ("id", "text", "confidence", "verdict", "reason")},
                 "evidence": self._evidence(claims[i]["evidence"]),
                 "standing_dissent": [{"id": d["id"], "severity": d["severity"], "text": d["text"]}
                                      for d in standing(self.state, i)]} for i in claims if i in alive]
        found = await self._agent("answer", "Lead", prompts.ANSWERER,
                                  self.brief + "\n\n" + prompts.block("ruled_claims", case), schemas.ANSWER)
        self.emit("answered", answer=self._numbers({
            **found, "claim_ids": [i for i in dict.fromkeys(found["claim_ids"]) if i in alive],
            # Every standing objection to a claim still in play, whatever the lead chose to mention.
            "dissent_ids": [d["id"] for i in claims if i in alive for d in standing(self.state, i)]}))

    async def _single(self) -> None:
        found = await self._agent("baseline", "Single agent", prompts.SINGLE, self.brief,
                                  schemas.BASELINE, web=True)
        ids = iter(await self._add_evidence("S", [e for c in found["claims"] for e in c["evidence"]],
                                            "Single agent", baseline=True))
        self.emit("baseline.answered", answer=self._numbers({**found, "claims": [
            {"text": c["text"], "confidence": percent(c["confidence"]), "evidence": [next(ids) for _ in c["evidence"]]}
            for c in found["claims"]]}))

    @staticmethod
    def _numbers(answer: dict) -> dict:
        chance = percent(answer["probability"])
        low, high = sorted((percent(answer["low"]), percent(answer["high"])))
        return {**answer, "probability": chance, "low": min(low, chance), "high": max(high, chance)}
