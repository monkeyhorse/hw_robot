"""Build and check the OpenCV YuNet ONNX model for RK3588 in Linux."""

import argparse
import hashlib
from importlib.metadata import version
import json
from pathlib import Path

import numpy as np

from compile_rknn import ROOT, require_ok
from rknn_yunet import SIZE, OUTPUT_NAMES, OUTPUT_SHAPES


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('onnx', type=Path)
    parser.add_argument('--output', type=Path, default=ROOT/'models'/'yunet.rknn')
    args = parser.parse_args()
    if args.output.exists() or args.output.with_suffix('.rknn.json').exists():
        raise FileExistsError(args.output)

    import onnxruntime as ort
    from rknn.api import RKNN

    source = args.onnx.resolve()
    session = ort.InferenceSession(str(source), providers=['CPUExecutionProvider'])
    input_info, = session.get_inputs()
    if input_info.shape != [1, 3, SIZE, SIZE] or input_info.type != 'tensor(float)':
        raise ValueError('Expected YuNet with static NCHW 640×640 BGR input')
    if tuple(item.name for item in session.get_outputs()) != OUTPUT_NAMES:
        raise ValueError('Unexpected YuNet ONNX outputs or output order')

    temporary = args.output.with_suffix('.pending.rknn')
    rknn = RKNN(verbose=False)
    try:
        require_ok('config', rknn.config(target_platform='rk3588'))
        require_ok('load_onnx', rknn.load_onnx(model=str(source)))
        require_ok('build', rknn.build(do_quantization=False))
        require_ok('export_rknn', rknn.export_rknn(str(temporary)))
        require_ok('init_runtime (simulator)', rknn.init_runtime())
        tensor = np.random.default_rng(7).integers(0, 256, size=input_info.shape).astype(np.float32)
        expected = session.run(list(OUTPUT_NAMES), {input_info.name: tensor})
        actual = rknn.inference(inputs=[tensor], data_format=['nchw'])
        if actual is None or tuple(output.shape for output in actual) != OUTPUT_SHAPES:
            raise ValueError('RKNN simulator output layout differs from the YuNet export')
        deltas = {}
        for name, estimate, reference in zip(OUTPUT_NAMES, actual, expected):
            error = np.abs(estimate - reference)
            if not np.isfinite(error).all():
                raise ValueError(f'{name} produced non-finite values')
            deltas[name] = {'mean_abs_error': float(error.mean()), 'max_abs_error': float(error.max())}
        manifest = {
            'platform': 'rk3588', 'toolkit2': version('rknn-toolkit2'), 'quantized': False,
            'input_size': SIZE, 'input_pixels': 'BGR, float32, 0–255',
            'output_names': OUTPUT_NAMES, 'output_shapes': OUTPUT_SHAPES,
            'onnx_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
            'rknn_sha256': hashlib.sha256(temporary.read_bytes()).hexdigest(),
            'simulator': {'input': 'seeded synthetic BGR tensor', 'outputs': deltas},
        }
        temporary.replace(args.output)
        args.output.with_suffix('.rknn.json').write_text(json.dumps(manifest, indent=2)+'\n', encoding='utf-8')
        print(args.output)
    finally:
        rknn.release()
        temporary.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
