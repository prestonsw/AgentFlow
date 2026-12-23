"""The shape of every agent's answer.

Each agent must return JSON that fits one of these. They stay inside the subset of JSON Schema
that strict tool use accepts (every property required, no extra ones, no numeric limits), so
limits such as "0 to 100" are applied in code when the answer is used.
"""

from __future__ import annotations

STR = {"type": "string"}
INT = {"type": "integer"}


def obj(**props) -> dict:
    return {"type": "object", "properties": props, "required": list(props),
            "additionalProperties": False}


def arr(items: dict) -> dict:
    return {"type": "array", "items": items}


def enum(*values: str) -> dict:
    return {"type": "string", "enum": list(values)}


def text(description: str) -> dict:
    return {"type": "string", "description": description}


CONFIDENCE = {"type": "integer", "description": "0 to 100: the chance that this is true"}

EVIDENCE = obj(
    url=text("The page the quote is on"),
    title=text("Title of the page"),
    publisher=text("Who published it"),
    published=text("Publication date, or 'unknown'"),
    source_type=enum("primary", "data", "academic", "news", "analyst", "other"),
    quote=text("Copied word for word from the page, one or two sentences"),
)

FRAME = obj(
    proposition=text("The question as one statement that will turn out true or false"),
    yes_means=text("What you would observe if the statement is true, with numbers and dates"),
    no_means=text("What you would observe if it is false"),
    definitions=arr(STR),
    explanations=arr(obj(
        label=text("Two to four words"),
        explanation=text("The starting explanation this team will test, in one or two sentences"),
    )),
)

FINDINGS = obj(
    findings=arr(obj(
        text=text("One claim that could be shown to be wrong"),
        confidence=CONFIDENCE,
        falsifier=text("What would show this claim is wrong"),
        evidence=arr(EVIDENCE),
    )),
    against_my_brief=text("The strongest thing you found against the explanation you were given"),
    not_found=text("What you looked for and could not find"),
)

TEAM_POSITION = obj(
    headline=text("The team's explanation in one sentence, after seeing the evidence"),
    confidence=CONFIDENCE,
    strongest_rival=text("The best competing explanation, stated fairly"),
    claims=arr(obj(
        finding_ids=arr(STR),
        text=text("The claim the team puts forward"),
        confidence=CONFIDENCE,
        matters_because=text("How this claim bears on the proposition"),
        falsifier=STR,
    )),
    dropped=arr(obj(finding_id=STR, reason=STR)),
)

CHALLENGES = obj(
    evidence_checks=arr(obj(
        evidence_id=STR,
        verdict=enum("supports", "misleading", "does_not_support", "could_not_open"),
        note=text("What the source says, in one sentence"),
    )),
    challenges=arr(obj(
        claim_id=STR,
        severity=enum("fatal", "major", "minor"),
        text=text("The objection, specific enough to answer"),
        counter_evidence=arr(EVIDENCE),
    )),
)

RESPONSES = obj(
    responses=arr(obj(
        claim_id=STR,
        action=enum("defend", "revise", "concede"),
        text=text("The claim as it now stands (unchanged when defending)"),
        confidence=CONFIDENCE,
        reply=text("Answer to the objections"),
        evidence_ids=arr(text("Evidence the claim now rests on: its own, or from an objection to it")),
        new_evidence=arr(EVIDENCE),
    )),
    rival_objections=arr(obj(
        claim_id=STR,
        severity=enum("fatal", "major", "minor"),
        text=text("Why this claim from another team is wrong or overstated"),
    )),
)

REVIEW = obj(
    reviews=arr(obj(
        challenge_id=STR,
        outcome=enum("resolved", "stands"),
        note=text("Why, in one sentence"),
    )),
)

RULINGS = obj(
    rulings=arr(obj(
        claim_id=STR,
        verdict=enum("survived", "contested", "killed"),
        confidence=CONFIDENCE,
        reason=text("Why it survived or died, naming the evidence or objection that decided it"),
    )),
)

ANSWER = obj(
    answer=text("The answer in two or three sentences"),
    probability={"type": "integer", "description": "0 to 100: the chance the proposition is true"},
    low={"type": "integer", "description": "Low end of a plausible range for that chance"},
    high={"type": "integer", "description": "High end of a plausible range for that chance"},
    reasoning=text("How the claims lead to the answer, citing claim ids such as C3"),
    claim_ids=arr(STR),
    dissent=text("What the standing objections say, and why they did not change the answer"),
    would_change=arr(STR),
)

BASELINE = obj(
    answer=text("The answer in two or three sentences"),
    probability=ANSWER["properties"]["probability"],
    low=ANSWER["properties"]["low"],
    high=ANSWER["properties"]["high"],
    reasoning=STR,
    claims=arr(obj(text=STR, confidence=CONFIDENCE, evidence=arr(EVIDENCE))),
    would_change=arr(STR),
)


def problems(schema: dict, value, at: str = "answer") -> list[str]:
    """What is wrong with a value, checked against the subset of JSON Schema used above."""
    kind = schema["type"]
    if kind == "object":
        if not isinstance(value, dict):
            return [f"{at} should be an object"]
        out = [f"{at}.{k} is missing" for k in schema["required"] if k not in value]
        out += [f"{at}.{k} is not expected" for k in value if k not in schema["properties"]]
        for k, sub in schema["properties"].items():
            if k in value:
                out += problems(sub, value[k], f"{at}.{k}")
        return out
    if kind == "array":
        if not isinstance(value, list):
            return [f"{at} should be a list"]
        return [p for i, v in enumerate(value) for p in problems(schema["items"], v, f"{at}[{i}]")]
    if kind == "integer":
        ok = isinstance(value, int) and not isinstance(value, bool)
        return [] if ok else [f"{at} should be a whole number"]
    if not isinstance(value, str):
        return [f"{at} should be text"]
    if "enum" in schema and value not in schema["enum"]:
        return [f"{at} should be one of {', '.join(schema['enum'])}"]
    return []
