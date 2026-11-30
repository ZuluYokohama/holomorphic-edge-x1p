"""Caller-timed comparisons of verified historical FCC channel repairs."""
import argparse
import gzip
import io
import tarfile
import hashlib
import importlib
from importlib.metadata import version
import json
import math
import multiprocessing as mp
import os
from pathlib import Path
import platform
import random
import re
import time
import traceback

from experiments.frequency_repack import benchmark
from experiments.frequency_repack.sources import FILES


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ARMS = ("repair", "greedy", "cp_sat", "sat_pb")
PROTOCOL = HERE / "protocol.json"

HISTORICAL = "experiments.frequency_repack_historical.benchmark"
DEFAULT_CANDIDATE = "experiments.frequency_search.repair"


def configuration(path):
    if path.parent == Path("."):
        path = HERE / path
    path = path.resolve()
    supported = {
        PROTOCOL: (benchmark.__name__, DEFAULT_CANDIDATE),
        HERE / "protocol-historical-v1.json": (HISTORICAL, "experiments.frequency_search.propagation"),
    }
    if path not in supported:
        raise ValueError(f"Unknown study protocol: {path}")
    protocol = json.loads(path.read_bytes())
    names = (protocol.get("workload_module", benchmark.__name__), protocol.get("candidate_module", DEFAULT_CANDIDATE))
    if names != supported[path] or protocol["controls"] != list(ARMS[1:]) or protocol["candidate"] != ARMS[0]:
        raise ValueError("Changed workload, candidate or controls")
    return path, protocol, importlib.import_module(names[0]), names[1]


def digest(value):
    return hashlib.sha256(value).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def verify_plan(case, oracle, plan, workload=benchmark):
    normalized = workload.check(case, plan)
    exact = oracle.verify(plan)
    if normalized != exact:
        raise ValueError("Source-level and normalized costs disagree")
    return exact


class Found(Exception):
    pass


def worker(name, candidate_module, pipe):
    try:
        if name == "repair":
            method = importlib.import_module(candidate_module).solve
        else:
            module = importlib.import_module("experiments.frequency_repack.controls")
            module.preload(name)
            method = getattr(module, name)
        pipe.send_bytes(canonical({"kind": "ready"}))
    except Exception:
        pipe.send_bytes(canonical({"kind": "startup_error", "trace": traceback.format_exc()}))
        return
    while True:
        try:
            packet = pipe.recv_bytes()
        except EOFError:
            return
        request = json.loads(packet)
        if request is None:
            return
        def publish(plan):
            pipe.send_bytes(canonical({"kind": "candidate", "plan": plan}))
            # The study measures the first qualifying proposal. An invalid
            # proposal is a failure and is independently retained by the caller.
            raise Found()
        try:
            status = method(request["case"], request["deadline_ns"], publish) or "UNKNOWN"
        except Found:
            status = "PROPOSED"
        except Exception:
            status = "ERROR"
            pipe.send_bytes(canonical({"kind": "error", "trace": traceback.format_exc()}))
        pipe.send_bytes(canonical({"kind": "done", "status": status}))


