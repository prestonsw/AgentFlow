# agentflow

A research organization made of AI agents, on a canvas that follows each claim. You see who
proposed it, what it rests on, who challenged it, what changed, and why it survived or died.

![The canvas after a run](docs/canvas.png)

*The scripted example that comes with the app. The question and all the documents are made up.*

## Start it

You need Python 3.10 or later.

```bash
git clone https://github.com/prestonsw/agentflow
cd agentflow
python3 -m venv .venv
.venv/bin/pip install -e .        # Windows: .venv\Scripts\pip install -e .
.venv/bin/agentflow               # Windows: .venv\Scripts\agentflow
```

Your browser opens. **Play the example** works straight away: scripted agents, no account, about a
minute.

Real research needs Claude. The app makes the calls itself, so there is nothing to connect to it.
It uses whichever of these it finds first:

1. **The Claude API**, if `ANTHROPIC_API_KEY` is set or you have signed in with `ant auth login`
   ([ant CLI](https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart)).
2. **Claude Code**, if the `claude` command is installed and signed in. No key needed.

`--backend api` or `--backend claude-code` picks one. Either way the use counts against that
account. With the default two teams of two, one question is 14 agent jobs, eight of which search the
web, so try the example first.

## What happens to a question

| Step | Who | What |
| --- | --- | --- |
| Frame | Lead | Turns the question into one statement that will turn out true or false, and gives each team a different starting explanation. **You can edit all of it.** |
| Research | Four researchers | Two per team, working separately. Each reports findings with word-for-word quotes. |
| Position | Team leads | Choose which findings become claims. Dropped findings are kept, with the reason. |
| Challenge | Challenger | Opens the sources, judges each quote, looks for evidence against each claim. **You can add objections.** |
| Respond | Team leads | Defend, revise or concede each claim. They now see the other team's claims and can object to them. |
| Review | Challenger | Says which objections were met. The rest become dissent. |
| Rule | Lead | Survived, contested or killed, with a reason. **You can change a ruling.** |
| Answer | Lead | An answer, a probability and a range, from the claims that are left. |

A single agent works on the same statement at the same time, with the same model and tools.
**Compare** puts the two side by side.

## How bias is meant to get filtered out

Some of this is only asked of the agents. The rest is enforced by the app:

- **Teams can't see each other** until the challenges are in.
- **Judges aren't told whose claim it is.** The challenger and the lead see claim numbers, dealt out
  in turn, without team names. (The lead did write the starting explanations, so it may guess.)
- **Every quote is looked up on its page by a program.** A quote that isn't there is marked, and
  everyone after that sees the mark. This proves the words exist, not that they support the claim.
  Pages that block programs are marked as unchecked, not as wrong.
- **A claim with no verified evidence can't survive.** It is held at contested at best.
- **A conceded claim is dead,** whatever the lead says.
- **Dissent can't be dropped.** Every objection that still stands against a claim in play is shown
  with the answer, even if the lead doesn't mention it.

All the agents are the same model, so they can share a blind spot. Separate teams don't fix that.

## Runs

Each run is a folder in `agentflow-runs/`: the list of events, and each agent's finished work. If a
run fails or you stop it, **Resume** carries on without repeating the jobs that finished.

## Your own organization

Copy [`org.json`](src/agentflow/org.json), change the teams, researchers, model, effort or search
limit, and start with `agentflow --org my-org.json`. The search limit is exact with the API and a
request with Claude Code. The default model, Claude Opus 5.6, needs an API account with 30-day data
retention.

## Working on it

```bash
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
```

`orchestrator.py` is the process above, `state.py` turns events into what you see, `checks.py` looks
up quotes, `backends.py` talks to Claude and `prompts.py` is what each agent is told. The page in
`static/` has no build step. Its wire routing (`canvas-core.js`) and its look come from
[analysis-graph](https://github.com/prestonsw/analysis-graph), and the server is built the same way,
so a VS Code extension can show it in a tab later.
