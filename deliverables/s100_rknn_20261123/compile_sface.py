"""Compile OpenCV SFace with native RGB pixels and normalization in its graph."""

import argparse
import hashlib
import json
from pathlib import Path

from compile_rknn import ROOT, require_ok


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('onnx', type=Path)
    parser.add_argument('--output', type=Path, default=ROOT / 'models' / 'sface.rknn')
    args = parser.parse_args()
    if args.output.exists() or args.output.with_suffix('.rknn.json').exists():
        raise FileExistsError(args.output)

    from importlib.metadata import version
    from rknn.api import RKNN

    temporary = args.output.with_suffix('.pending.rknn')
    rknn = RKNN(verbose=False)
    try:
        require_ok('config', rknn.config(target_platform='rk3588'))
        require_ok('load_onnx', rknn.load_onnx(model=str(args.onnx.resolve()), inputs=['data'],
                                              input_size_list=[[1, 3, 112, 112]], outputs=['fc1']))
        require_ok('build', rknn.build(do_quantization=False))
        require_ok('export', rknn.export_rknn(str(temporary)))
        manifest = {'platform': 'rk3588', 'toolkit2': version('rknn-toolkit2'), 'quantized': False,
                    'input': 'NHWC RGB 112x112 float32, 0–255', 'embedding_size': 128,
                    'onnx_sha256': hashlib.sha256(args.onnx.read_bytes()).hexdigest(),
                    'rknn_sha256': hashlib.sha256(temporary.read_bytes()).hexdigest()}
        temporary.replace(args.output)
        args.output.with_suffix('.rknn.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
        print(args.output)
    finally:
        rknn.release()
        temporary.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