class Service:
    def __init__(self, name, workload, candidate_module):
        self.name = name
        self.workload = workload
        self.candidate_module = candidate_module
        self.pipe = None
        self.process = None
        self.startup_ns = self.start()

    def start(self):
        started = time.monotonic_ns()
        caller, child = mp.get_context("spawn").Pipe()
        self.process = mp.get_context("spawn").Process(target=worker, args=(self.name, self.candidate_module, child))
        self.process.start()
        child.close()
        self.pipe = caller
        if not caller.poll(30):
            self.close()
            raise RuntimeError(f"{self.name} startup timed out")
        message = json.loads(caller.recv_bytes())
        if message != {"kind": "ready"}:
            self.close()
            raise RuntimeError(f"{self.name} failed to load: {message}")
        return time.monotonic_ns() - started

    def close(self):
        if self.process is not None:
            if self.process.is_alive():
                self.process.terminate()
            self.process.join(1)
            if self.process.is_alive():
                self.process.kill()
                self.process.join(1)
        if self.pipe is not None:
            self.pipe.close()

    def trial(self, case, oracle, budget_ns, began):
        deadline = began + budget_ns
        record = {"case_id": case["id"], "arm": self.name, "budget_ns": budget_ns,
                  "plan": None, "retunes": None, "verified_ns": None,
                  "invalid": None, "error": None, "service_status": "INTERRUPTED", "done_before_deadline": False}
        done = False
        try:
            payload = self.workload.solver_input(case)
            if self.workload.__name__ == HISTORICAL and payload["stations"] != list(range(len(case["stations"]))):
                raise ValueError("Historical worker payload contains public facility IDs")
            encoded = canonical(payload)
            self.pipe.send_bytes(b'{"case":' + encoded + b',"deadline_ns":' + str(deadline).encode() + b'}')
            record["payload_sha256"] = digest(encoded)
            record["request_sent_ns"] = time.monotonic_ns() - began
            while time.monotonic_ns() < deadline:
                remaining = max(0, deadline - time.monotonic_ns()) / 1e9
                if not self.pipe.poll(remaining):
                    break
                message = json.loads(self.pipe.recv_bytes())
                if message["kind"] == "done":
                    done = True
                    record["service_status"] = message["status"]
                    record["done_before_deadline"] = time.monotonic_ns() <= deadline
                    break
                if message["kind"] == "error":
                    record["error"] = message["trace"]
                    continue
                if message["kind"] != "candidate":
                    raise ValueError("Unexpected worker message")
                proposed = message["plan"]
                try:
                    exact_cost = verify_plan(case, oracle, proposed, self.workload)
                except (ValueError, TypeError, IndexError) as exc:
                    record["invalid"] = {"plan": proposed, "reason": str(exc)}
                    continue
                verified = time.monotonic_ns() - began
                if verified <= budget_ns:
                    record.update(plan=proposed, retunes=exact_cost, verified_ns=verified)
                    break
        except (EOFError, BrokenPipeError, OSError) as exc:
            record["error"] = str(exc)
        return record, done

    def rearm(self, record, done):
        # The benchmark caller already has the decision. Reap/reset between requests.
        cleanup = time.monotonic_ns()
        if not done and self.pipe.poll(0.05):
            try:
                message = json.loads(self.pipe.recv_bytes())
                done = message["kind"] == "done"
                if done:
                    record["service_status"] = message["status"]
            except EOFError:
                done = False
        if not done:
            self.close()
            self.start()
        return not done, time.monotonic_ns() - cleanup


def sources(path=PROTOCOL, workload=benchmark, candidate_module=DEFAULT_CANDIDATE):
    repack = ROOT / "experiments/frequency_repack"
    files = [HERE / "study.py", path, ROOT / (candidate_module.replace(".", "/") + ".py"),
             *(repack / n for n in ("__init__.py", "sources.py", "benchmark.py", "controls.py", "protocol.json", "requirements.lock"))]
    if workload.__name__ == HISTORICAL:
        directory = Path(workload.__file__).parent
        files.extend(directory / n for n in ("__init__.py", "sources.py", "benchmark.py", "protocol.json", "census.json"))
    return {str(p.relative_to(ROOT)): digest(p.read_bytes()) for p in sorted(files)}


def source_archive(path, identities):
    # Build the snapshot from the measured bytes with reproducible tar/gzip metadata.
    with path.open("xb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w|", format=tarfile.USTAR_FORMAT) as tar:
            for name, expected in sorted(identities.items()):
                content = (ROOT / name).read_bytes()
                if digest(content) != expected:
                    raise ValueError("Source changed while archiving")
                entry = tarfile.TarInfo(name)
                entry.size, entry.mode = len(content), 0o644
                tar.addfile(entry, io.BytesIO(content))


