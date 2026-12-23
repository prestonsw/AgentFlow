"""A made-up question with scripted agents, to see the whole app without an account or a cost.

Only the agents' words are scripted. The engine, the quote checks, the gates and the rules are
the real ones, run against the made-up documents below.
"""

from __future__ import annotations

import asyncio
import copy
import re

from . import schemas
from .backends import Result
from .checks import Unreachable

QUESTION = "Will Harlow Bakery keep its pricing power after a rival opens?"

_FILLER = (" This document is part of a made-up example that comes with the app. The town, the bakeries "
           "and every number in it are invented, and nothing here describes a real business. The text is "
           "long enough for the program that looks up quotes to treat it as a readable page.")

DOCS = {
    "https://harlow.example/ledger": "Harlow Bakery ledger. The plain loaf went from $7.50 to $9.00 in March, "
        "and weekly loaves sold fell from 410 to 395. Flour cost $1.10 a loaf in March and $0.95 in October.",
    "https://survey.example/elm-street": "Elm Street survey, October 2026. Of 120 customers asked, 71 said they "
        "would keep buying the loaf at $9.00. Another 22 said they would switch if a cheaper loaf was sold nearby.",
    "https://town.example/permits": "Town permits. Millstone Bakery has a permit to open at 14 Elm Street on "
        "1 February 2027. The permit covers baking and retail sale.",
    "https://millstone.example/flyer": "Millstone Bakery flyer. Our country loaf is $6.00 in opening week. "
        "After that the regular price will be $8.50.",
    "https://paper.example/dunmore": "The Valley Paper. When a second bakery opened in Dunmore in 2024, loaf "
        "prices there fell by about 15 percent within six months. Dunmore's first bakery had raised prices twice that year.",
}


def fetch(url: str) -> str:
    if url not in DOCS:
        raise Unreachable("the site answered 404")
    return DOCS[url] + _FILLER


def _ev(url: str, title: str, publisher: str, kind: str, quote: str, published: str = "October 2026") -> dict:
    return {"url": url, "title": title, "publisher": publisher, "published": published,
            "source_type": kind, "quote": quote}


LEDGER = _ev("https://harlow.example/ledger", "Ledger", "Harlow Bakery", "primary",
             "The plain loaf went from $7.50 to $9.00 in March, and weekly loaves sold fell from 410 to 395.")
DEAL = _ev("https://harlow.example/ledger", "Ledger", "Harlow Bakery", "primary",
           "Harlow holds the only lease on Elm Street that allows a bakery until 2030.")
FLOUR = _ev("https://harlow.example/ledger", "Ledger", "Harlow Bakery", "primary",
            "Flour cost $1.10 a loaf in March and $0.95 in October.")
SURVEY = _ev("https://survey.example/elm-street", "Elm Street survey", "Elm Street Traders", "data",
             "Of 120 customers asked, 71 said they would keep buying the loaf at $9.00.")
SWITCH = _ev("https://survey.example/elm-street", "Elm Street survey", "Elm Street Traders", "data",
             "Another 22 said they would switch if a cheaper loaf was sold nearby.")
PERMIT = _ev("https://town.example/permits", "Permit register", "The town", "primary",
             "Millstone Bakery has a permit to open at 14 Elm Street on 1 February 2027.")
FLYER = _ev("https://millstone.example/flyer", "Opening flyer", "Millstone Bakery", "primary",
            "Our country loaf is $6.00 in opening week.")
REGULAR = _ev("https://millstone.example/flyer", "Opening flyer", "Millstone Bakery", "primary",
              "After that the regular price will be $8.50.")
DUNMORE = _ev("https://paper.example/dunmore", "A second bakery for Dunmore", "The Valley Paper", "news",
              "When a second bakery opened in Dunmore in 2024, loaf prices there fell by about 15 percent within six months.")

