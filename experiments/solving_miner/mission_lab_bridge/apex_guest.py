"""Unprivileged offline-guest launcher. Requires a separately provisioned image."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess


def command(image, socket):
    image=Path(image).resolve()
    if not image.is_file():raise ValueError('guest image is unavailable')
    if not shutil.which('qemu-system-x86_64'):raise RuntimeError('QEMU is not installed; no automatic host installation')
    return ['systemd-run','--user','--scope','--unit=hx1p-apex-guest',
            '-p','MemoryHigh=6.5G','-p','MemoryMax=7G','-p','KillMode=control-group',
            'qemu-system-x86_64','-enable-kvm','-cpu','host','-smp','4','-m','6144','-nic','none',
            '-display','none','-monitor','none','-snapshot','-drive',f'file={image},format=qcow2,if=virtio',
            '-device','virtio-serial-pci','-chardev',f'socket,id=control,path={socket},server=on,wait=off',
            '-device','virtserialport,chardev=control,name=hx1p.control']


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('image');p.add_argument('--socket',required=True);p.add_argument('--launch',action='store_true')
    a=p.parse_args();cmd=command(a.image,a.socket)
    if a.launch:subprocess.run(cmd,check=True)
    else:print(json.dumps(cmd))
