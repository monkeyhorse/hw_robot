"""Restore visual model files from pinned, hashed public manifests; no user inputs."""
import argparse,concurrent.futures,hashlib,json,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--light-training-data',action='store_true');args=parser.parse_args();jobs=[]
    for row in json.loads((ROOT/'models/face/manifest.json').read_text()):jobs.append((row['url'],ROOT/'models'/row['file'],row['sha256']))
    for row in json.loads((ROOT/'models/clip/manifest.json').read_text())['files']:jobs.append((row['source'],ROOT/'models/clip'/row['file'],row['sha256']))
    if args.light_training_data:
        for row in json.loads((ROOT/'data/public_light_states/manifest.json').read_text())['files']:jobs.append((row['source'],ROOT/row['file'],row['sha256']))
    def download(job):
        url,path,digest=job
        if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest()==digest:return path.name+' verified'
        data=urllib.request.urlopen(url,timeout=60).read()
        if hashlib.sha256(data).hexdigest()!=digest:raise ValueError('Asset checksum mismatch: '+path.name)
        path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_suffix('.download');tmp.write_bytes(data);tmp.replace(path);return path.name+' downloaded and verified'
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        for result in pool.map(download,jobs):print(result)
if __name__=='__main__':main()