FRAME = {
    "proposition": "Harlow Bakery will still charge $8.00 or more for its plain loaf on 30 June 2027.",
    "yes_means": "The price list on 30 June 2027 shows the plain loaf at $8.00 or more.",
    "no_means": "The price list on that day shows less than $8.00, or the loaf is only sold on offer below it.",
    "definitions": ["Pricing power: keeping a price without losing enough customers to regret it"],
    "explanations": [
        {"label": "Loyal customers", "explanation": "Harlow's customers barely reacted to the last price rise, so a rival will not force a cut."},
        {"label": "New competition", "explanation": "Harlow could charge $9.00 only because it was alone. A cheaper rival on the same street ends that."}],
}


def _finding(text: str, confidence: int, falsifier: str, *evidence: dict) -> dict:
    return {"text": text, "confidence": confidence, "falsifier": falsifier, "evidence": list(evidence)}


def _notes(against: str) -> dict:
    return {"against_my_brief": against, "not_found": "Harlow's own plans for 2027 prices."}


# In the order the four researchers are numbered: two on team A, then two on team B.
RESEARCH = [
    {"findings": [
        _finding("Harlow raised its loaf price by 20% and sold only about 4% fewer loaves.", 85,
                 "Sales figures showing a larger drop later in the year", LEDGER),
        _finding("No rival can open on Elm Street because Harlow holds the only bakery lease.", 75,
                 "A permit for another bakery on the street", DEAL)],
     **_notes("Another bakery has applied for a permit.")},
    {"findings": [
        _finding("Most customers say they would keep paying $9.00.", 70,
                 "Customers leaving once a rival opens", SURVEY)],
     **_notes("Nearly one customer in five says they would switch.")},
    {"findings": [
        _finding("Millstone Bakery is cleared to open on the same street on 1 February 2027.", 92,
                 "The permit being withdrawn or the opening delayed past June", PERMIT),
        _finding("Millstone will sell its loaf for $6.00, a third less than Harlow.", 80,
                 "A regular price close to Harlow's", FLYER),
        _finding("Harlow's flour costs have fallen, so it can afford a cut.", 40,
                 "Other costs rising", FLOUR)],
     **_notes("Harlow lost few customers after its last price rise.")},
    {"findings": [
        _finding("Loaf prices in Dunmore fell about 15% after a second bakery opened, which would put Harlow below $8.00.",
                 65, "Other towns where prices held", DUNMORE, SWITCH)],
     **_notes("Dunmore is a single case.")},
]

POSITIONS = [
    {"headline": "Harlow keeps its price because its customers have already shown they will pay it.", "confidence": 78,
     "strongest_rival": "Customers stayed because there was nowhere else to go, and that changes in February.",
     "claims": [
         {"finding_ids": ["F101"], "text": "Harlow raised its loaf price by 20% and sold only about 4% fewer loaves.",
          "confidence": 82, "matters_because": "Customers who stay through a rise are unlikely to leave over a small gap.",
          "falsifier": "A larger drop in later sales figures"},
         {"finding_ids": ["F201"], "text": "Most customers say they would keep paying $9.00.", "confidence": 68,
          "matters_because": "It suggests demand holds at today's price.", "falsifier": "Customers leaving once a rival opens"},
         {"finding_ids": ["F102"], "text": "No rival can open on Elm Street because Harlow holds the only bakery lease.",
          "confidence": 60, "matters_because": "Without a rival there is no pressure to cut.",
          "falsifier": "A permit for another bakery"}],
     "dropped": []},
    {"headline": "A cheaper bakery on the same street will push Harlow's loaf below $8.00.", "confidence": 70,
     "strongest_rival": "Harlow's customers are loyal and the price gap turns out to be small.",
     "claims": [
         {"finding_ids": ["F302"], "text": "Millstone will sell its loaf for $6.00, a third less than Harlow.",
          "confidence": 78, "matters_because": "A gap that size would pull customers away.",
          "falsifier": "A regular price close to Harlow's"},
         {"finding_ids": ["F401"], "text": "Loaf prices in Dunmore fell about 15% after a second bakery opened, which would put Harlow below $8.00.",
          "confidence": 62, "matters_because": "It is the closest example of what happens next.",
          "falsifier": "Other towns where prices held"},
         {"finding_ids": ["F301"], "text": "Millstone Bakery is cleared to open on the same street on 1 February 2027.",
          "confidence": 92, "matters_because": "The rival arrives five months before the date that settles this.",
          "falsifier": "The opening being delayed past June"}],
     "dropped": [{"finding_id": "F303", "reason": "Being able to afford a cut is not a reason to make one."}]},
]


