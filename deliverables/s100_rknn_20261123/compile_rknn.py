"""Compile verified static ONNX exports in Linux using Rockchip Toolkit2."""
import argparse
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent


def require_ok(operation, status):
    if status != 0:
        raise RuntimeError(f'{operation} failed with status {status}')


def verify_simulator(rknn, source, entry, split_heads):
    import numpy as np
    import onnxruntime as ort

    size = entry['size']
    tensor = np.random.default_rng(7).random((1, 3, size, size), dtype=np.float32)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    reference = ort.InferenceSession(str(source), sess_options=options,
                                    providers=['CPUExecutionProvider'])
    expected, = reference.run(None, {reference.get_inputs()[0].name: tensor})
    require_ok('init_runtime (simulator)', rknn.init_runtime())
    outputs = rknn.inference(inputs=[tensor], data_format=['nchw'])
    if outputs is None:
        raise ValueError('No simulator outputs')
    if split_heads:
        from rknn_heads import decode_heads
        actual = decode_heads(outputs, size, len(entry['names']))
    elif len(outputs) == 1:
        actual = np.asarray(outputs[0], dtype=np.float32)
    else:
        raise ValueError('Expected one simulator output')
    if actual.shape != expected.shape or not np.isfinite(actual).all():
        raise ValueError(f'Unexpected simulator output shape or non-finite values: {actual.shape}')
    return {
        'input_shape': list(tensor.shape),
        'raw_output_shapes': [list(output.shape) for output in outputs],
        'output_shape': list(actual.shape),
        'mean_abs_error': float(np.mean(np.abs(actual - expected))),
        'max_abs_error': float(np.max(np.abs(actual - expected))),
        'input': 'synthetic seeded RGB tensor',
    }


def build_input(source, entry, directory):
    if entry['task'] != 'detect':
        return source
    import onnx
    from onnx.utils import Extractor

    model = onnx.shape_inference.infer_shapes(onnx.load(str(source)))
    shapes = {tensor.name: tuple(dim.dim_value for dim in tensor.type.tensor_type.shape.dim)
              for tensor in model.graph.value_info}
    outputs = []
    for index, stride in enumerate((8, 16, 32)):
        side = entry['size'] // stride
        existing_head = f'/model.22/Concat{"_" + str(index) if index else ""}_output_0'
        if shapes.get(existing_head) == (1, 64 + len(entry['names']), side, side):
            outputs.append(existing_head)
            continue
        regression = f'/model.22/cv2.{index}/cv2.{index}.2/Conv_output_0'
        classification = f'/model.22/cv3.{index}/cv3.{index}.2/Conv_output_0'
        if shapes.get(regression) != (1, 64, side, side):
            raise ValueError(f'Unexpected regression tensor for stride {stride}: {shapes.get(regression)}')
        if shapes.get(classification) != (1, len(entry['names']), side, side):
            raise ValueError(f'Unexpected classification tensor for stride {stride}: {shapes.get(classification)}')
        output = f'detect_head_stride_{stride}'
        # Newer exports flatten the heads before concatenation. Keep the grids intact for RK3588.
        model.graph.node.append(onnx.helper.make_node('Concat', [regression, classification], [output], axis=1))
        outputs.append(output)
    model = onnx.shape_inference.infer_shapes(model)
    heads = Extractor(model).extract_model(['images'], outputs)
    onnx.checker.check_model(heads)
    target = Path(directory)/'detect_heads.onnx'
    onnx.save(heads, str(target))
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('models', nargs='+')
    parser.add_argument('--release-dir', type=Path, default=ROOT)
    parser.add_argument('--verify-simulator', action='store_true')
    args = parser.parse_args()
    release = args.release_dir.resolve()
    models = json.loads((release/'models.json').read_text(encoding='utf-8'))
    unknown = set(args.models) - models.keys()
    if unknown:
        parser.error(f'Unknown model(s): {", ".join(sorted(unknown))}')

    from rknn.api import RKNN

    for name in dict.fromkeys(args.models):
        source = release/'models'/f'{name}.onnx'
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        if digest != models[name]['onnx_sha256']:
            raise ValueError(f'ONNX checksum mismatch: {source}')
        output = source.with_suffix('.rknn')
        if output.exists():
            raise FileExistsError(output)
        temporary = source.with_suffix('.pending.rknn')
        rknn = RKNN(verbose=False)
        try:
            require_ok('config', rknn.config(target_platform='rk3588'))
            split_heads = models[name]['task'] == 'detect'
            with TemporaryDirectory() as directory:
                graph = build_input(source, models[name], directory)
                require_ok('load_onnx', rknn.load_onnx(model=str(graph)))
            require_ok('build', rknn.build(do_quantization=False))
            require_ok('export_rknn', rknn.export_rknn(str(temporary)))
            record = {
                'platform': 'rk3588', 'quantized': False,
                'toolkit2': version('rknn-toolkit2'), 'onnx_sha256': digest,
                'output_layout': 'yolov8_detect_heads' if split_heads else 'yolov8_decoded',
                'rknn_sha256': hashlib.sha256(temporary.read_bytes()).hexdigest(),
            }
            if args.verify_simulator:
                record['simulator'] = verify_simulator(rknn, source, models[name], split_heads)
            temporary.replace(output)
            output.with_suffix('.rknn.json').write_text(json.dumps(record, indent=2)+'\n', encoding='utf-8')
            print(output)
        finally:
            rknn.release()
            temporary.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
