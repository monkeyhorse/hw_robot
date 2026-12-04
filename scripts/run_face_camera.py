"""USB camera face recognition console: enroll a person, then show matched names live.

Reuses perception.face_identity (YuNet detector + SFace embedding, cosine template match).
Scope: local template matching only. No liveness detection, no age/role inference from
appearance, and a match is never an authorization decision. Printed or screen-shown faces
can match; keep that limitation in any report or demo.

Usage:
  python scripts/run_face_camera.py --list
  python scripts/run_face_camera.py --enroll-from 照片.jpg --name 张三 --role adult --consent
  python scripts/run_face_camera.py --enroll-camera --name 张三 --role adult --consent
  python scripts/run_face_camera.py --camera 0
  python scripts/run_face_camera.py --camera 0 --headless --max-seconds 10
"""
import argparse,json,sys,time
from pathlib import Path
import cv2,numpy as np

for stream in (sys.stdout,sys.stderr):
    try:stream.reconfigure(encoding='utf-8',errors='replace')
    except (AttributeError,ValueError):pass

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from perception.face_identity import FaceEngine

from face_overlay import best_face,draw_results,open_camera  # 与网页 UI 共用同一套绘图/相机代码


def print_members(engine):
    gallery=engine.gallery()
    print(f"登记库: {engine.gallery_path}")
    print(f"模型 sha256: {engine.model_sha[:16]}…")
    if not gallery['members']:print('  （空，先 --enroll-from 或 --enroll-camera）');return
    for member in gallery['members']:
        print(f"  {member['name']}\t角色={member['role']}\t模板={len(member['templates'])}\tid={member['id'][:8]}")


def enroll_from_image(engine,args):
    from perception.base import read_image
    faces=engine.features(read_image(args.enroll_from))
    if not faces:raise SystemExit(f'{args.enroll_from} 里没有检测到人脸')
    for index,face in enumerate(faces):
        x1,y1,x2,y2=face['box']
        print(f"  人脸[{index}] 框 {x2-x1:.0f}x{y2-y1:.0f} 清晰度={face['blur']:.0f} 合格={face['quality_ok']}")
    index=args.face_index if args.face_index is not None else max(range(len(faces)),key=lambda i:(faces[i]['box'][2]-faces[i]['box'][0])*(faces[i]['box'][3]-faces[i]['box'][1]))
    print(f"  选用人脸[{index}]")
    result=engine.enroll(args.enroll_from,args.name,args.role,authorized=args.consent,face_index=index)
    print('登记完成:',json.dumps(result,ensure_ascii=False))


def enroll_from_camera(engine,args):
    cap,frame=open_camera(args.camera,args.width,args.height)
    if cap is None:raise SystemExit(f'打不开摄像头 {args.camera}；先用 --list 或检查设备管理器')
    args.save_dir.mkdir(parents=True,exist_ok=True)
    captured=None;best=None;seen=0;usable=0
    try:
        deadline=time.time()+args.enroll_seconds
        while time.time()<deadline:
            ok,frame=cap.read()
            if not ok or frame is None:raise SystemExit('摄像头读帧失败')
            faces=engine.features(frame)
            seen+=1
            pick=best_face(faces)
            if pick:
                usable+=1
                if best is None or pick['blur']>best['blur']:best,captured=pick,frame.copy()
            view=frame.copy()
            for f in faces:
                x1,y1,x2,y2=(int(v) for v in f['box'])
                cv2.rectangle(view,(x1,y1),(x2,y2),(80,200,80) if f['quality_ok'] else (160,160,160),2)
            cv2.putText(view,f"enrolling {args.name}: keep still, {max(0,deadline-time.time()):.0f}s",(8,24),
                        cv2.FONT_HERSHEY_SIMPLEX,.55,(230,230,230),1,cv2.LINE_AA)
            if not args.headless:
                cv2.imshow('enroll (q to cancel)',view)
                if cv2.waitKey(1)&0xFF in (ord('q'),27):raise SystemExit('已取消')
    finally:
        cap.release()
        if not args.headless:cv2.destroyAllWindows()
    if captured is None:
        print(f'采帧 {seen} 帧，其中合格人脸 {usable} 帧')
        raise SystemExit('没有采到合格人脸：确认人已进入画面、脸不小于 60 像素、不在逆光或运动模糊中')
    shot=args.save_dir/f"enroll-{args.name}-{time.strftime('%Y%m%d-%H%M%S')}.jpg"
    cv2.imwrite(str(shot),captured)
    result=engine.enroll(shot,args.name,args.role,authorized=args.consent,face_index=0)
    print('登记完成:',json.dumps(result,ensure_ascii=False))
    print('证据图:',shot)


