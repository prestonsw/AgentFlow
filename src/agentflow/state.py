"""A run is a list of events. This turns the list into what the canvas shows.

Nothing is ever overwritten in the event list, so every claim keeps its whole history: who
proposed it, who challenged it, what changed, and why it survived or died.
"""

from __future__ import annotations

from urllib.parse import urlsplit

STAGES = ["frame", "research", "position", "challenge", "respond", "review", "rule", "answer"]


def new_state() -> dict:
    return {"id": "", "question": "", "scripted": False, "backend": "", "status": "running",
            "stage": "frame", "error": "", "started": 0, "ended": 0, "frame": None, "gate": None,
            "gates": [], "teams": {}, "agents": {}, "findings": {}, "evidence": {}, "claims": {},
            "challenges": {}, "answer": None, "baseline": None, "log": []}


def site(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host.removeprefix("www.")


def verified(ev: dict) -> bool:
    """The quote is really there and nobody who opened the page says it is being misused."""
    if ev["status"] == "not_found" or ev["verdict"] in ("misleading", "does_not_support"):
        return False
    return ev["status"] == "found" or ev["verdict"] == "supports"


def standing(state: dict, claim_id: str) -> list[dict]:
    """Objections to a claim that were never answered well enough: its dissent."""
    return [c for c in state["challenges"].values()
            if c["claim_id"] == claim_id and c["outcome"] == "stands"]


def _history(state: dict, claim_id: str, ev: dict, actor: str, action: str, text: str, **more):
    state["claims"][claim_id]["history"].append(
        {"at": ev["at"], "actor": actor, "action": action, "text": text, **more})


def apply(state: dict, ev: dict) -> None:
    kind = ev["type"]
    if kind == "run.started":
        state.update(id=ev["id"], question=ev["question"], scripted=ev["scripted"],
                     backend=ev["backend"], gates=ev["gates"], started=ev["at"])
        state["teams"] = {t["id"]: {**t, "explanation": "", "position": None, "dropped": []}
                          for t in ev["teams"]}
    elif kind == "stage":
        state["stage"] = ev["stage"]
    elif kind == "agent.started":
        state["agents"][ev["agent"]] = {"name": ev["name"], "team": ev["team"], "status": "working",
                                        "at": ev["at"], "ended": 0, "tokens": 0, "cost": None}
    elif kind == "agent.activity":
        state["log"].append({"at": ev["at"], "actor": state["agents"][ev["agent"]]["name"],
                             "text": ev["text"]})
        state["log"] = state["log"][-200:]
    elif kind == "agent.done":
        usage = ev["usage"]
        state["agents"][ev["agent"]].update(status="done", ended=ev["at"], cost=usage.get("cost"),
                                            tokens=usage["input"] + usage["output"],
                                            seconds=usage["seconds"])
    elif kind == "agent.failed":
        state["agents"][ev["agent"]].update(status="failed", ended=ev["at"])
        state["log"].append({"at": ev["at"], "actor": state["agents"][ev["agent"]]["name"],
                             "text": "Failed: " + ev["error"]})
    elif kind == "gate.opened":
        state["gate"] = {"name": ev["gate"], "at": ev["at"]}
    elif kind == "gate.closed":
        state["gate"] = None
    elif kind == "framed":
        state["frame"] = ev["frame"]
        for team, ex in zip(state["teams"].values(), ev["frame"]["explanations"]):
            team["label"], team["explanation"] = ex["label"], ex["explanation"]
    elif kind == "evidence.added":
        state["evidence"][ev["id"]] = {**ev["evidence"], "id": ev["id"], "by": ev["by"],
                                       "site": site(ev["evidence"]["url"]), "status": "checking",
                                       "note": "", "verdict": "", "verdict_note": "",
                                       "baseline": ev.get("baseline", False)}
    elif kind == "evidence.checked":
        state["evidence"][ev["id"]].update(status=ev["status"], note=ev["note"])
    elif kind == "evidence.reviewed":
        state["evidence"][ev["id"]].update(verdict=ev["verdict"], verdict_note=ev["note"])
    elif kind == "finding.reported":
        state["findings"][ev["id"]] = {k: ev[k] for k in (
            "id", "team", "by", "text", "confidence", "falsifier", "evidence")}
    elif kind == "position.taken":
        state["teams"][ev["team"]].update(position=ev["position"], dropped=ev["dropped"])
    elif kind == "claim.proposed":
        claim = {k: ev[k] for k in ("id", "team", "proposers", "text", "confidence", "evidence",
                                    "finding_ids", "falsifier", "matters_because")}
        claim.update(original=ev["text"], first_confidence=ev["confidence"], action="", reply="",
                     verdict="", reason="", ruled_by="", rule_note="", history=[])
        state["claims"][ev["id"]] = claim
        _history(state, ev["id"], ev, " and ".join(ev["proposers"]), "proposed", ev["text"],
                 confidence=ev["confidence"])
    elif kind == "challenge.raised":
        state["challenges"][ev["id"]] = {
            "id": ev["id"], "claim_id": ev["claim_id"], "by": ev["by"], "severity": ev["severity"],
            "text": ev["text"], "evidence": ev["evidence"], "outcome": "", "note": ""}
        _history(state, ev["claim_id"], ev, ev["by"], "challenged", ev["text"],
                 severity=ev["severity"], evidence=ev["evidence"], challenge=ev["id"])
    elif kind == "claim.answered":
        claim = state["claims"][ev["claim_id"]]
        before = {k: claim[k] for k in ("text", "confidence", "evidence")}
        claim.update(action=ev["action"], text=ev["text"], confidence=ev["confidence"],
                     reply=ev["reply"], evidence=ev["evidence"])
        _history(state, ev["claim_id"], ev, state["teams"][claim["team"]]["name"],
                 {"defend": "defended", "revise": "revised", "concede": "conceded"}[ev["action"]],
                 ev["reply"], before=before,
                 after={k: ev[k] for k in ("text", "confidence", "evidence")})
    elif kind == "challenge.reviewed":
        ch = state["challenges"][ev["id"]]
        ch.update(outcome=ev["outcome"], note=ev["note"])
        _history(state, ch["claim_id"], ev, "Challenger",
                 "kept the objection as dissent" if ev["outcome"] == "stands" else "found the objection resolved",
                 ev["note"], challenge=ev["id"])
    elif kind == "claim.ruled":
        claim = state["claims"][ev["claim_id"]]
        claim.update(verdict=ev["verdict"], confidence=ev["confidence"], reason=ev["reason"],
                     ruled_by=ev["by"], rule_note=ev["rule_note"])
        _history(state, ev["claim_id"], ev, ev["by"], f"ruled it {ev['verdict']}", ev["reason"],
                 confidence=ev["confidence"], rule_note=ev["rule_note"])
    elif kind == "answered":
        state["answer"] = ev["answer"]
    elif kind == "baseline.answered":
        state["baseline"] = ev["answer"]
    elif kind == "run.ended":
        state.update(status=ev["status"], error=ev["error"], ended=ev["at"], gate=None)
        if ev["status"] != "done":
            for agent in state["agents"].values():
                if agent["status"] == "working":
                    agent["status"] = "stopped"
    else:
        raise ValueError(f"unknown event {kind}")


def compare(state: dict) -> dict:
    """The organization and the single agent, measured the same way."""
    def side(baseline: bool) -> dict:
        evidence = [e for e in state["evidence"].values() if e["baseline"] == baseline]
        agents = [a for k, a in state["agents"].items() if (k == "baseline") == baseline]
        costs = [a["cost"] for a in agents if a["cost"] is not None]
        return {"quotes": len(evidence), "sites": len({e["site"] for e in evidence}),
                "found": sum(e["status"] == "found" for e in evidence),
                "not_found": sum(e["status"] == "not_found" for e in evidence),
                "unreachable": sum(e["status"] in ("unreachable", "partial") for e in evidence),
                "tokens": sum(a["tokens"] for a in agents),
                "seconds": sum(a.get("seconds", 0) for a in agents), "calls": len(agents),
                "cost": round(sum(costs), 2) if costs and len(costs) == len(agents) else None}

    claims = list(state["claims"].values())
    org = side(False)
    org.update(claims=len(claims),
               killed=sum(c["verdict"] == "killed" for c in claims),
               contested=sum(c["verdict"] == "contested" for c in claims),
               changed=sum(c["action"] in ("revise", "concede") for c in claims),
               dissent=len(state["answer"]["dissent_ids"]) if state["answer"] else
               sum(c["outcome"] == "stands" for c in state["challenges"].values()))
    single = side(True)
    single["claims"] = len((state["baseline"] or {}).get("claims", []))
    return {"org": org, "single": single}
