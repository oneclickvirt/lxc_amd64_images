"""Run pre-cgroup-v2 systemd templates on a disposable container host."""
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time

# No version wildcard. New builds and repairs must pass natively.
ARCHIVES = frozenset({
    'centos_7_7_x86_64_cloud.tar.xz',
    'centos_7_7_x86_64_default.tar.xz',
})
BASE = ('https://cloud-images.ubuntu.com/releases/24.04/release-20261213/'
        'ubuntu-24.04-server-cloudimg-{arch}.img')
SHA256 = {
    'amd64': 'ce8aacfc51dca2628edf87901336f21d0443bb9961d8523e727f33d76c2c77e2',
    'arm64': 'ea34206e23c020547e9545654f3ac9369bfd6e02b5d29e0686b143a14cbe73a7',
}
SCRIPTS = Path(__file__).resolve().parent
GUEST_SETUP = """set -eu
test -d /sys/fs/cgroup/systemd
test ! -f /sys/fs/cgroup/cgroup.controllers
export DEBIAN_FRONTEND=noninteractive
apt-get -o Acquire::Retries=3 -o APT::Update::Error-Mode=any update -qq
apt-get -o Acquire::Retries=3 install -y --no-install-recommends incus dnsmasq-base squashfs-tools xz-utils
incus admin waitready --timeout=120
incus admin init --preseed <<'CONFIG'
config: {}
networks:
- name: imagebr0
  type: bridge
  config:
    ipv4.address: 10.63.70.1/24
    ipv4.nat: "true"
    ipv6.address: none
storage_pools:
- name: default
  driver: dir
profiles:
- name: default
  devices:
    root: {type: disk, path: /, pool: default}
    eth0: {type: nic, network: imagebr0, name: eth0}
CONFIG
mkdir -p /opt/test
"""


def needs_legacy_host(name):
    return (os.environ.get('GITHUB_REPOSITORY') == 'oneclickvirt/lxc_amd64_images' and
            name in ARCHIVES and Path('/sys/fs/cgroup/cgroup.controllers').exists())


