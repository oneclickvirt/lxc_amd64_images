#!/usr/bin/env python3
"""Build an exact, bounded repair matrix for retained container releases."""
import json
import os
import re

from published_image_suite import published
from release_assets import Publisher


NAME = re.compile(r'([A-Za-z0-9]+)_[A-Za-z0-9.-]+_([A-Za-z0-9.-]+)_'
                  r'(amd64|x86_64|arm64|aarch64)_(default|cloud|openrc|systemd)\.tar\.xz')
ARCHITECTURES = ['amd64']


def select(assets, image, distro='all', architecture='all', exact_release=''):
    names = image.split()
    if not 1 <= len(names) <= 32 or len(set(names)) != len(names):
        raise ValueError('Specify between 1 and 32 distinct published container filenames')
    rows = {}
    for filename in names:
        match = NAME.fullmatch(filename)
        if not match:
            raise ValueError('Expected an exact published container filename')
        name, release, raw_arch, _ = match.groups()
        arch = {'x86_64': 'amd64', 'aarch64': 'arm64'}.get(raw_arch, raw_arch)
        if (arch not in ARCHITECTURES or distro not in ('all', name)
                or architecture not in ('all', arch) or exact_release not in ('', release)):
            raise ValueError('Image does not match repository or requested distribution, release or architecture')
        matches = [asset for asset in assets if asset['name'] == filename]
        if (len(matches) != 1 or matches[0].get('tag') != name
                or matches[0].get('state') != 'uploaded' or not matches[0].get('size')):
            raise ValueError('Expected complete published image in its distribution release')
        # Keep variants sharing a publication lock in the same job. Otherwise
        # GitHub cancels pending jobs when multiple jobs use the same group.
        key = (name, release, arch)
        if key in rows:
            rows[key]['image'] += ' ' + filename
        else:
            rows[key] = {'distro': name, 'release': release, 'arch': arch, 'kind': 'container',
                         'runner': 'ubuntu-24.04-arm' if arch == 'arm64' else 'ubuntu-24.04',
                         'image': filename}
    return {'include': list(rows.values())}


def main():
    publisher = Publisher(os.environ['GITHUB_REPOSITORY'], os.environ['GH_TOKEN'])
    matrix = select(published(publisher), os.environ['IMAGE'], os.environ['DISTRO'],
                    os.environ['ARCH'], os.environ.get('RELEASE', ''))
    with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
        print('matrix=' + json.dumps(matrix, separators=(',', ':')), file=output)
        print('count=' + str(len(matrix['include'])), file=output)
    print('Selected published archives for validated repair:', os.environ['IMAGE'])


if __name__ == '__main__':
    main()
