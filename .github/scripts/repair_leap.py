"""Restore the missing SSH package in retained Leap containers, before first boot."""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import subprocess
import tempfile


LEAP = re.compile(r'opensuse_(15\.[456])_\1_(?:x86_64|amd64|arm64|aarch64)_default\.(?:tar\.xz|zip)')


@contextmanager
def resolver_mountpoint(root):
    """Give bwrap a regular target without following links from the archive."""
    # Leap archives ship either an empty file or a netconfig symlink. Keep the
    # original inode outside the sandbox until the read-only mount is gone.
    etc = root / 'etc'
    if etc.is_symlink() or not etc.is_dir():
        raise ValueError('Expected an in-image etc directory')
    fd = os.open(etc, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        with tempfile.TemporaryDirectory(dir=root.parent) as tmp:
            saved = Path(tmp) / 'original'
            try:
                os.rename('resolv.conf', saved, src_dir_fd=fd)
            except FileNotFoundError:
                pass
            try:
                os.close(os.open('resolv.conf', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644, dir_fd=fd))
                yield
            finally:
                if saved.is_symlink() or saved.exists():
                    os.replace(saved, 'resolv.conf', dst_dir_fd=fd)
                else:
                    os.unlink('resolv.conf', dir_fd=fd)
    finally:
        os.close(fd)


def ensure_wicked_network(root):
    """Older raw Leap rootfs files have wicked enabled but only ifcfg-lo."""
    if not (root / 'usr/lib/systemd/system/wicked.service').is_file():
        return
    network = root / 'etc/sysconfig/network'
    if network.resolve() != root.resolve() / 'etc/sysconfig/network' or not network.is_dir():
        raise ValueError('Expected an in-image wicked network directory')
    # Keep explicit network configuration, without following symbolic links.
    config = network / 'ifcfg-eth0'
    try:
        with config.open('x') as stream:
            stream.write("STARTMODE='auto'\nBOOTPROTO='dhcp'\n")
    except FileExistsError:
        if not config.is_file() or config.is_symlink():
            raise ValueError('Unexpected wicked interface file')
        return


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

    if filename.endswith('.tar.xz'):
        ensure_wicked_network(root)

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
                   '--ro-bind', '/etc/resolv.conf', '/etc/resolv.conf',
                   '--ro-bind', repos, '/etc/zypp/repos.d']
        for cap in ('CHOWN', 'FOWNER', 'DAC_OVERRIDE', 'SETGID', 'SETUID', 'FSETID', 'SETFCAP'):
            command.extend(['--cap-add', 'CAP_' + cap])
        command.extend(['--', '/bin/sh', '-ec', """
if ! rpm -q openssh-server; then
    if command -v getent >/dev/null; then
        attempts=0
        until getent ahosts download.opensuse.org >/dev/null; do
            attempts=$((attempts + 1))
            [ "$attempts" -lt 4 ] || { echo 'Leap repository DNS unavailable' >&2; exit 1; }
            sleep "$attempts"
        done
    fi
    zypper --non-interactive refresh oss
    zypper --non-interactive --no-refresh install --from oss --no-recommends openssh-server
fi
rpm -q openssh-server
test -x /usr/sbin/sshd
test -x /usr/bin/ssh-keygen
systemctl --root=/ enable sshd.service
"""])
        with resolver_mountpoint(root):
            subprocess.run(command, check=True, timeout=900, env={'PATH': '/usr/sbin:/usr/bin:/sbin:/bin'})
