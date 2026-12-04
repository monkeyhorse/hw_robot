"""ROI-only zero-shot semantic state candidates. Scores are not calibrated probabilities."""
import hashlib,json
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
PROMPTS={
 'door':{'open':'a photo of an open door with a visible doorway','closed':'a photo of a fully closed door','unknown':'a photo without a clearly visible door'},
 'window':{'open':'a photo of an open casement window with its sash swung away from the frame','closed':'a photo of a closed window with all panes shut in the frame','unknown':'a photo without a clearly visible window'},
 'lamp':{'on':'a photo of a light bulb or ceiling lamp emitting bright light','off':'a photo of an unlit light bulb or ceiling lamp switched off','unknown':'a photo without a clearly visible lamp'},
 'appliance':{'on':'a close-up photo of an appliance with a lit power indicator or illuminated display','off':'a close-up photo of an appliance with an unlit power indicator and dark display','unknown':'an appliance whose operating state is not visually observable'},
}
STATE_GALLERY=ROOT/'runs/private_vision/state_gallery.json'

def validate_scene(config):
    if not isinstance(config,dict) or set(config)-{'rois','floor_polygon','rest_polygon','walkway_polygon','danger_polygon'}:raise ValueError('Unknown scene configuration field')
    if not isinstance(config.get('rois',[]),list) or len(config.get('rois',[]))>8:raise ValueError('At most eight ROIs')
    for roi in config.get('rois',[]):
        if not isinstance(roi,dict) or set(roi)!={'name','task','rect','expected'} or not isinstance(roi['name'],str) or not 1<=len(roi['name'])<=40 or roi['task'] not in PROMPTS:raise ValueError('Invalid ROI fields')
        if roi['expected'] not in ({'on','off'} if roi['task'] in ('lamp','appliance') else {'open','closed'}):raise ValueError('Invalid expected state')
        rect=np.asarray(roi['rect'],dtype=float)
        if rect.shape!=(4,) or not np.isfinite(rect).all() or (rect<0).any() or (rect>1).any() or rect[2]<=rect[0] or rect[3]<=rect[1]:raise ValueError('ROI must be normalized x1,y1,x2,y2')
    for key in ('floor_polygon','rest_polygon','walkway_polygon','danger_polygon'):
        if config.get(key):
            a=np.asarray(config[key],dtype=float)
            if a.ndim!=2 or a.shape[1]!=2 or not 3<=len(a)<=20 or not np.isfinite(a).all() or (a<0).any() or (a>1).any():raise ValueError('Invalid normalized polygon')
    return config

