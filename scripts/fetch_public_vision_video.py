import hashlib,json,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':
    row=json.loads((ROOT/'data/public_samples/video_manifest.json').read_text())
    path=ROOT/row['file']
    if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest()!=row['sha256']:
        data=urllib.request.urlopen(row['source'],timeout=60).read()
        if hashlib.sha256(data).hexdigest()!=row['sha256']:raise ValueError('Public video checksum mismatch')
        path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_suffix('.download');tmp.write_bytes(data);tmp.replace(path)
    print('Verified',path)