def verify_archive(path, identities):
    with tarfile.open(path, "r:gz") as tar:
        if tar.getnames() != sorted(identities):
            raise ValueError("Archived source inventory differs")
        for member in tar:
            if not member.isfile() or digest(tar.extractfile(member).read()) != identities[member.name]:
                raise ValueError("Archived source bytes differ")


def dependencies():
    pins = {}
    lock = ROOT / "experiments/frequency_repack/requirements.lock"
    for line in lock.read_text().splitlines():
        content = line.partition("#")[0].strip()
        if not content:
            continue
        requirement, *options = content.split()
        package, expected = requirement.split("==")
        if not options or not all(re.fullmatch(r"--hash=sha256:[0-9a-f]{64}", option) for option in options):
            raise ValueError(f"Missing wheel hash for {package}")
        if version(package) != expected:
            raise ValueError(f"Runtime differs from dependency pin for {package}")
        pins[package] = expected
    return pins


def data_pins(workload=benchmark):
    pins = {filename: expected for filename, (_, expected) in FILES.items()}
    if workload.__name__ == HISTORICAL:
        pins.update(workload.FILES)
    return pins


def timely(row):
    return row["plan"] is not None and row["returned_ns"] <= row["budget_ns"]



def schedule(cases, seed, reverse):
    order = list(range(len(cases)))
    random.Random(seed).shuffle(order)
    result = []
    for index, position in enumerate(order):
        arms = ARMS[index % len(ARMS):] + ARMS[:index % len(ARMS)]
        if reverse:
            arms = arms[::-1]
        result.extend((position, arm) for arm in arms)
    return result


def summary(rows, certified_positive=False):
    result = {}
    for name in ARMS:
        arm = [r for r in rows if r["arm"] == name]
        positive = [r for r in arm if not r["case_id"].endswith("-e3")]
        durations = sorted(r["returned_ns"] if timely(r) else r["budget_ns"] for r in positive)
        result[name] = {
            "requests": len(positive),
            "timely_verified": sum(map(timely, positive)),
            "p95_ns": durations[math.ceil(0.95 * len(durations)) - 1],
            "invalid_results": sum(r["invalid"] is not None for r in arm),
            "false_infeasibility_reports": sum(r.get("service_status") == "INFEASIBLE" for r in positive)
                                         if certified_positive else None,
            "worker_errors": sum(r["error"] is not None for r in arm),
            "negative_controls": len(arm) - len(positive),
            "negative_control_false_positives": sum(
                r["plan"] is not None or r["invalid"] is not None for r in arm if r["case_id"].endswith("-e3")),
            "coverage_by_scenario": {f"e{i}": sum(timely(r) for r in arm if r["case_id"].endswith(f"-e{i}"))
                                     for i in range(4)},
        }
    base_p95 = min(result[n]["p95_ns"] for n in ARMS if n != "repair")
    fastest = [n for n in ARMS if n != "repair" and result[n]["p95_ns"] == base_p95]
    candidate = {r["case_id"]: r for r in rows if r["arm"] == "repair"}
    coverage = quality = True
    for row in rows:
        if row["arm"] == "repair" or not timely(row):
            continue
        other = candidate[row["case_id"]]
        coverage &= timely(other)
        if row["arm"] in fastest and timely(other):
            quality &= other["retunes"] <= row["retunes"]
    clean = all(not (result[n]["invalid_results"] or result[n]["worker_errors"] or result[n]["false_infeasibility_reports"] or
                     result[n]["negative_control_false_positives"]) for n in ARMS)
    controls_validated = all(result[n]["timely_verified"] > 0 for n in ARMS if n != "repair")
    result["candidate_meets_run_gate"] = bool(
        4 * result["repair"]["p95_ns"] <= 3 * base_p95 and result["repair"]["p95_ns"] < base_p95
        and coverage and quality and clean and controls_validated)
    result["fastest_controls"] = fastest
    result["candidate_preserves_coverage"] = coverage
    result["candidate_preserves_cost"] = quality
    return result


