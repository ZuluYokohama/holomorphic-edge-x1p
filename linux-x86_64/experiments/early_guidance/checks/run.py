"""Build focused native controls against the two solver objects and run in isolation."""
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent.parent
ROOT = HERE.parents[1]


def main():
    with tempfile.TemporaryDirectory(prefix="early-guidance-checks-") as tmp:
        binary = Path(tmp) / "controls"
        subprocess.run([
            "gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-ffp-contract=off",
            "-I.", "-I../boundary_map", "-I../../include", "-I../../.deps/ubuntu/usr/include",
            "checks/controls.c", "build/solver.o", "build/startup.o",
            "../boundary_map/build/map.o", str(ROOT/"build/hx1p_oryon_cdcl_wmaxsat.o"),
            str(ROOT/"build/hx1p_types.o"), str(ROOT/"build/hx1p_wcnf.o"),
            str(ROOT/"build/hx1p_opencl.o"), "-l:libOpenCL.so.1", "-lm", "-o", binary,
        ], cwd=HERE, check=True)
        subprocess.run([binary], cwd=tmp, check=True, timeout=30)


if __name__ == "__main__":
    main()