def live(engine,args):
    cap,frame=open_camera(args.camera,args.width,args.height)
    if cap is None:raise SystemExit(f'打不开摄像头 {args.camera}；先用 --list 或检查设备管理器')
    args.save_dir.mkdir(parents=True,exist_ok=True)
    gallery=engine.gallery()
    note=f"gallery {len(gallery['members'])} member(s) | match: cosine>=0.50 and margin>=0.05 | no liveness"
    started=time.time();frames=0;matched_frames=0;best_snapshot=None;records=[]
    print(note);print('按键: q/ESC 退出, s 存快照')
    try:
        while True:
            ok,frame=cap.read()
            if not ok or frame is None:raise SystemExit('摄像头读帧失败或已断开')
            result=engine.infer(frame)
            frames+=1
            if any(f['identity']=='member_candidate' for f in result['faces']):
                matched_frames+=1
                if best_snapshot is None:best_snapshot=frame.copy()
            if args.headless:
                records.append(dict(t=round(time.time()-started,3),faces=len(result['faces']),
                                    matched=sum(1 for f in result['faces'] if f['identity']=='member_candidate'),
                                    names=[f['name'] for f in result['faces'] if f['identity']=='member_candidate'],
                                    similarity=[round(float(f['similarity']),4) for f in result['faces'] if f.get('similarity') is not None]))
            else:
                cv2.imshow('face recognition (q to quit)',draw_results(frame,result,note))
                key=cv2.waitKey(1)&0xFF
                if key in (ord('q'),27):break
                if key==ord('s'):
                    path=args.save_dir/f"snapshot-{time.strftime('%Y%m%d-%H%M%S')}.jpg"
                    cv2.imwrite(str(path),draw_results(frame,result,note));print('快照:',path)
            if args.max_frames and frames>=args.max_frames:break
            if args.max_seconds and time.time()-started>=args.max_seconds:break
    finally:
        cap.release()
        if not args.headless:cv2.destroyAllWindows()
    elapsed=max(1e-6,time.time()-started)
    summary=dict(source={'device_index':args.camera,'requested_width':args.width,'requested_height':args.height},
                 frames=frames,fps=round(frames/elapsed,1),frames_with_match=matched_frames,
                 registered_members=len(gallery['members']),
                 scope='Live cosine template match on YuNet+SFace. No liveness, no accuracy claim, not an entry decision.',
                 records=records[:400])
    out=args.save_dir/f"live-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    if best_snapshot is not None:
        shot=args.save_dir/f"match-{time.strftime('%Y%m%d-%H%M%S')}.jpg";cv2.imwrite(str(shot),best_snapshot);print('命中截图:',shot)
    print(f"帧数 {frames} / {elapsed:.1f}s = {frames/elapsed:.1f} FPS；有命中的帧 {matched_frames}")
    print('汇总:',out)


def main():
    parser=argparse.ArgumentParser(description='USB camera face recognition (YuNet + SFace)')
    parser.add_argument('--gallery',type=Path,default=None,help='登记库 JSON 路径，默认 runs/private_vision/face_gallery.json')
    parser.add_argument('--list',action='store_true',help='列出已登记成员')
    parser.add_argument('--enroll-from',type=Path,help='用一张图片登记')
    parser.add_argument('--enroll-camera',action='store_true',help='用摄像头现场登记')
    parser.add_argument('--enroll-seconds',type=float,default=6.0,help='现场登记采集时长')
    parser.add_argument('--name',help='成员名字')
    parser.add_argument('--role',choices=['adult','elder','child'],help='照护角色（人工配置，不靠外观推断）')
    parser.add_argument('--face-index',type=int,default=None,help='图片里有多张脸时指定序号')
    parser.add_argument('--consent',action='store_true',help='确认已获得该成员同意后才可登记')
    parser.add_argument('--camera',type=int,default=0)
    parser.add_argument('--width',type=int,default=640)
    parser.add_argument('--height',type=int,default=480)
    parser.add_argument('--headless',action='store_true',help='不开窗口（用于自动验证）')
    parser.add_argument('--max-frames',type=int,default=0)
    parser.add_argument('--max-seconds',type=float,default=0)
    parser.add_argument('--save-dir',type=Path,default=ROOT/'runs/face_camera')
    args=parser.parse_args()

    engine=FaceEngine(args.gallery)
    if args.list:print_members(engine);return

    if args.enroll_from or args.enroll_camera:
        if not args.name or not args.role:parser.error('登记需要 --name 和 --role')
        if not args.consent:parser.error('登记需要 --consent 明确确认已获得同意')
        if args.enroll_from:enroll_from_image(engine,args)
        else:enroll_from_camera(engine,args)
        return

    live(engine,args)


if __name__=='__main__':main()