def run(split, out, cache, protocol_path=PROTOCOL):
    if out.exists():
        raise ValueError("Use a new run directory")
    path, protocol, workload, candidate_module = configuration(protocol_path)
    origin = sources(path, workload, candidate_module)
    cases = workload.build_cases(cache, split)
    catalog = [case for case, _ in cases]
    out.mkdir(parents=True)
    source_archive(out / "sources.tar.gz", origin)
    setup = {"protocol_path": str(path.relative_to(ROOT)), "sources": origin, "protocol": protocol, "split": split, "cases": catalog,
             "data_pins": data_pins(workload), "dependencies": dependencies(),
             "host": {"platform": platform.platform(), "python": platform.python_version(),
                      "affinity": sorted(os.sched_getaffinity(0)),
                      "cpu": next((x.split(":", 1)[1].strip() for x in Path("/proc/cpuinfo").read_text().splitlines()
                                   if x.startswith("model name")), platform.machine())},
             "schedules": [schedule(cases, s, i == 1) for i, s in enumerate(protocol["seeds"])]}
    setup["setup_sha256"] = digest(canonical(setup))
    (out / "setup.json").write_bytes(canonical(setup))
    run_gates = []
    for index, tasks in enumerate(setup["schedules"]):
        services = {}
        try:
            for name in ARMS:
                services[name] = Service(name, workload, candidate_module)
            rows = []
            for position, name in tasks:
                case, oracle = cases[position]
                began = time.monotonic_ns()
                row, done = services[name].trial(case, oracle, protocol["deadline_ms"] * 1_000_000, began)
                row["returned_ns"] = time.monotonic_ns() - began
                row["worker_restarted"], row["cleanup_ns"] = services[name].rearm(row, done)
                rows.append(row)
                if len(rows) % 16 == 0:
                    print(f"run {index + 1}: {len(rows)}/{len(tasks)} caller requests", flush=True)
            result = {"rows": rows, "summary": summary(rows, workload.__name__ == HISTORICAL),
                      "startup_ns": {n: v.startup_ns for n, v in services.items()}}
            run_gates.append(result["summary"]["candidate_meets_run_gate"])
            (out / f"run-{index + 1}.json").write_bytes(canonical(result))
        finally:
            for service in services.values():
                service.close()
    if sources(path, workload, candidate_module) != origin:
        raise ValueError("Measured sources changed during study")
    (out / "verdict.json").write_bytes(canonical(verdict(split, run_gates)))
    manifest = {p.name: digest(p.read_bytes()) for p in sorted(out.iterdir())}
    (out / "manifest.json").write_bytes(canonical(manifest))
    (out / "manifest.sha256").write_text(digest(canonical(manifest)) + "\n")
    replay(out, cache)


def verdict(split, gates):
    reproduced = len(gates) == 2 and all(gates)
    return {"split": split, "run_gates": gates, "gate_reproduced": reproduced,
            "qualified_on_confirmation": split == "confirmation" and reproduced}


