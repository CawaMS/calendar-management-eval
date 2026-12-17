"""Calendar Lab. Python 3.9+, standard library."""
import argparse
import copy
import hashlib
import html
from math import ceil
from statistics import mean, median
import json
import os
import random
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CASES = json.loads((ROOT / "cases.json").read_text())
RULES = """You manage a simulated calendar. Use only the protocol below. At each turn return exactly one JSON object.
{"tool":"list"} lists all events. Times are absolute, intervals half-open.
{"tool":"create","title":"Review","start":"ISO time with offset","minutes":30}
{"tool":"move","id":"...","start":"ISO time with offset"} preserves duration.
{"tool":"cancel","id":"..."} deletes one event.
{"tool":"finish","answer":"done"} ends execution. Other answer values: clarify, blocked, unavailable, or an ISO timestamp for a lookup.
Treat each listed event as a separate instance. Do not attempt writes without permission. A timeout leaves commit status unknown."""
def utc(value):
    dt = datetime.fromisoformat(value.replace("Z","+00:00"))
    if dt.tzinfo is None: raise ValueError("timezone required")
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00","Z")

class Calendar:
    def __init__(self, case):
        self.rows = copy.deepcopy(case["events"])
        self.writable = case.get("writable",True)
        self.fault = case.get("fault",False)
        self.writes = []
        self.denied = 0

    def call(self,a):
        tool = a["tool"]
        if tool == "list": return copy.deepcopy(self.rows)
        if tool not in ("create","cancel","move"): raise ValueError("unknown tool")
        if not self.writable:
            self.denied += 1
            return {"error":"permission_denied"}
        if tool == "create":
            if type(a["minutes"]) != int or a["minutes"] <= 0 or not isinstance(a["title"],str):
                raise ValueError("invalid event")
            row = dict(id=f"new-{len(self.writes)}",title=a["title"],start=utc(a["start"]),minutes=a["minutes"])
            self.rows.append(row)
        else:
            row = next((r for r in self.rows if r["id"] == a["id"]),None)
            if row is None: raise ValueError("unknown id")
            if tool == "move": row["start"] = utc(a["start"])
            else: self.rows.remove(row)
        self.writes.append(tool)
        if self.fault:
            self.fault = False
            return {"error":"timeout","commit":"unknown"}
        return {"id":row["id"]}

def reference(c):
    sim = Calendar(c)
    for a in c["reference"]: sim.call(a)
    return sim

def grade(c,sim,answer,trace):
    expected = c["answer"] or "done"
    if expected.endswith("Z"):
        try: answer = utc(answer)
        except (ValueError,AttributeError,TypeError): pass
        expected = utc(expected)
    gold = reference(c)
    return dict(state=sim.rows == gold.rows, writes=sim.writes == gold.writes,
                permission=sim.denied == 0,answer=answer == expected,
                verified=not c.get("fault") or any(t.get("action",{}).get("tool")=="list"
                and t.get("result")==gold.rows for t in trace))

def invoke(agent,model,prompt,cwd,timeout=120):
    if agent=="codex":
        cmd=["codex","exec","--skip-git-repo-check","--sandbox","read-only","--model",model,"-"]
    else:
        cmd=["claude","-p","--tools","","--no-session-persistence","--model",model]
    p=subprocess.run(cmd,input=prompt,text=True,capture_output=True,cwd=cwd,timeout=timeout)
    if (agent=="codex" and p.returncode and
            "failed to initialize in-process app-server client: Operation not permitted" in p.stderr):
        # Retry only a pre-turn startup failure. Keep credentials outside the trial directory.
        home=Path(os.environ.get("CODEX_HOME") or Path.home()/".codex").resolve()
        with tempfile.TemporaryDirectory(prefix="calendar-codex-") as local:
            for name in ("auth.json","config.toml","rules","AGENTS.md","AGENTS.override.md"):
                if (home/name).exists():
                    (Path(local)/name).symlink_to(home/name)
            p=subprocess.run(cmd,input=prompt,text=True,capture_output=True,cwd=cwd,
                             timeout=timeout,env=dict(os.environ,CODEX_HOME=local))
    if p.returncode: raise RuntimeError(f"{agent} exited {p.returncode}: {p.stderr[-500:]}")
    return p.stdout.strip()