def _check(id_: str, verdict: str, note: str) -> dict:
    return {"evidence_id": id_, "verdict": verdict, "note": note}


CHALLENGE = {
    "evidence_checks": [
        _check("E101", "supports", "The ledger shows the price and the sales figures."),
        _check("E102", "does_not_support", "The ledger says nothing about a lease."),
        _check("E201", "supports", "The survey reports 71 of 120."),
        _check("E301", "supports", "The register lists the permit and the date."),
        _check("E302", "misleading", "The next sentence says the regular price will be $8.50."),
        _check("E401", "supports", "The paper reports the 15 percent fall."),
        _check("E402", "supports", "The survey reports 22 of 120.")],
    "challenges": [
        {"claim_id": "C2", "severity": "fatal", "counter_evidence": [REGULAR],
         "text": "The $6.00 price is for opening week only. The same flyer gives a regular price of $8.50, which is 50 cents below Harlow, not a third."},
        {"claim_id": "C3", "severity": "minor", "counter_evidence": [SWITCH],
         "text": "What people say in a survey is weak evidence of what they do, and 22 of the 120 said they would switch."},
        {"claim_id": "C4", "severity": "major", "counter_evidence": [],
         "text": "This is one town, and the bakery there had raised prices twice that year. A 15% fall from a peak does not carry over to Harlow."},
        {"claim_id": "C5", "severity": "fatal", "counter_evidence": [PERMIT],
         "text": "The lease quote is not in the ledger, and the town has already given another bakery a permit on Elm Street."}],
}

def _answer(claim_id: str, action: str, confidence: int, reply: str, evidence_ids: list[str], text: str = "") -> dict:
    return {"claim_id": claim_id, "action": action, "text": text, "confidence": confidence, "reply": reply,
            "evidence_ids": evidence_ids, "new_evidence": []}


RESPONSES = [
    {"responses": [
        _answer("C1", "defend", 82, "The challenger raised nothing against this one.", ["E101"]),
        _answer("C3", "revise", 58, "Fair. The survey shows both, so the claim now says both.", ["E201", "X02"],
                "Most customers say they would keep paying $9.00, though about one in five say they would switch to a cheaper loaf."),
        _answer("C5", "concede", 3, "We cannot find the lease either, and the permit rules it out.", [])],
     "rival_objections": [
        {"claim_id": "C4", "severity": "major", "text": "Harlow at $7.65 would be cheaper than Millstone's regular $8.50, which makes a cut that deep unlikely."}]},
    {"responses": [
        _answer("C2", "revise", 74, "The objection is right. We quoted the opening offer as if it were the regular price.", ["X01"],
                "After opening week, Millstone will sell its loaf for $8.50, which is 50 cents less than Harlow."),
        _answer("C4", "defend", 45, "It is one case, but it is the only nearby one, and it is recent. We have lowered our confidence.",
                ["E401", "E402"]),
        _answer("C6", "defend", 92, "The challenger raised nothing against this one.", ["E301"])],
     "rival_objections": [
        {"claim_id": "C1", "severity": "major", "text": "Those sales held when Harlow was the only bakery on the street. They say little about a street with two."}]},
]

REVIEW = {"reviews": [
    {"challenge_id": "D1", "outcome": "resolved", "note": "The claim now uses the regular price."},
    {"challenge_id": "D2", "outcome": "resolved", "note": "The claim now includes the people who would switch."},
    {"challenge_id": "D3", "outcome": "stands", "note": "Being the only nearby case does not make it a good comparison."},
    {"challenge_id": "D4", "outcome": "resolved", "note": "Conceded."},
    {"challenge_id": "R1", "outcome": "stands", "note": "Nobody explained why Harlow would go below its rival."},
    {"challenge_id": "R2", "outcome": "stands", "note": "The sales figures all come from before there was a rival."}]}

