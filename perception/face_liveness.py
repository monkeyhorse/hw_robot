"""RGB face liveness via MiniFASNetV2 (3-class) with cv2.dnn.

Class order comes from the model card and the upstream repo: [live, print-attack, replay-attack].
The liveness score is p[live] = 1 - (p[print] + p[replay]).

Scope and limits, stated up front:
  * RGB only. No depth, no infrared, no motion challenge.
  * A good-quality photo or a bright phone screen can still pass; a dim real face can fail.
  * The default threshold is a generic starting point, NOT calibrated for this camera or room.
  * Liveness is an input to review, never proof that a person is present.
"""
import json
from pathlib import Path
import cv2,numpy as np

ROOT=Path(__file__).resolve().parents[1]
DEFAULT_MODEL=ROOT/'models/face/minifasnet_v2.onnx'
# Model card: output = [live, print-attack, replay-attack]
CLASSES=('live','print','replay')


class LivenessEngine:
    """Crop around the detected face, resize to 80x80, score with the ONNX classifier."""

    def __init__(self,model_path=None,threshold=.5):
        self.path=Path(model_path or DEFAULT_MODEL)
        if not self.path.exists():raise FileNotFoundError(f'缺少活体模型: {self.path}')
        self.threshold=float(threshold)
        self.net=cv2.dnn.readNetFromONNX(str(self.path))
        self.size=(80,80)
        # A model that returns the same distribution for a blank and for a noisy image is not
        # classifying anything. Refuse to offer a fake verdict in that case.
        self.usable,self.self_test_score=self._self_test()

    def _forward(self,blob):
        self.net.setInput(blob)
        logits=self.net.forward()[0].astype(float)
        shifted=np.exp(logits-logits.max())
        return shifted/shifted.sum()

    def _self_test(self):
        blank=np.zeros((1,3,80,80),np.float32)
        noise=np.random.RandomState(0).rand(1,3,80,80).astype(np.float32)
        try:
            a=self._forward(blank);b=self._forward(noise)
            spread=float(np.abs(a-b).sum())
        except Exception:
            return False,0.
        return spread>0.05,spread

    def score(self,frame,box,context_scale=2.7):
        x1,y1,x2,y2=(float(v) for v in box);w=max(1.,x2-x1);h=max(1.,y2-y1)
        cx,cy=(x1+x2)/2,(y1+y2)/2;side=max(w,h)*context_scale
        h_img,w_img=frame.shape[:2]
        sx1=int(max(0,cx-side/2));sy1=int(max(0,cy-side/2))
        sx2=int(min(w_img,cx+side/2));sy2=int(min(h_img,cy+side/2))
        crop=frame[sy1:sy2,sx1:sx2]
        if crop.size==0:return dict(label='unknown',real=0.,probs=[0.,0.,0.],error='empty crop')
        resized=cv2.resize(crop,self.size,interpolation=cv2.INTER_LINEAR)
        # Model card: BGR, pixel/255 -> [0,1]
        blob=cv2.dnn.blobFromImage(resized,scalefactor=1/255.,size=self.size,mean=(0,0,0),swapRB=False)
        self.net.setInput(blob)
        logits=self.net.forward()[0].astype(float)
        shifted=np.exp(logits-logits.max());probs=shifted/shifted.sum()
        live,printed,replay=(float(v) for v in probs)
        label='live' if live>=self.threshold else ('print' if printed>=replay else 'replay')
        return dict(label=label,real=live,probs=[float(v) for v in probs],
                    print=printed,replay=replay)

    def apply(self,result,frame,enabled=True):
        """Annotate every detected face; when enabled, a spoof verdict withdraws the identity."""
        faces=result.get('faces',[])
        if not enabled:
            for face in faces:
                face['liveness']='off';face['liveness_score']=None
            return result
        rejected=0
        for face in faces:
            if not face.get('quality_ok'):
                face['liveness']='unknown';face['liveness_score']=None
                continue
            try:verdict=self.score(frame,face['box'])
            except Exception as exc:
                face['liveness']='unknown';face['liveness_score']=None;face['liveness_error']=str(exc)
                continue
            face['liveness']=verdict['label'];face['liveness_score']=verdict['real']
            face['liveness_print']=verdict.get('print');face['liveness_replay']=verdict.get('replay')
            if verdict['label']!='live' and face.get('identity')=='member_candidate':
                face['identity']='liveness_rejected'
                face['matched_before_liveness']=face.get('name')
                face['name']=None;face['member_id']=None
                face['liveness_rejected']=True;face['liveness_kind']=verdict['label'];rejected+=1
        result['liveness_rejected']=rejected
        return result


def model_sha256():
    import hashlib
    return hashlib.sha256(DEFAULT_MODEL.read_bytes()).hexdigest() if DEFAULT_MODEL.exists() else None