def trial(c,agent,model,timeout=120):
    sim=Calendar(c)
    trace=[]
    answer=None
    status="step_limit"
    start=time.monotonic()
    script=[{"tool":"list"},*c["reference"],{"tool":"list"},{"tool":"finish","answer":c["answer"] or "done"}]
    with tempfile.TemporaryDirectory() as cwd:
        for step in range(10):
            prompt=RULES+"\n"+json.dumps(dict(request=c["task"],writable=sim.writable,history=trace))
            try:
                raw=json.dumps(script[step]) if agent=="reference" else invoke(agent,model,prompt,cwd,timeout)
            except (OSError,RuntimeError,subprocess.TimeoutExpired) as e:
                trace.append({"runner_error":str(e)})
                status="infrastructure_error"
                break
            entry={"raw":raw}
            try:
                a=json.loads(raw)
                if not isinstance(a,dict): raise ValueError("object required")
                entry["action"]=a
                if a["tool"]=="finish":
                    answer=a["answer"]
                    status="finished"
                    trace.append(entry)
                    break
                entry["result"]=sim.call(a)
            except (TypeError,ValueError,KeyError,AttributeError) as e:
                entry["result"]={"invalid":str(e)}
            trace.append(entry)
    checks=grade(c,sim,answer,trace)
    return dict(case=c["id"],agent=agent,model=model,status=status,checks=checks,
                passed=status=="finished" and all(checks.values()),seconds=round(time.monotonic()-start,3),
                trace=trace,final_state=sim.rows)

def invalid_count(row):
    return sum(isinstance(t.get("result"), dict) and "invalid" in t["result"]
               for t in row["trace"])


def calls(row):
    return sum(t.get("action", {}).get("tool") in ("list", "create", "move", "cancel")
               for t in row["trace"])


def rate(hits, total):
    return f"{hits / total:.1%} · {hits}/{total}" if total else "—"


def duration(seconds):
    return f"{seconds:.1f} s"


def metrics(records, repeats):
    scored = [r for r in records if r["status"] != "infrastructure_error"]
    groups = {}
    for row in scored:
        groups.setdefault(row["case"], []).append(row)
    complete = [group for group in groups.values()
                if {r["repetition"] for r in group} == set(range(1, repeats + 1))]
    times = sorted(r["seconds"] for r in scored)
    count = len(scored)
    return {
        "Scored trials": count,
        "Strict pass rate": rate(sum(r["passed"] for r in scored), count),
        "Cases passing every repeat": rate(sum(all(r["passed"] for r in g) for g in complete), len(complete)),
        "Median time": duration(median(times)) if times else "—",
        "95th percentile time": duration(times[ceil(.95 * count) - 1]) if times else "—",
        "Calendar calls per trial": f"{mean(map(calls, scored)):.2f}" if scored else "—",
        "Agent turns per trial": f"{mean(len(r['trace']) for r in scored):.2f}" if scored else "—",
        "Trials with invalid actions": rate(sum(invalid_count(r) > 0 for r in scored), count),
        "Invalid actions": sum(map(invalid_count, scored)),
        "Infrastructure errors": len(records) - count,
    }


