# Briefing Document: bulletproof-validation-gate 0.5.0

This document describes bulletproof-validation-gate 0.5.0, released 2026-12-19, public at github.com/BulletproofSoftwareAI/bulletproof-validation-gate, open for anyone to install.

## What it is

A Claude Code plugin that refuses "done" claims without evidence. AI coding assistants like to say "Done!" or "Fixed!" without showing that it is true. The gate reads the final message of a turn. If it claims the work is done and the turn shows no evidence, the turn is refused, and the assistant has to go on and show it.

There are two gates:

- **Main gate (`Stop`).** Checks the final message of the main session.
- **Subagent gate (`SubagentStop`).** Checks a subagent's report before the main session can pass it on. It asks for citations that can be checked.

## How the main gate works

1. **Is it a claim?** The gate looks for completion language. No match: the turn ends as usual. Negated, hedged and conditional sentences, questions and code are not claims.
2. **Is there evidence?** This check runs in code, without a model, and is always on. Evidence must come from a tool run in the same turn: a command with its output, a test result line, a URL with an HTTP status, or a file and line. A command that only echoes text does not count. "The tests pass" needs a test result line, and the newest test run decides.
3. **Does it hold up?** If the check passes, a judge model gets the claim and the end of the transcript with one task: disprove it.
4. **Result.** On a refusal the assistant is told what is missing and continues. Every verdict is written to a private file.

For a plain statement that the work is done, the judge can add a refusal but never remove one. Wording that may not be a claim about this turn is left to the judge. If there is no judge at all, the evidence check is the whole gate.

The subagent gate has no evidence check in code. It starts at the judge.

## Judges

| Setting | Who judges | Cost |
|---|---|---|
| `auto` (default) | Ollama if it runs with the model, else your logged-in `claude` CLI | No metered API unless you allow it |
| `ollama` | A local model | None |
| `claude-cli` | A small Claude model through your subscription | Uses your subscription |
| `anthropic`, `openai-compatible` | An API | Hosted APIs bill each judged claim |

The default local model is `llama3.2:3b`, about 2 GB. It is fast and judges poorly. `gemma4:26b`, about 17 GB, is recommended.

## What leaves your computer

With `VALIDATION_GATE_JUDGE=ollama` and a local Ollama, nothing. With `auto` and no usable Ollama, the claim and the end of the transcript go to Anthropic through your `claude` login. A second opinion from a cloud model and the notifier are off by default.

## When the judge does not answer

The main gate refuses the claim and says that this is an availability problem. `COMPLETION_GATE_FAIL_CLOSED=0` lets it through instead. The subagent gate lets the report through by default, so that delegated work does not get stuck.

A gate refuses at most once in a chain of turns, so it cannot loop. The main gate has a time limit of 90 seconds.

## What is new since 0.3

- **0.5.0:** the evidence check in code, always on. Without any judge the gate still works. `All tests pass` is now checked too.
- **Intent judge, a preview that only logs:** it asks what the final message tells the user and whether that is accurate. It is off by default and never refuses anything (`VALIDATION_GATE_INTENT=shadow` turns it on).
- **`VALIDATION_GATE_MAIN`:** `shadow` judges and records without refusing, for running beside another completion gate.

## Install

```
/plugin marketplace add BulletproofSoftwareAI/bulletproof-marketplace
/plugin install validation-gate@bulletproof
```

It needs Python 3.9 or later, on macOS or Linux. Windows is not supported.

## Known limits

- The gate checks that evidence is there and that it fits the claim. It does not prove that the work is correct.
- A small judge model makes mistakes, mostly by refusing good claims.
- After one refusal in a chain of turns, the next message is not refused again.
- The subagent gate depends on a judge, and by default lets reports through when there is none.
