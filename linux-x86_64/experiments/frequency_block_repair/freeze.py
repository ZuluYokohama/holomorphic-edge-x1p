"""Create a deterministic source-only archive for the six-case diagnostic."""
from hashlib import sha256
import gzip
import io
from pathlib import Path
import tarfile
import sys

ROOT=Path(__file__).resolve().parents[2]
FILES={
    "frequency_block_repair": ("__init__.py","engine.py","solver.c","test_engine.py","test_joint.c","development_probe.py","freeze.py","protocol.json"),
    "frequency_repair": ("__init__.py","solver.c","engine.py","test_engine.py"),
    "frequency_native": ("__init__.py","engine.py"),
    "frequency_shift": ("__init__.py","engine.py","solver.c"),
    "frequency_cost259": ("__init__.py","benchmark.py","sources.py","weighted.py","sources.json","weighted-census.json"),
    "frequency_weighted_study": ("runs/siemens-development-v1/run-1.json",),
    "frequency_repair_study": ("runs/independent-confirmation-v1/run-1.json",)
}

def freeze(path):
    members=sorted("experiments/"+group+"/"+name for group,files in FILES.items() for name in files)
    with path.open("xb") as target, gzip.GzipFile(fileobj=target,mode="wb",filename="",mtime=0) as gz, tarfile.open(fileobj=gz,mode="w|") as archive:
        for name in members:
            data=(ROOT/name).read_bytes()
            info=tarfile.TarInfo(name)
            info.size=len(data)
            info.mode=0o644
            archive.addfile(info,io.BytesIO(data))
    print(sha256(path.read_bytes()).hexdigest(),len(members),"members")

if __name__=="__main__":
    freeze(Path(sys.argv[1]))