class VisualStateEngine:
    def __init__(self,gallery_path=None):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        self.gallery_path=Path(gallery_path or STATE_GALLERY)
        folder=ROOT/'models/clip';manifest=json.loads((folder/'manifest.json').read_text())
        self.encoder_sha=next(r['sha256'] for r in manifest['files'] if r['file']=='vision_model_quantized.onnx')
        for row in manifest['files']:
            if hashlib.sha256((folder/row['file']).read_bytes()).hexdigest()!=row['sha256']:raise ValueError('CLIP checksum mismatch')
        self.tokenizer=Tokenizer.from_file(str(folder/'tokenizer.json'));self.tokenizer.enable_truncation(max_length=77);self.tokenizer.enable_padding(length=77,pad_id=49407,pad_token='<|endoftext|>')
        options=ort.SessionOptions();options.intra_op_num_threads=2;options.inter_op_num_threads=1
        self.vision=ort.InferenceSession(str(folder/'vision_model_quantized.onnx'),sess_options=options,providers=['CPUExecutionProvider'])
        self.text=ort.InferenceSession(str(folder/'text_model_quantized.onnx'),sess_options=options,providers=['CPUExecutionProvider'])
        self.text_features={}
        self.lamp_head=None
        self.lamp_head_sha=None
        head_dir=ROOT/'models/state_heads'
        if (head_dir/'manifest.json').exists():
            head_manifest=json.loads((head_dir/'manifest.json').read_text());path=head_dir/head_manifest['file']
            if hashlib.sha256(path.read_bytes()).hexdigest()!=head_manifest['sha256']:raise ValueError('State head checksum mismatch')
            self.lamp_head=json.loads(path.read_text())
            self.lamp_head_sha=head_manifest['sha256']
            if self.lamp_head['encoder_sha256']!=self.encoder_sha:raise ValueError('State head encoder mismatch')
        for task,prompts in PROMPTS.items():
            tokens=self.tokenizer.encode_batch(list(prompts.values()));inputs={'input_ids':np.array([t.ids for t in tokens],dtype=np.int64),'attention_mask':np.array([t.attention_mask for t in tokens],dtype=np.int64)}
            features=self.text.run(None,{i.name:inputs[i.name] for i in self.text.get_inputs()})[0]
            self.text_features[task]=features/np.linalg.norm(features,axis=-1,keepdims=True)
    def gallery(self):
        data=json.loads(self.gallery_path.read_text(encoding='utf-8')) if self.gallery_path.exists() else {'schema':1,'encoder_sha256':self.encoder_sha,'samples':[]}
        if data['samples'] and data.get('encoder_sha256')!=self.encoder_sha:raise ValueError('State references belong to a different/unversioned encoder')
        if not data['samples']:data['encoder_sha256']=self.encoder_sha
        return data
    def feature(self,image,rect):
        from PIL import Image
        h,w=image.shape[:2];x1,y1,x2,y2=rect;crop=image[int(y1*h):int(y2*h),int(x1*w):int(x2*w)]
        if min(crop.shape[:2])<24:raise ValueError('ROI too small')
        pil=Image.fromarray(crop[:,:,::-1]);sw,sh=pil.size;scale=224/min(sw,sh);pil=pil.resize((int(sw*scale),int(sh*scale)),Image.Resampling.BICUBIC);sw,sh=pil.size;pil=pil.crop(((sw-224)//2,(sh-224)//2,(sw-224)//2+224,(sh-224)//2+224))
        pixels=(np.asarray(pil).astype(np.float32)/255-np.array([.48145466,.4578275,.40821073],dtype=np.float32))/np.array([.26862954,.26130258,.27577711],dtype=np.float32)
        feature=self.vision.run(None,{'pixel_values':np.ascontiguousarray(pixels.transpose(2,0,1)[None])})[0]
        if not np.isfinite(feature).all() or np.linalg.norm(feature)<1e-8:raise ValueError('Invalid state embedding')
        return feature/np.linalg.norm(feature,axis=-1,keepdims=True)
    def calibrate(self,image_path,roi,label,confirmed=False):
        from .base import read_image
        validate_scene({'rois':[roi]})
        if not confirmed or label not in PROMPTS[roi['task']] or label=='unknown':raise ValueError('Explicit known visible-state confirmation required')
        feature=self.feature(read_image(image_path),roi['rect']);gallery=self.gallery()
        if len(gallery['samples'])>=200:raise ValueError('Calibration limit reached')
        sample=dict(name=roi['name'],task=roi['task'],label=label,rect=roi['rect'],source_sha256=hashlib.sha256(Path(image_path).read_bytes()).hexdigest(),feature=feature[0].tolist())
        same=[r for r in gallery['samples'] if all(r[k]==sample[k] for k in ('name','task','rect','source_sha256'))]
        if same:
            if any(r['label']!=label for r in same):raise ValueError('This exact source ROI already has a different label; clear the object references before relabeling')
            return {k:v for k,v in same[0].items() if k!='feature'}
        sample['annotation_source']='operator_confirmation'
        gallery['samples'].append(sample);self.gallery_path.parent.mkdir(parents=True,exist_ok=True);tmp=self.gallery_path.with_suffix('.tmp');tmp.write_text(json.dumps(gallery,ensure_ascii=False),encoding='utf-8');tmp.replace(self.gallery_path)
        return {k:v for k,v in sample.items() if k!='feature'}
    def infer(self,image,rois,source_sha256=None):
        results=[];gallery=self.gallery()
        for roi in rois:
            try:feature=self.feature(image,roi['rect'])
            except ValueError as exc:results.append(dict(name=roi['name'],state='UNCERTAIN',reason=str(exc)));continue
            scores=(feature@self.text_features[roi['task']].T)[0];order=np.argsort(scores)[::-1];labels=list(PROMPTS[roi['task']]);label=labels[int(order[0])];margin=float(scores[order[0]]-scores[order[1]])
            candidate=label if label!='unknown' and margin>=.025 else 'unknown'
            method='clip_roi_zero_shot';reference_scores={};refs=[s for s in gallery['samples'] if s['name']==roi['name'] and s['task']==roi['task']]
            for label_ref in {s['label'] for s in refs}:reference_scores[label_ref]=max(float(feature[0]@np.array(s['feature'])) for s in refs if s['label']==label_ref)
            if len(reference_scores)>=2:
                ranked=sorted(reference_scores,key=reference_scores.get,reverse=True);margin=reference_scores[ranked[0]]-reference_scores[ranked[1]];candidate=ranked[0] if reference_scores[ranked[0]]>=.65 and margin>=.015 else 'unknown';method='clip_roi_local_reference'
            elif roi['task']=='lamp' and self.lamp_head:
                score=float(feature[0]@np.array(self.lamp_head['weights'])+self.lamp_head['bias']);threshold=self.lamp_head['unknown_margin'];candidate='on' if score>=threshold else 'off' if score<=-threshold else 'unknown';margin=abs(score);method='clip_supervised_lamp_prototype'
            elif roi['task']=='appliance':candidate='unknown'
            results.append(dict(name=roi['name'],task=roi['task'],rect=roi['rect'],expected=roi['expected'],candidate=candidate,state='UNCERTAIN',requires_review=True,candidate_mismatch=candidate!='unknown' and candidate!=roi['expected'],cosine_scores=dict(zip(labels,map(float,scores))),reference_scores=reference_scores,reference_replay=any(s['source_sha256']==source_sha256 for s in refs) if source_sha256 else None,reference_replay_check='exact_source_hash_only; a mismatch does not prove independence',encoder_sha256=self.encoder_sha,head_sha256=self.lamp_head_sha if method=='clip_supervised_lamp_prototype' else None,margin=margin,method=method,scope='Experimental candidate; calibration replay is not independent validation; not proof of actual electrical power'))
        return results
