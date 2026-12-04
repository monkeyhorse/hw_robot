"""Optional visual modules with explicit errors and no simulator/sensor fallback."""
from .visual_risks import VisualRiskEngine
from .visual_state import validate_scene

class SceneVision:
    def __init__(self,config=None,source_sha256=None):
        self.config=validate_scene(config or {});self.errors={};self.face=None;self.states=None;self.source_sha256=source_sha256
        self.risks=VisualRiskEngine(self.config)
        try:
            from .face_identity import FaceEngine
            self.face=FaceEngine()
        except Exception as exc:self.errors['face']=str(exc)
        if self.config.get('rois'):
            try:
                from .visual_state import VisualStateEngine
                self.states=VisualStateEngine()
            except Exception as exc:self.errors['visible_states']=str(exc)
    def infer(self,image,record,timestamp,index):
        result={'errors':dict(self.errors),'states':[],'faces':[],'hazards':[],'risk':'UNKNOWN'}
        if self.face:
            try:result['faces']=self.face.infer(image)['faces']
            except Exception as exc:result['errors']['face']=str(exc)
        if self.states:
            try:result['states']=self.states.infer(image,self.config['rois'],self.source_sha256)
            except Exception as exc:result['errors']['visible_states']=str(exc)
        observed=self.risks.infer(record,image.shape,timestamp,index,identity=result['faces'])
        result.update(tracks=observed['tracks'],walkway_safety='UNKNOWN');result['hazards']=observed['hazards']
        for state in result['states']:
            if state.get('candidate_mismatch'):result['hazards'].append({'kind':'visible_state_mismatch_candidate','name':state['name'],'candidate':state['candidate'],'expected':state['expected']})
        if result['hazards']:result['risk']='REVIEW'
        return result
