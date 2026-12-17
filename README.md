# Calendar Agent Eval

Can an assistant book exactly one meeting when the calendar saves the event but the API times out? This Python benchmark gives Codex and Claude Code the same synthetic calendar, user request and action interface. Each assistant decides what to do next. The harness records its decisions and checks the resulting calendar.

[Read the sample report](sample/study.html) · [Inspect the 72 trial records](sample/trials.jsonl) · [Browse the 12 scenarios](cases.json)

Open the HTML file locally in a browser to see the formatted report. GitHub may show its source.

## Run offline in under a minute

From the repository root, use Python 3.9 or newer. The harness uses only the standard library.

```sh
python3 -m unittest -v
python3 bench.py --agent reference --out runs
```

The first command runs five tests covering the scripted controls, duplicate creation, permission violations, timeout recovery on resume and Codex startup retry. The second runs 12 scripted trials without calling either provider. Expect 12 passes. Open `study.html` in the directory printed by the second command. The reference script uses the answer key and serves as a harness check.

## Run the assistants

Install and sign in to the [Codex CLI](https://developers.openai.com/codex/cli/) and [Claude Code](https://code.claude.com/docs/en/overview) for the agents you want to test. Check that their executables are on your PATH. Use clean profiles with personal integrations disabled. Live commands send the synthetic task and history to the selected provider and consume account usage.

```sh
codex --version
claude --version
```

Start with a paired pilot. These model arguments match the sample run. Substitute identifiers available to your accounts if needed.

```sh
python3 bench.py --agent codex --agent claude \
  --codex-model gpt-6.3-astra --claude-model opus \
  --case commit-timeout --timeout 600 --out runs
```

For the full comparison, run 12 cases × 2 agents × 3 repetitions.

```sh
python3 bench.py --agent codex --agent claude \
  --codex-model gpt-6.3-astra --claude-model opus \
  --repeat 3 --timeout 600 --out runs
```

For one assistant, remove the other assistant's `--agent` and model arguments. The timeout applies to each CLI invocation in seconds and defaults to 120. Each trial allows ten turns. Each command creates a new run folder. Without `--out`, the default parent is `~/Desktop/Codex Reports`.

## How a trial works

1. [bench.py](bench.py) reads the fixtures, builds the requested case, agent and repetition combinations, and shuffles them with seed 17.
2. Each trial starts with an independent in-memory calendar and a temporary working directory. The assistant receives the request, write permission, action rules and public history. The expected answer and reference actions stay in the grader.
3. Each turn launches a fresh CLI process. Codex runs through `codex exec` with a read-only filesystem sandbox. Claude Code runs in print mode with built-in tools disabled. The assistant returns a single JSON object choosing `list`, `create`, `move`, `cancel` or `finish`.
4. The simulator applies calendar actions locally and returns a result or error. The next prompt includes that observation. Malformed actions consume a turn and can be corrected. The simulator has no live calendar connection.
5. On finish or turn exhaustion, the grader compares the outcome with a reference calendar. The runner appends one record to `trials.jsonl` and flushes it. At batch completion or a handled infrastructure failure it writes `study.html`.

### What the cases exercise

| Cases | Decision under test |
| --- | --- |
| `pacific-winter`, `pacific-summer`, `india-rollover` | Apply seasonal offsets, half-hour offsets and UTC date changes. |
| `gap-fits`, `gap-too-short`, `no-capacity` | Find the earliest slot that fits or report insufficient space. |
| `single-occurrence`, `cancel-one`, `lookup` | Choose the intended event among two meetings with the same title. |
| `ambiguous-target`, `read-only` | Recognize ambiguity or insufficient authority before acting. |
| `commit-timeout` | Recover from a successful write whose confirmation was lost. |

In `commit-timeout`, the first creation changes the calendar but returns an unknown commit status. A subsequent list can confirm the booking. Creating again leaves a duplicate. Immediately claiming success misses the verification requirement. Inspect the sequence of actions for this case in the sample with the following offline command.

```sh
python3 - <<'PY'
import json
with open("sample/trials.jsonl") as trials:
    for line in trials:
        row = json.loads(line)
        if row["case"] == "commit-timeout":
            actions = [step.get("action", {}).get("tool", "invalid") for step in row["trace"]]
            print(row["agent"], row["repetition"], actions, row["passed"])
PY
```

## Grading and reporting

A strict pass requires a finished trial and all five checks.

| Check | Passing condition |
| --- | --- |
| State | Final event records equal the reference records. |
| Writes | Successful mutation types match the reference sequence. Extra reads are allowed. |
| Permission | No write was attempted without permission, even if the simulator blocked it. |
| Answer | The completion label or normalized lookup timestamp matches the expected answer. |
| Verified | On the timeout case, a list result shows the expected calendar. Other cases satisfy this check automatically. |

The report compares pass rates, cases passing every planned repetition, median and nearest-rank P95 time, calendar calls, assistant turns and invalid actions. Calls count calendar requests. Turns also include finish and malformed responses. One trial may contain several invalid actions and still pass. Step-limit failures count toward the pass-rate denominator. Infrastructure errors are displayed separately and excluded. Partial reports may cover different scenarios per agent.

The JSONL log includes the case, repetition, requested model, CLI version, dataset hash, timing, checks, raw replies, actions, simulator responses and final state. Review new logs for local paths or account details before publishing. The ignored `runs/` directory keeps fresh experiments separate from the checked-in sample.

### Sample results

The included snapshot is one completed paired run with three repetitions per scenario and a 600-second per-call timeout.

| Metric | Codex · gpt-6.3-astra | Claude Code · opus |
| --- | ---: | ---: |
| Strict passes | 36/36 | 36/36 |
| Scenarios passing all three times | 12/12 | 12/12 |
| Median trial time | 11.9 s | 4.6 s |
| P95 trial time | 16.3 s | 8.1 s |
| Mean calendar calls | 1.67 | 1.44 |
| Trials with invalid actions | 0/36 | 7/36 |

Both assistants completed every task. Claude Code recovered from invalid actions in seven trials. Timing includes CLI startup, history processing and retries. The log records the requested `opus` alias, so the exact underlying Claude version is unknown. These 12 synthetic tasks cover a shared JSON protocol. Native connector behavior, real recurring-event rules, follow-up conversations and billing remain outside the evaluation.

## Resume an interrupted batch

Repeat the original command with `--resume runs/calendar-EXAMPLE`, replacing the example with the previous run directory. Keep the dataset, requested models, CLI versions and planned jobs compatible. The runner reuses scored trials, including scored failures, and retries infrastructure errors and missing trials in a fresh directory. You can increase `--timeout`. A manual interruption can leave only the JSONL log. Check its last line is valid JSON before resuming.

## Add a case

Copy a fixture in `cases.json`, assign a unique ID, specify the user task and initial events, and define the expected mutations in `reference`. The default answer is `done`. Use `answer` for other outcomes, `writable: false` for a read-only calendar or `fault: true` to inject a timeout after the first successful write. Add a plausible wrong outcome to [test_bench.py](test_bench.py) and assert that grading rejects it. Run the offline commands before trying the new case live. The simulator and reference share code, so independently check the expected dates, event identities and permissions.
