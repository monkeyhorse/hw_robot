"""YuNet + aligned SFace; local template matching is not liveness or access control."""
import hashlib,json,re,uuid
from pathlib import Path
import cv2,numpy as np
from .base import read_image
ROOT=Path(__file__).resolve().parents[1]
GALLERY=ROOT/'runs/private_vision/face_gallery.json'

class FaceEngine:
    def __init__(self,gallery_path=None):
        self.gallery_path=Path(gallery_path or GALLERY)
        folder=ROOT/'models/face'
        for row in json.loads((folder/'manifest.json').read_text()):
            if hashlib.sha256((ROOT/'models'/row['file']).read_bytes()).hexdigest()!=row['sha256']:raise ValueError('Face model checksum mismatch')
            if row['file']=='face/sface.onnx':self.model_sha=row['sha256']
        if tuple(map(int, cv2.__version__.split('.')[:2])) == (4, 5):
            from .yunet_compat import YuNet2023
            self.detector = YuNet2023(folder/'yunet.onnx')
        else:
            self.detector=cv2.FaceDetectorYN.create(str(folder/'yunet.onnx'),'',(320,320),.9,.3,5000)
        self.recognizer=cv2.FaceRecognizerSF.create(str(folder/'sface.onnx'),'')
    def gallery(self):
        if not self.gallery_path.exists():return {'schema':1,'model_sha256':self.model_sha,'members':[]}
        data=json.loads(self.gallery_path.read_text(encoding='utf-8'))
        if data['members'] and data.get('model_sha256')!=self.model_sha:raise ValueError('Face gallery belongs to a different/unversioned model')
        if not data['members']:data['model_sha256']=self.model_sha
        return data
    def save(self,gallery):
        self.gallery_path.parent.mkdir(parents=True,exist_ok=True);tmp=self.gallery_path.with_suffix('.tmp')
        tmp.write_text(json.dumps(gallery,ensure_ascii=False,indent=2),encoding='utf-8');tmp.replace(self.gallery_path)
    def features(self,image,embeddings=True):
        h,w=image.shape[:2];scale=min(1.,1280/max(h,w));small=cv2.resize(image,(round(w*scale),round(h*scale)))
        self.detector.setInputSize((small.shape[1],small.shape[0]));faces=self.detector.detect(small)[1];result=[]
        for detected in [] if faces is None else faces[:30]:
            face=detected.copy();face[:14]/=scale;x,y,bw,bh=face[:4]
            x1,y1,x2,y2=max(0,int(x)),max(0,int(y)),min(w,int(x+bw)),min(h,int(y+bh))
            crop=image[y1:y2,x1:x2];blur=float(cv2.Laplacian(cv2.cvtColor(crop,cv2.COLOR_BGR2GRAY),cv2.CV_64F).var()) if crop.size else 0.
            quality=min(bw,bh)>=60 and blur>=30
            vector=None
            if quality and embeddings:
                vector=self.recognizer.feature(self.recognizer.alignCrop(image,face)).reshape(-1).astype(float)
                norm=np.linalg.norm(vector)
                if not np.isfinite(vector).all() or norm<=1e-8:raise ValueError('Invalid face embedding')
                vector=(vector/norm).tolist()
            result.append(dict(box=[float(x),float(y),float(x+bw),float(y+bh)],landmarks=face[4:14].reshape(5,2).tolist(),score=float(face[14]),quality_ok=bool(quality),blur=blur,embedding=vector))
        return result
    def enroll(self,image_path,name,role,authorized=False,face_index=None):
        if not authorized:raise ValueError('Explicit permission is required before enrollment')
        name=name.strip()
        if not 1<=len(name)<=40 or any(ord(c)<32 for c in name) or role not in ('adult','elder','child'):raise ValueError('Invalid member name or configured role')
        faces=self.features(read_image(image_path))
        if face_index is None:
            if len(faces)!=1:raise ValueError('Multiple/no faces: preview and explicitly select a face index')
            face_index=0
        if not isinstance(face_index,int) or not 0<=face_index<len(faces) or not faces[face_index]['quality_ok']:raise ValueError('Selected face is missing, too small or blurred')
        gallery=self.gallery();member=next((m for m in gallery['members'] if m['name']==name),None)
        if member is None:
            if len(gallery['members'])>=30:raise ValueError('Gallery limit reached')
            member=dict(id=uuid.uuid4().hex,name=name,role=role,templates=[]);gallery['members'].append(member)
        if member['role']!=role:raise ValueError('Existing member role differs; delete and explicitly enroll again')
        if any(np.allclose(t,faces[face_index]['embedding'],atol=1e-7) for t in member['templates']):
            return {k:v for k,v in member.items() if k!='templates'}|{'template_count':len(member['templates'])}
        if len(member['templates'])>=10:raise ValueError('At most ten templates per member')
        member['templates'].append(faces[face_index]['embedding']);self.save(gallery)
        return {k:v for k,v in member.items() if k!='templates'}|{'template_count':len(member['templates'])}
    def delete(self,member_id):
        gallery=json.loads(self.gallery_path.read_text(encoding='utf-8')) if self.gallery_path.exists() else self.gallery();before=len(gallery['members']);gallery['members']=[m for m in gallery['members'] if m['id']!=member_id]
        if len(gallery['members'])==before:raise ValueError('Unknown member')
        self.save(gallery)
    def infer(self,image):
        gallery=self.gallery();results=[]
        for face in self.features(image,embeddings=bool(gallery['members'])):
            vector=face.pop('embedding');matches=[]
            if vector is not None:
                for m in gallery['members']:
                    score=max(float(np.dot(vector,t)) for t in m['templates']);matches.append((score,m))
            matches.sort(key=lambda x:x[0],reverse=True)
            best=matches[0][0] if matches else None;margin=best-matches[1][0] if len(matches)>1 else 1.
            matched=bool(matches and best>=.5 and margin>=.05)
            face.update(identity='member_candidate' if matched else 'unknown',member_id=matches[0][1]['id'] if matched else None,name=matches[0][1]['name'] if matched else None,role=matches[0][1]['role'] if matched else 'unknown',similarity=best,margin=margin if matches else None,liveness='unknown')
            results.append(face)
        return dict(method='yunet_sface',faces=results,registered_members=len(gallery['members']),scope='Cosine template match only; no liveness, actual age or automatic entry authorization; printed/screenshotted faces can match')