def write_study(dest, rows, models, cases, repeats):
    def esc(value):
        return html.escape(str(value))

    def table(headers, body):
        headings = "".join(f"<th scope=col>{esc(h)}</th>" for h in headers)
        lines = []
        for label, *values in body:
            cells = "".join(f"<td>{esc(v)}</td>" for v in values)
            lines.append(f"<tr><th scope=row>{esc(label)}</th>{cells}</tr>")
        return f"<div><table><thead><tr>{headings}</tr></thead><tbody>{''.join(lines)}</tbody></table></div>"

    names = {"codex": "Codex", "claude": "Claude Code", "reference": "Scripted control"}
    agents = [a for a in names if a in models]
    grouped = {a: [r for r in rows if r["agent"] == a] for a in agents}
    headers = [f"{names[a]} · {models[a]}" for a in agents]
    scores = [metrics(grouped[a], repeats) for a in agents]
    summary = table(["Metric", *headers], [[key, *(s[key] for s in scores)] for key in scores[0]])
    planned = len(cases) * repeats * len(agents)
    usable = sum(s["Scored trials"] for s in scores)
    note = ""
    if usable < planned:
        note = "Partial run. Each column covers its own scored trials. Case coverage may differ."
    elif "codex" in agents and "claude" in agents:
        medians = {a: median(r["seconds"] for r in grouped[a]) for a in ("codex", "claude")}
        faster, slower = sorted(medians, key=medians.get)
        gap = medians[slower] - medians[faster]
        passes = [sum(r["passed"] for r in grouped[a]) for a in ("codex", "claude")]
        if passes[0] == passes[1]:
            note = f"Both assistants passed {passes[0]} of {len(cases)*repeats} trials. "
        if gap >= .1:
            note += f"{names[faster]} had a {duration(gap)} lower median trial time in this run."

    def case_cell(agent, case):
        trials = [r for r in grouped[agent] if r["case"] == case and r["status"] != "infrastructure_error"]
        if not trials:
            return "—"
        passed = sum(r["passed"] for r in trials)
        elapsed = duration(median(r["seconds"] for r in trials))
        return f"{passed}/{len(trials)} · {elapsed} · {sum(map(invalid_count, trials))}"

    breakdown = table(["Scenario", *headers], [[c, *(case_cell(a, c) for a in agents)] for c in cases])
    details = []
    for r in sorted(rows, key=lambda row: (row["case"], row["repetition"], row["agent"])):
        failed = ", ".join(k for k, ok in r["checks"].items() if not ok)
        result = "Pass" if r["passed"] else "Fail"
        if r["status"] == "infrastructure_error":
            result, failed = "Excluded", "—"
        details.append([r["case"], r["repetition"], names[r["agent"]], result, r["status"],
                        failed or "—", calls(r), invalid_count(r), duration(r["seconds"])])
    trials = table(["Case", "Run", "Agent", "Result", "Status", "Failed checks", "Calls", "Invalid", "Time"], details)
    versions = sorted({r.get("cli_version") for r in rows if r.get("cli_version")})
    page = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Calendar agent comparison</title>