RULINGS = {"rulings": [
    {"claim_id": "C1", "verdict": "survived", "confidence": 74, "reason": "The ledger is a primary record. It covers a street with one bakery, so it counts for less after February."},
    {"claim_id": "C2", "verdict": "survived", "confidence": 78, "reason": "As revised, it matches the flyer."},
    {"claim_id": "C3", "verdict": "survived", "confidence": 58, "reason": "As revised, it reports both sides of the survey."},
    {"claim_id": "C4", "verdict": "contested", "confidence": 30, "reason": "One town that differs in a way that matters, and two objections stand."},
    {"claim_id": "C5", "verdict": "killed", "confidence": 2, "reason": "The quote does not exist and the permit contradicts it."},
    {"claim_id": "C6", "verdict": "survived", "confidence": 93, "reason": "The permit register is the original record."}]}

ANSWER = {
    "answer": "Harlow will probably still charge $8.00 or more in June 2027, though perhaps not $9.00. The rival is real, but its regular price is close to Harlow's.",
    "probability": 76, "low": 60, "high": 86,
    "reasoning": "A rival opens in February (C6) at $8.50 (C2), so matching it would still leave Harlow above $8.00. Customers put up with the last rise (C1), though some say they would switch (C3). The Dunmore example (C4) points to a deeper fall and is contested.",
    "claim_ids": ["C1", "C2", "C3", "C4", "C6"],
    "dissent": "Harlow's sales record comes from a street with one bakery, so loyalty may be overstated. That is why the range reaches down to 60.",
    "would_change": ["Millstone keeping its $6.00 price after opening week", "Harlow's sales in the first month after Millstone opens"]}

SINGLE = {
    "answer": "Harlow will probably have to cut its price below $8.00. A rival is opening on the same street at $6.00.",
    "probability": 35, "low": 20, "high": 50,
    "reasoning": "A price a third lower on the same street is hard to ignore, and prices fell in Dunmore in the same situation.",
    "claims": [
        {"text": "Millstone will undercut Harlow by a third.", "confidence": 80, "evidence": [FLYER]},
        {"text": "Prices fall when a second bakery opens.", "confidence": 65, "evidence": [DUNMORE]},
        {"text": "Millstone opens on 1 February 2027.", "confidence": 92, "evidence": [PERMIT]}],
    "would_change": ["Signs that Harlow's customers are staying"]}


class ScriptedBackend:
    name = "scripted"

    def __init__(self, pace: float = 1.0):
        self.pace = pace

    def _pick(self, system: str, prompt: str, schema: dict) -> tuple[dict, float]:
        team_a = FRAME["explanations"][0]["explanation"] in prompt or '"id": "C1"' in prompt.split("</your_claims>")[0]
        outside = "everyone who is not the subject" in system
        if schema is schemas.FINDINGS:
            return RESEARCH[(0 if team_a else 2) + outside], 3 + outside + 2 * (not team_a)
        if schema is schemas.TEAM_POSITION:
            return POSITIONS[0 if team_a else 1], 2
        if schema is schemas.RESPONSES:
            data = copy.deepcopy(RESPONSES[0 if team_a else 1])
            yours = set(re.findall(r'"id": "Y\d+",\s*"claim_id": "(C\d+)"', prompt))
            for answer in data["responses"]:
                if answer["claim_id"] in yours:
                    answer["reply"] += " (You objected to this claim. In real research the team would answer you here.)"
            return data, 3 if team_a else 4
        return {id(schemas.FRAME): (FRAME, 1.5), id(schemas.CHALLENGES): (CHALLENGE, 4),
                id(schemas.REVIEW): (REVIEW, 2), id(schemas.RULINGS): (RULINGS, 3),
                id(schemas.ANSWER): (ANSWER, 2), id(schemas.BASELINE): (SINGLE, 8)}[id(schema)]

    async def run(self, system, prompt, schema, web, activity) -> Result:
        data, seconds = self._pick(system, prompt, schema)
        if web:
            for url in list(DOCS)[:3]:
                await asyncio.sleep(seconds / 3 * self.pace)
                activity(f"Opened {url}")
        else:
            await asyncio.sleep(seconds * self.pace)
        return Result(data)
