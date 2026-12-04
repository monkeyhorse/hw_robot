"""Start the PC console, or show its URL when already running."""
import json,socket,sys,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))

if __name__=='__main__':
    try:
        with socket.create_connection(('127.0.0.1',8001),timeout=1):occupied=True
    except OSError:occupied=False
    if occupied:
        try:
            with urllib.request.urlopen('http://127.0.0.1:8001/api/state',timeout=2) as r:record=json.load(r)
            if record.get('service')=='homeguard-pc-vision':print('PC console already running: http://127.0.0.1:8001/');sys.exit(0)
        except (OSError,ValueError):pass
        print('Port 8001 is occupied by another program. No process was stopped.',file=sys.stderr);sys.exit(1)
    import uvicorn
    uvicorn.run('pc_vision.service:create_app',factory=True,host='127.0.0.1',port=8001)
