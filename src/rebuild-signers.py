"""Optional source rebuild of the two ShapeShift signers in a new directory."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import tarfile
import urllib.request
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
NODE = 'node-v22.23.4-win-x64'


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def download(url, destination, expected):
    with urllib.request.urlopen(url, timeout=180) as response, destination.open('xb') as out:
        shutil.copyfileobj(response, out)
    if digest(destination) != expected:
        raise ValueError('Distribution checksum mismatch for ' + destination.name)


def extract_tar(archive, dest, include):
    with tarfile.open(archive) as data:
        for member in data:
            if not member.isfile():
                continue
            parts = PurePosixPath(member.name).parts[1:]
            if not parts or not include('/'.join(parts)):
                continue
            local = dest.joinpath(*parts).resolve()
            if not local.is_relative_to(dest):
                raise ValueError('Unsafe archive path')
            local.parent.mkdir(parents=True, exist_ok=True)
            with data.extractfile(member) as source, local.open('wb') as out:
                shutil.copyfileobj(source, out)


def relevant(name):
    return (name in {'package.json','pnpm-lock.yaml','pnpm-workspace.yaml','LICENSE.md'} or
            name.startswith(('tsconfig','patches/','packages/hdwallet-native/','packages/hdwallet-core/')) or
            name.startswith('packages/') and name.endswith('/package.json'))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('new_directory', type=Path)
    args = cli.parse_args()
    if os.name != "nt":
        cli.error("This build recipe uses the pinned Windows x64 Node distribution.")
    base = args.new_directory.resolve()
    base.mkdir(parents=True, exist_ok=False)
    tooling = base / 'tools'
    tooling.mkdir()
    (base / 'bin').mkdir()
    (base / 'src').mkdir()
    for name in ('build-signers.cjs', 'native.cjs', 'funding.cjs'):
        shutil.copyfile(ROOT/'src'/name, base/'src'/name)
    with (ROOT/'build'/'source-verification.json').open(encoding='utf-8-sig') as f:
        sources = json.load(f)
    archive = tooling / (NODE+'.zip')
    download('https://nodejs.org/dist/v22.23.4/'+archive.name, archive,
             'cbc74b5e0982c9dbb41525fd8fb5dcd32fbee237863f7829072f4639a1ce5f20')
    with ZipFile(archive) as z:
        z.extractall(tooling)
    node = tooling / NODE / 'node.exe'
    environment = dict(os.environ, PATH=str(node.parent)+os.pathsep+os.environ['PATH'], CI='true',
                       npm_config_cache=str(tooling/'npm-cache'), PNPM_HOME=str(tooling/'pnpm-home'))
    mgr = tooling/'pnpm-10.30.3.tgz'
    download('https://registry.npmjs.org/pnpm/-/pnpm-10.30.3.tgz',mgr,
             'ff0a72140f6a6d66c0b284f6c9560aff605518e28c29aeac25fb262b74331588')
    extract_tar(mgr, tooling/'pnpm', lambda _: True)
    support = tooling/'js'
    support.mkdir()
    for name in ('package.json','package-lock.json'):
        shutil.copyfile(ROOT/'build'/'build-support'/name, support/name)
    subprocess.run([node,node.parent/'node_modules/npm/bin/npm-cli.js','ci','--no-fund','--no-audit'],
                   cwd=support, env=environment, check=True)
    for variant in ('old','fixed'):
        meta = sources[variant]
        dest = base/'upstream'/variant
        dest.mkdir(parents=True)
        tar = tooling/(variant+'.tar.gz')
        download('https://codeload.github.com/shapeshift/web/tar.gz/'+meta['commit'], tar, meta['archive_sha256'])
        extract_tar(tar, dest, relevant)
        for path, expected in meta['files'].items():
            if digest(dest/path) != expected:
                raise ValueError('Source mismatch for '+path)
        subprocess.run([node,tooling/'pnpm/bin/pnpm.cjs','--filter','@shapeshiftoss/hdwallet-native...',
                        'install','--frozen-lockfile','--ignore-scripts','--config.node-linker=isolated',
                        '--config.manage-package-manager-versions=false','--store-dir',tooling/'pn-store',
                        '--virtual-store-dir',tooling/('v-'+variant),'--reporter=append-only'],
                       cwd=dest,env=environment,check=True)
        if digest(dest/'pnpm-lock.yaml') != meta['lockfile_sha256']:
            raise ValueError('Lockfile changed during installation')
    subprocess.run([node,base/'src/build-signers.cjs'],cwd=base,env=environment,check=True)
    print('Built the funding helper and both locked source signers in', base/'bin')


if __name__ == '__main__':
    main()
