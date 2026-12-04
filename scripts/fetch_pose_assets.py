"""Fetch pinned model assets; verify every digest before replacing local files."""
import argparse,hashlib,json,urllib.request,concurrent.futures
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
COMMIT='48b10fa505aeb51fbd127fc60a5c660040e823b7'
MODELS={'person_detection_mediapipe/person_detection_mediapipe_2023mar.onnx':'47fd5599d6fa17608f03e0eb0ae230baa6e597d7e8a2c8199fe00abea55a701f','pose_estimation_mediapipe/pose_estimation_mediapipe_2023mar.onnx':'9d89c599319a18fb7d2e28451a883476164543182bafca5f09eb2cf767ed2f3f'}

def download(url,path,expected):
    if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest()==expected:return 'already verified: '+str(path)
    data=urllib.request.urlopen(url,timeout=60).read()
    if hashlib.sha256(data).hexdigest()!=expected:raise ValueError('Checksum mismatch: '+url)
    path.parent.mkdir(parents=True,exist_ok=True);temp=path.with_suffix(path.suffix+'.download');temp.write_bytes(data);temp.replace(path)
    return 'downloaded: '+str(path)

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--public-samples',action='store_true');args=parser.parse_args();jobs=[]
    for relative,digest in MODELS.items():jobs.append((f'https://media.githubusercontent.com/media/opencv/opencv_zoo/{COMMIT}/models/{relative}',ROOT/'models/mediapipe'/Path(relative).name,digest))
    if args.public_samples:
        manifest=json.loads((ROOT/'data/public_samples/manifest.json').read_text(encoding='utf-8'))
        jobs.extend((row['source'],ROOT/row['image'],row['sha256']) for row in manifest['entries'])
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        for result in pool.map(lambda job:download(*job),jobs):print(result)
if __name__=='__main__':main()