def replay(out, cache, expected_digest=None):
    manifest = json.loads((out / "manifest.json").read_bytes())
    actual_digest = digest((out / "manifest.json").read_bytes())
    if actual_digest != (out / "manifest.sha256").read_text().strip() or (
            expected_digest is not None and actual_digest != expected_digest):
        raise ValueError("Manifest differs from saved digest")
    inventory = {"setup.json", "run-1.json", "run-2.json", "verdict.json", "sources.tar.gz"}
    if set(manifest) != inventory or {p.name for p in out.iterdir()} != inventory | {"manifest.json", "manifest.sha256"}:
        raise ValueError("Unexpected run-file inventory")
    for name, expected in manifest.items():
        if digest((out / name).read_bytes()) != expected:
            raise ValueError("Changed artifact " + name)
    setup = json.loads((out / "setup.json").read_bytes())
    pinned = setup.pop("setup_sha256")
    path, current, workload, candidate_module = configuration(ROOT / setup["protocol_path"])
    if digest(canonical(setup)) != pinned or setup["sources"] != sources(path, workload, candidate_module):
        raise ValueError("Changed frozen setup or source")
    verify_archive(out / "sources.tar.gz", setup["sources"])
    if setup["protocol"] != current or setup["data_pins"] != data_pins(workload):
        raise ValueError("Protocol or data identity mismatch")
    cases = workload.build_cases(cache, setup["split"])
    if [case for case, _ in cases] != setup["cases"]:
        raise ValueError("Changed case transformation")
    expected_orders = [schedule(cases, seed, i == 1) for i, seed in enumerate(current["seeds"])]
    if canonical(setup["schedules"]) != canonical(expected_orders):
        raise ValueError("Recorded schedule differs from frozen protocol")
    gates = []
    for i, tasks in enumerate(setup["schedules"]):
        data = json.loads((out / f"run-{i + 1}.json").read_bytes())
        for row, (position, name) in zip(data["rows"], tasks, strict=True):
            case, oracle = cases[position]
            if (row["case_id"], row["arm"]) != (case["id"], name):
                raise ValueError("Trial schedule mismatch")
            if not row["error"] and row.get("payload_sha256") != digest(canonical(workload.solver_input(case))):
                raise ValueError("Caller transmitted a different solver payload")
            if row["budget_ns"] != current["deadline_ms"] * 1_000_000 or row["returned_ns"] < 0 or row["cleanup_ns"] < 0:
                raise ValueError("Inconsistent trial budget or clock")
            sent = row.get("request_sent_ns")
            if sent is None and not row["error"] or sent is not None and not (0 <= sent <= row["returned_ns"]):
                raise ValueError("Inconsistent request delivery time")
            if row["plan"] is None and (row["verified_ns"] is not None or row["retunes"] is not None):
                raise ValueError("Missing witness for recorded cost or time")
            if row["invalid"] is not None:
                try:
                    verify_plan(case, oracle, row["invalid"]["plan"], workload)
                except (ValueError, TypeError, IndexError):
                    pass
                else:
                    raise ValueError("A purportedly invalid proposal passed verification")
            if row["plan"] is not None:
                cost = verify_plan(case, oracle, row["plan"], workload)
                if row["retunes"] != cost:
                    raise ValueError("Recorded retunes mismatch")
                if sent is None or not sent <= row["verified_ns"] <= min(row["returned_ns"], row["budget_ns"]):
                    raise ValueError("Inconsistent recorded verification time")
        if summary(data["rows"], workload.__name__ == HISTORICAL) != data["summary"]:
            raise ValueError("Changed summary")
        gates.append(data["summary"]["candidate_meets_run_gate"])
        print(json.dumps({"run": i + 1, "summary": data["summary"]}, sort_keys=True))
    if json.loads((out / "verdict.json").read_bytes()) != verdict(setup["split"], gates):
        raise ValueError("Cross-run verdict mismatch")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "replay"))
    parser.add_argument("--split", choices=("development", "confirmation"), default="development")
    parser.add_argument("--protocol", type=Path, help="Study protocol for a new run; replay reads the recorded selection")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cache", type=Path, default=benchmark.DEFAULT_CACHE)
    parser.add_argument("--expected-sha256", help="Independent manifest hash for replay")
    args = parser.parse_args()
    if args.action == "run":
        run(args.split, args.out, args.cache, args.protocol or PROTOCOL)
    else:
        if args.protocol is not None:
            parser.error("Replay uses the protocol pinned in setup.json")
        replay(args.out, args.cache, args.expected_sha256)


if __name__ == "__main__":
    main()