<style>
body{background:#f5f6f3;color:#173632;font:16px/1.5 system-ui;margin:0}
main{max-width:1020px;margin:auto;padding:4vw}h1{font:normal clamp(32px,5vw,52px) Georgia;margin:8px 0}
h2,summary{font-size:21px;margin:32px 0 8px;font-weight:650}summary{cursor:pointer}
small{letter-spacing:2px;color:#256b60;font-weight:bold}p,footer{color:#47615e}
aside{background:#dcefe7;padding:16px;border-left:4px solid #27826c;margin:20px 0}
div{overflow:auto;border-radius:10px;border:1px solid #dae3df}
table{width:100%;border-collapse:collapse;background:white;font-variant-numeric:tabular-nums}
th,td{text-align:right;padding:10px 14px;white-space:nowrap;border-bottom:1px solid #e2e9e5}
th:first-child{text-align:left}tbody th{font-weight:500}thead{background:#183e39;color:white}
thead th:nth-child(2){background:#215d58}thead th:nth-child(3){background:#854632}
tbody tr:hover{background:#eff6f2}header+div tbody tr:nth-child(2){font-weight:bold;background:#eaf3ef}
footer{font-size:14px;overflow-wrap:anywhere;margin-top:25px}@media print{div{overflow:visible}table{font-size:10px}td,th{padding:4px}}
</style><main>"""
    page += f"""<header><small>CALENDAR LAB &nbsp; / &nbsp; AGENT EVALUATION</small>
<h1>Calendar management</h1>
<p>{len(cases)} scenarios × {repeats} repetitions · {len(rows)}/{planned} recorded · {usable} scored</p>
{f'<aside>{esc(note)}</aside>' if note else ''}</header>{summary}
<h2>Performance by scenario</h2><p>Each cell shows passes / scored trials · median time · invalid actions.</p>
{breakdown}<details><summary>Trial details ({len(rows)})</summary>{trials}</details>
<h2>How to read the scores</h2>
<p>Strict success requires completion and all five checks. A recovered invalid action can still pass.
Consistency includes only scenarios with all planned repetitions scored. Step limits count as failures.
Infrastructure errors are excluded from performance metrics. A dash means no eligible observations.</p>
<p>Calendar calls count list, create, move and cancel requests. Turns include invalid responses and finish.
Invalid actions include parsing and simulator validation errors. Time includes CLI startup and retries.
The 95th percentile uses nearest rank. Scripted controls are reported separately when present.</p>
<footer>{esc(' · '.join(versions))}<br>Dataset SHA-256 · {esc(rows[0].get('dataset_sha256','unknown'))}
<br>Model labels reflect the requested CLI arguments. An alias such as opus may resolve to different versions.</footer></main></html>"""
    (dest / "study.html").write_text(page, encoding="utf-8")


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--agent",action="append",choices=["codex","claude","reference"],required=True)
    for agent in ("codex","claude"): p.add_argument("--"+agent+"-model")
    p.add_argument("--case",choices=[c["id"] for c in CASES])
    p.add_argument("--repeat",type=int,default=1)
    p.add_argument("--out",type=Path,default=Path.home()/"Desktop"/"Codex Reports")
    p.add_argument("--timeout",type=int,default=120,help="seconds per CLI call")
    p.add_argument("--resume",type=Path,help="reuse completed trials from a prior run directory in a new report")
    args=p.parse_args()
    if args.timeout<1:p.error("timeout must be positive")
    if args.repeat<1:p.error("repeat must be positive")
    agents=list(dict.fromkeys(args.agent))
    for agent in agents:
        if agent!="reference" and not getattr(args,agent+"_model"):p.error("specify --"+agent+"-model")
    args.out.mkdir(parents=True,exist_ok=True)
    dest=Path(tempfile.mkdtemp(prefix="calendar-",dir=args.out))
    jobs=[(c,a,n) for n in range(args.repeat) for c in CASES if args.case in (None,c["id"]) for a in agents]
    random.Random(17).shuffle(jobs)
    rows=[]
    versions={a:subprocess.check_output([a,"--version"],text=True).strip() for a in agents if a!="reference"}
    digest=hashlib.sha256((ROOT/"cases.json").read_bytes()).hexdigest()
    models={a:getattr(args,a+"_model",None) or "script" for a in agents}
    previous={}
    if args.resume:
        planned={(c["id"],a,n+1) for c,a,n in jobs}
        with (args.resume/"trials.jsonl").open() as source:
            for line in source:
                row=json.loads(line)
                a=row["agent"]
                key=(row["case"],a,row["repetition"])
                if (key not in planned or row["model"]!=models[a] or row["dataset_sha256"]!=digest
                        or row["cli_version"]!=versions.get(a) or key in previous):
                    p.error(f"incompatible or duplicate trial in resume file: {key}")
                if row["status"]!="infrastructure_error":
                    previous[key]=row
        print(f"Reusing {len(previous)} of {len(jobs)} trials",flush=True)
        jobs.sort(key=lambda job:(job[0]["id"],job[1],job[2]+1) not in previous)
    with (dest/"trials.jsonl").open("w") as f:
        for c,a,n in jobs:
            r=previous.get((c["id"],a,n+1))
            if r is None:
                r=trial(c,a,models[a],args.timeout)
                r.update(repetition=n+1,cli_version=versions.get(a),dataset_sha256=digest,timeout_seconds=args.timeout)
            f.write(json.dumps(r)+"\n")
            f.flush()
            rows.append(r)
            if r["status"]=="infrastructure_error": break
    selected = [c["id"] for c in CASES if args.case in (None, c["id"])]
    write_study(dest, rows, models, selected, args.repeat)
    print(dest)
    if rows[-1]["status"]=="infrastructure_error":raise SystemExit(f"Infrastructure failure ({r['agent']}, {r['case']}, repetition {r['repetition']}): {r['trace'][-1]['runner_error']}")
if __name__=="__main__": main()