def validate(path):
    if os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted' or not needs_legacy_host(path.name):
        raise RuntimeError('an allowlisted archive and disposable GitHub-hosted runner are required')
    from hosted_image_test import firmware, isolated_environment, kvm_available, qemu_cpu_model, qemu_entropy_devices
    arch = 'arm64' if '_arm64_' in path.name else 'amd64'
    if os.uname().machine != {'arm64': 'aarch64', 'amd64': 'x86_64'}[arch]:
        raise RuntimeError('wrong runner architecture for legacy container')
    console = 'ttyAMA0' if arch == 'arm64' else 'ttyS0'
    env = isolated_environment()
    with tempfile.TemporaryDirectory(prefix='legacy-host-', dir=os.environ.get('RUNNER_TEMP')) as tmp:
        folder = Path(tmp)

        def run(*args, timeout=120, **kwargs):
            return subprocess.run(args, cwd=folder, env=env, timeout=timeout, check=True, **kwargs)

        print('Compatibility test only: cgroup v1 inside disposable Ubuntu 24.04 VM', flush=True)
        run('curl', '-fsSL', '--proto', '=https', '--retry', '3', '--max-time', '600',
            '-o', 'base.img', BASE.format(arch=arch), timeout=900)
        run('sha256sum', '-c', '-', input=(SHA256[arch] + '  base.img\n').encode())
        run('qemu-img', 'create', '-f', 'qcow2', '-F', 'qcow2', '-b', 'base.img', 'disk.qcow2', '16G')
        for key in ('client', 'host'):
            run('ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', key)
        cloud = {
            'users': [{'name': 'ubuntu', 'sudo': 'ALL=(ALL) NOPASSWD:ALL', 'shell': '/bin/bash',
                       'ssh_authorized_keys': [(folder/'client.pub').read_text().strip()]}],
            'ssh_pwauth': False,
            'ssh_keys': {'ed25519_private': (folder/'host').read_text(),
                         'ed25519_public': (folder/'host.pub').read_text().strip()},
            'write_files': [{'path': '/etc/default/grub.d/99-legacy.cfg', 'content':
                             f'GRUB_CMDLINE_LINUX_DEFAULT="console={console} systemd.unified_cgroup_hierarchy=0 '
                             'systemd.legacy_systemd_cgroup_controller=1"\n'}],
            'runcmd': ['update-grub && reboot'],
        }
        (folder/'user-data').write_text('#cloud-config\n' + json.dumps(cloud))
        run('cloud-localds', 'seed.img', 'user-data')
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            port = listener.getsockname()[1]
        (folder/'known_hosts').write_text(f'[127.0.0.1]:{port} ' + (folder/'host.pub').read_text())
        ssh = ['ssh', '-F', '/dev/null', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
               '-o', 'StrictHostKeyChecking=yes', '-o', 'IdentitiesOnly=yes',
               '-o', 'UserKnownHostsFile='+str(folder/'known_hosts'),
               '-p', str(port), '-i', 'client', 'ubuntu@127.0.0.1']
        kvm = kvm_available()
        cmd = ['qemu-system-aarch64' if arch == 'arm64' else 'qemu-system-x86_64',
               '-machine', 'virt' if arch == 'arm64' else 'q35', '-accel', 'kvm' if kvm else 'tcg,thread=multi',
               '-cpu', qemu_cpu_model(arch, kvm), '-m', '4096', '-smp', '2', '-display', 'none',
               '-serial', 'file:serial.log', '-monitor', 'none', '-netdev',
               f'user,id=n1,hostfwd=tcp:127.0.0.1:{port}-:22', '-device', 'virtio-net-pci,netdev=n1',
               '-drive', 'file=disk.qcow2,if=virtio,format=qcow2',
               '-drive', 'file=seed.img,if=virtio,format=raw,readonly=on']
        cmd += qemu_entropy_devices()
        if arch == 'arm64':
            cmd += firmware(arch, folder)
        process = subprocess.Popen(cmd, cwd=folder, env=env)
        try:
            deadline = time.monotonic() + (1100 if kvm else 1800)
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError('compatibility host exited during startup')
                try:
                    run(*ssh, 'test -d /sys/fs/cgroup/systemd && ! test -f /sys/fs/cgroup/cgroup.controllers',
                        stderr=subprocess.DEVNULL, timeout=25)
                    break
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                    time.sleep(5)
            else:
                raise TimeoutError('compatibility host did not reach cgroup v1')
            run(*ssh, 'sudo bash -se', input=GUEST_SETUP.encode(), timeout=1500)
            # Send only the verified archive and the same native validation code.
            # Never mount the checkout or transfer runner credentials.
            with (folder/'tests.tar').open('w+b') as bundle:
                run('tar', '-cf', '-', '-C', str(SCRIPTS), 'hosted_image_test.py',
                    '-C', str(path.resolve().parent), path.name, stdout=bundle)
                bundle.seek(0)
                run(*ssh, 'sudo tar -C /opt/test -xf -', stdin=bundle, timeout=600)
            run(*ssh, 'cd /opt/test && sudo env GITHUB_REPOSITORY=oneclickvirt/lxc_amd64_images '
                'python3 -u - ' + path.name, input=b"""import sys, tempfile
from pathlib import Path
from hosted_image_test import native_test, unpack
with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    metadata, rootfs = unpack(Path(sys.argv[1]).resolve(), folder, 'incus')
    native_test(folder, metadata, rootfs)
""", timeout=1200)
            note = path.name + ' passed boot, network, SSH listener and restart only with cgroup v1.'
            print('::warning::' + note)
            if os.environ.get('GITHUB_STEP_SUMMARY'):
                with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as report:
                    print(note, file=report)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)
