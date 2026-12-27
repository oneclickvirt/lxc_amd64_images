"""Restore the missing SSH package in retained Leap containers, before first boot."""
from pathlib import Path
import re
import subprocess
import tempfile


LEAP = re.compile(r'opensuse_(15\.[456])_\1_(?:x86_64|amd64|arm64|aarch64)_default\.(?:tar\.xz|zip)')


def install_ssh(root, filename):
    match = LEAP.fullmatch(filename)
    if not match:
        return
    version = match.group(1)
    release = root / 'usr/lib/os-release'
    if not release.resolve().is_relative_to(root.resolve()) or not release.is_file():
        raise ValueError('Missing in-image openSUSE release identity')
    identity = {k: v.strip('"') for k, _, v in (line.partition('=') for line in release.read_text().splitlines())}
    if identity.get('ID') != 'opensuse-leap' or identity.get('VERSION_ID') != version:
        raise ValueError('Leap release identity does not match the selected image')

    # Never start the guest to install packages. Only the disposable rootfs is
    # writable. The resolver, repository config, logs and cache are ephemeral.
    with tempfile.TemporaryDirectory(prefix='leap-repo-') as repos:
        (Path(repos) / 'oss.repo').write_text(f"""[oss]
name=Leap OSS
baseurl=https://download.opensuse.org/distribution/leap/{version}/repo/oss/
enabled=1
autorefresh=0
gpgcheck=1
repo_gpgcheck=1
pkg_gpgcheck=1
""")
        command = ['bwrap', '--unshare-pid', '--unshare-ipc', '--unshare-uts', '--unshare-cgroup',
                   '--die-with-parent', '--new-session', '--clearenv', '--setenv', 'LANG', 'C',
                   '--setenv', 'PATH', '/usr/sbin:/usr/bin:/sbin:/bin', '--setenv', 'HOME', '/root',
                   '--bind', str(root.resolve()), '/', '--tmpfs', '/tmp', '--tmpfs', '/run',
                   '--tmpfs', '/var/cache/zypp', '--tmpfs', '/var/log', '--proc', '/proc', '--dev', '/dev',
                   '--ro-bind', '/etc/resolv.conf', '/run/netconfig/resolv.conf',
                   '--ro-bind', repos, '/etc/zypp/repos.d']
        for cap in ('CHOWN', 'FOWNER', 'DAC_OVERRIDE', 'SETGID', 'SETUID', 'FSETID', 'SETFCAP'):
            command.extend(['--cap-add', 'CAP_' + cap])
        command.extend(['--', '/bin/sh', '-ec', """
if ! rpm -q openssh-server; then
    zypper --non-interactive refresh oss
    zypper --non-interactive --no-refresh install --from oss --no-recommends openssh-server
fi
rpm -q openssh-server
test -x /usr/sbin/sshd
test -x /usr/bin/ssh-keygen
systemctl --root=/ enable sshd.service
"""])
        subprocess.run(command, check=True, timeout=900, env={'PATH': '/usr/sbin:/usr/bin:/sbin:/bin'})
