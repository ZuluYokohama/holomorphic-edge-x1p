#!/bin/bash
# Gate 5a WSL job: run one baseline on one instance for 60 s wall (SIGTERM, 5 s grace to print, then SIGKILL).
s=$1; inst=$HOME/hx5/inst/$2; out=$3; w=$HOME/hx5/g5a/$4; rm -rf "$w"; mkdir -p "$w"; cd "$w"
case $s in
  spb)   cmd=("$HOME/hx5/build/bin/NuWLS-c_static" "$inst");;
  nuwls) cmd=("$HOME/hx5/build/bin/NuWLS-c-IBR_static" "$inst");;
  ttg)   cmd=("$HOME/hx5/build/ttg/tt-open-wbo-inc-Glucose4_1_static" "$inst");;
  eval)  cmd=("$HOME/hx5/build/EvalMaxSAT/b/EvalMaxSAT_bin" --noSaveCores --noSimplify "$inst");;
  rc2)   cmd=("$HOME/hx5/venv/bin/python" -I /mnt/c/Users/Deving-1/hx5/tools/rc2run.py "$inst");;
  *) echo "unknown solver $s" >&2; exit 2;;
esac
/usr/bin/time -f "%M %e" -o time.txt timeout -s TERM -k 5 ${5:-60} "${cmd[@]}" > stdout.txt 2> stderr.txt
echo $? > rc.txt
grep -a '^o ' stdout.txt | tail -1 > final.txt; grep -a '^v ' stdout.txt | tail -1 >> final.txt
cp time.txt rc.txt final.txt "$out"/; tail -c 4000 stderr.txt > "$out/stderr_tail.txt"; grep -a -v '^v ' stdout.txt | tail -c 20000 > "$out/stdout_no_v.txt"
