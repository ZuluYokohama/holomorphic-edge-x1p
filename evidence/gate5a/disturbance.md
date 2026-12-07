# Gate 5a disturbance log

2026-11-29, during the running benchmark: the r2 source was compiled at the user's request.
Both builds ran at Idle priority, pinned to core 7 (affinity 0x80) of 8.

| Window (local, -06:00) | Work | results.jsonl count at start → end |
| --- | --- | --- |
| 16:34:43 – 16:34:44 | aborted attempts (wrong Python; no compilation) | 89 → 89 |
| 16:34:53 – 16:35:17 | gate0 (+gate1) build, Gate 3 build, Gate 3 adreno build | 90 → 90 |
| 16:35:41 – 16:36:04 | full rebuild after the C4127 fix | 90 → 91 |

Jobs that overlapped a compilation window (1-based row numbers in results.jsonl):
- row 91: `highs` on `drmx-cryptogen_wt-threshold128_0` (running during both windows)
- row 92: the next job in rotation on the same instance (`eval`), which started during or just after the second window

Both are single-threaded baselines. Compilation used one core at Idle priority, so the main effect is on the
energy reading (the SYS rail counts the whole package), not on solver CPU time. When scoring, report these two rows'
energy figures with this flag. A rerun of exactly these two jobs on an idle machine is the remedy if the flag matters.

## Self-tests (same rules: Idle priority, core 7)

| Window | Work | results.jsonl count |
| --- | --- | --- |
| 16:41:52 – 16:41:53 | `hx1p_cpu_selftest.exe` (r2), about 1 s | 96 → 96 |
| about 16:42, 0.2 s | `hhx_wcnf_verify.exe --selftest-gate0` | 96 |

Overlapped job: row 97 (in progress at the time). At about 1 s of one idle core it is below the energy meter's
resolution over a 60 s job; it is listed only for completeness.

## Strengthened self-test (Idle priority, core 7)

| Window | Work | results.jsonl count |
| --- | --- | --- |
| 16:48:01 – 16:48:50 | Gate 0 rebuild + self-test with heavy tier (failed its restart bar) | 102 → 103 |
| 16:49:03 – 16:49:14 | Gate 0 rebuild + self-test (passed) | 103 → 103 |

Overlapped jobs: rows 103 and 104. One idle core for up to 49 s, so flag these two rows' energy readings with rows 91–92.

## WSL failure: baseline rows on instances 21-32 are invalid

Gate 5a finished all 256 jobs (exit 0), but WSL failed partway through:
- rows 1-145: WSL baselines normal (about 60-65 s, exit 0).
- row 146 on (instance 21, preference_planning): wsl.exe starts returning exit 4294967295, then from row 152
  nearly every WSL job runs to the runner's outer 180 s kill with no output ("outer_timeout", no witness).
- After the run, `wsl.exe -d Ubuntu -- echo ok` and `wsl --list --running` both hang; the VM (vmmemWSL) holds 3.6 GB.

Affected: spb, nuwls, ttg, eval, rc2 on instances 21-32 (60 rows). Native solvers (hxA, hxC, highs) are unaffected.
The scores in g5a/score therefore understate all five WSL baselines and must not be published.
Remedy: restart WSL, then rerun those 60 rows on a quiet machine (move them out of results.jsonl first;
the runner resumes and fills them). The order among WSL solvers within an instance follows the same rotation rule.
