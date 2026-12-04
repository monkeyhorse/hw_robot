"""Standalone export figures. Run with requirements-delivery installed."""
from pathlib import Path
import json,sys
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
ROOT=Path(__file__).resolve().parents[1];out=ROOT/'deliverables/figures';out.mkdir(parents=True,exist_ok=True)
plt.rcParams.update({'font.family':'DejaVu Sans','axes.spines.top':False,'axes.spines.right':False,'figure.dpi':160})
win=json.loads((ROOT/'runs/public_pose_windows/summary.json').read_text(encoding='utf-8'));vm=json.loads((ROOT/'runs/public_pose_ubuntu/summary.json').read_text(encoding='utf-8'))
for dataset in (win,vm):
 values=[v for row in dataset['rows'] for v in row['raw_ms']];dataset['overall_latency']={'p50_ms':float(np.median(values)),'p95_ms':float(np.percentile(values,95)),'samples':len(values)}
fig,ax=plt.subplots(figsize=(8,4.5));x=np.arange(2);w=.3
for i,key in enumerate(['p50_ms','p95_ms']):
 values=[d['overall_latency'][key] for d in (win,vm)];bars=ax.bar(x+(i-.5)*w,values,w,label=key.replace('_ms','').upper(),color=['#187a70','#e59b39'][i]);ax.bar_label(bars,fmt='%.1f',padding=3)
ax.set_xticks(x,['Windows CPU','Ubuntu VM CPU']);ax.set_ylabel('Inference latency (ms)');ax.set_title('Public image probes: 45 warm calls per host');ax.legend();fig.tight_layout();fig.savefig(out/'inference_latency.png');plt.close(fig)
variants=['original','dark','bright','blur','occluded'];fig,ax=plt.subplots(figsize=(8,4.5));values=[sum((r['people'] or 0)>0 for r in win['rows'] if r['variant']==v) for v in variants];bars=ax.bar(variants,values,color='#187a70');ax.bar_label(bars,fmt='%d/3',padding=3);ax.set_ylim(0,3.6);ax.set_ylabel('Source images with any person detection');ax.set_title('Diagnostic detection yield, NOT accuracy');fig.tight_layout();fig.savefig(out/'stress_detection_yield.png');plt.close(fig)
summary=json.loads((ROOT/'runs/experiment_summary/summary.json').read_text(encoding='utf-8'));values=[r['latency_ms'] for r in summary['report_latency_samples']]
latency={'samples':len(values),'p50_ms':float(np.median(values)),'p95_ms':float(np.percentile(values,95))}
fig,ax=plt.subplots(figsize=(8,4.5));bars=ax.bar(['First observation','After optional review'],[summary['first_uncertain'],summary['uncertain_after']],color=['#e59b39','#187a70']);ax.bar_label(bars,padding=3);ax.set_ylim(0,max(3,summary['first_uncertain']+1));ax.set_title(f"Uncertain results in {summary['cases']} fixed Gazebo captures");ax.set_ylabel('Count (not a real-home accuracy study)');fig.tight_layout();fig.savefig(out/'active_review_comparison.png');plt.close(fig)
(ROOT/'deliverables/experiment_metrics.json').write_text(json.dumps({'windows':win['overall_latency'],'ubuntu_vm':vm['overall_latency'],'report_update_local':latency,'gazebo_replay':{k:summary[k] for k in ['cases','first_uncertain','uncertain_after','review_resolved']},'scope':'Public stress probes and existing fixed Gazebo logs. Repeated frames/variants are not independent samples; no real-home precision/recall claim.'},indent=2),encoding='utf-8')
print((ROOT/'deliverables/experiment_metrics.json').read_text(encoding='utf-8'))
