"""Curated archive: never includes credentials, environments, caches, or private work."""
from pathlib import Path
import zipfile,json,hashlib
ROOT=Path(__file__).resolve().parents[1]
def main():
    output=ROOT/'deliverables/submission/source_bundle.zip';files=set()
    directories=['robotclaw','navigation','perception','mission','reporting','configs','scripts','tools','tests','docs','simulation','third_party','models','data','operator_ui']
    excluded={'node_modules','__pycache__','.git','.venv','.venv-tools'}
    for name in directories:
        for p in (ROOT/name).rglob('*'):
            if not p.is_file() or any(v in excluded for v in p.parts):continue
            if p.suffix.lower() in ('.pyc','.key','.pem','.pfx') or p.name=='.env':continue
            files.add(p)
    for name in ['README.md','AGENTS.md','requirements.txt','requirements-ui.txt','requirements-vision.txt','requirements-delivery.txt']:
        p=ROOT/name
        if p.exists():files.add(p)
    evidence=['20261031-115505-aede85b5','20261031-092303-153e2902','20261031-112131-636d33ab','20261031-112251-03e7c3ee','20261031-112329-e1a4db04','20261031-112735-505253ab','blocked-path-probe-20261031-120116','moving-obstacle-20261031-121202','public_pose_windows','public_pose_ubuntu','experiment_summary','windows_acceptance']
    for name in evidence:
        files.update(p for p in (ROOT/'runs'/name).rglob('*') if p.is_file())
    files.update(p for p in (ROOT/'deliverables/figures').glob('*') if p.is_file())
    for name in ['experiment_metrics.json','hardware_readiness.json']:
        files.add(ROOT/'deliverables'/name)
    for name in ['README.md','evidence_index.md']:
        files.add(ROOT/'deliverables/submission'/name)
    manifest=[{'path':p.relative_to(ROOT).as_posix(),'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in sorted(files)]
    with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
        for p in sorted(files):archive.write(p,p.relative_to(ROOT).as_posix())
        archive.writestr('BUNDLE_MANIFEST.json',json.dumps(manifest,indent=2))
    with zipfile.ZipFile(output) as archive:
        assert archive.testzip() is None
        assert not any('/.ssh/' in name or '/node_modules/' in name or '/.venv/' in name for name in archive.namelist())
    print(json.dumps({'files':len(files),'bytes':output.stat().st_size,'sha256':hashlib.sha256(output.read_bytes()).hexdigest()}))
if __name__=='__main__':main()
