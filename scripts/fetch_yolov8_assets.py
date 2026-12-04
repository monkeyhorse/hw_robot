"""Fetch only official pinned source weights, verifying before atomic replacement."""
import hashlib,json,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]

def main():
    folder=ROOT/'models/yolov8'
    for entry in json.loads((folder/'source_manifest.json').read_text()):
        path=folder/entry['file']
        if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest()==entry['sha256']:continue
        data=urllib.request.urlopen(entry['url'],timeout=120).read()
        if hashlib.sha256(data).hexdigest()!=entry['sha256']:raise ValueError('Download checksum mismatch: '+entry['file'])
        temporary=path.with_suffix('.download');temporary.write_bytes(data);temporary.replace(path)
        print('Verified',path.name)
if __name__=='__main__':main()
