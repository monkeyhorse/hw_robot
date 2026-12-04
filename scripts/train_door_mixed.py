"""Train with equal per-original sampling of robot and augmented web images."""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
import random

import torch
from torch.utils.data import DataLoader, Sampler
from ultralytics.data.build import seed_worker
from ultralytics.models.yolo.detect.train import DetectionTrainer
from ultralytics.utils import LOGGER


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA = ROOT / 'data/curated/door_mixed_20261127/data.yaml'
DEFAULT_MODEL = ROOT / 'models/yolov8/yolov8n.pt'


class DoorSamplingPlan:
    def __init__(self, manifest, robot_per_source, seed, web_per_epoch=None):
        if robot_per_source not in (1, 2):
            raise ValueError('Choose one or two robot variants per original')
        groups = defaultdict(list)
        web = set()
        web_variants = defaultdict(list)
        paths = set()
        for line in manifest.read_text(encoding='utf-8').splitlines():
            row = json.loads(line)
            if row['split'] != 'train':
                continue
            path = (manifest.parent / row['image']).resolve()
            if path in paths or not path.is_file() or not row.get('label'):
                raise ValueError(f'Invalid or duplicate training image in {manifest}: {path}')
            paths.add(path)
            if row['domain'] == 'robot':
                groups[row['original_sha256']].append(path)
            elif row['domain'] == 'web':
                if 'web_original_image' in row:
                    original = (manifest.parent / row['web_original_image']).resolve()
                    web_variants[original].append(path)
                else:
                    web.add(path)
            else:
                raise ValueError(f"Unknown training source: {row['domain']}")
        if not groups or not web:
            raise ValueError('Mixed training needs both robot originals and web images')
        if web_variants.keys() - web:
            raise ValueError('Every web variant must point to a train/web original in the manifest')
        if web_per_epoch is not None and not 1 <= web_per_epoch <= len(web):
            raise ValueError(f'Choose between 1 and {len(web)} web originals per epoch')

        rng = random.Random(seed)
        self.groups = []
        for _, images in sorted(groups.items()):
            shuffled = sorted(images)
            rng.shuffle(shuffled)
            self.groups.append(shuffled)
        self.web = sorted(web)
        self.web_count = len(self.web) if web_per_epoch is None else web_per_epoch
        if self.web_count < len(self.web):
            random.Random(seed).shuffle(self.web)
        self.web_variants = {image: sorted(variants) for image, variants in web_variants.items()}
        staggered = sorted(self.web_variants)
        random.Random(seed).shuffle(staggered)
        self.web_offsets = {image: index for index, image in enumerate(staggered)}
        self.paths = paths
        self.robot_per_source = robot_per_source
        self.seed = seed
        self.robot_count = sum(min(len(group), robot_per_source) for group in self.groups)

    def __len__(self):
        return self.robot_count + self.web_count

    def web_for_epoch(self, epoch):
        start = (epoch * self.web_count) % len(self.web)
        return [self.web[(start + offset) % len(self.web)] for offset in range(self.web_count)]

    def images_for_epoch(self, epoch):
        images = []
        for original in self.web_for_epoch(epoch):
            offset = self.web_offsets.get(original)
            if offset is not None and (epoch + offset) % 2:
                variants = self.web_variants[original]
                images.append(variants[(epoch // 2 + offset) % len(variants)])
            else:
                images.append(original)
        for group in self.groups:
            take = min(len(group), self.robot_per_source)
            start = (epoch * take) % len(group)
            images.extend(group[(start + offset) % len(group)] for offset in range(take))
        random.Random(self.seed + epoch).shuffle(images)
        return images


class DoorEpochSampler(Sampler):
    def __init__(self, plan, image_files):
        self.index = {Path(name).resolve(): i for i, name in enumerate(image_files)}
        missing = plan.paths - self.index.keys()
        extra = self.index.keys() - plan.paths
        if missing or extra or len(self.index) != len(image_files):
            raise ValueError(f'Train loader and manifest disagree: {len(missing)} missing, {len(extra)} extra')
        self.plan = plan
        self.epoch = 0

    def set_epoch(self, epoch):
        self.epoch = epoch

    def __iter__(self):
        return iter(self.index[path] for path in self.plan.images_for_epoch(self.epoch))

    def __len__(self):
        return len(self.plan)


class BalancedDoorTrainer(DetectionTrainer):
    def __init__(self, plan, overrides):
        self.sampling_plan = plan
        super().__init__(overrides=overrides)
        self.add_callback('on_train_epoch_start', self.begin_balanced_epoch)

    def get_dataloader(self, dataset_path, batch_size=16, rank=-1, mode='train'):
        if mode != 'train':
            return super().get_dataloader(dataset_path, batch_size, rank, mode)
        if rank != -1:
            raise ValueError('Use one GPU or CPU for balanced sampling')
        dataset = self.build_dataset(dataset_path, mode, batch_size)
        sampler = DoorEpochSampler(self.sampling_plan, dataset.im_files)
        # A finite loader starts each epoch with the new sampler state, including when using workers.
        return DataLoader(
            dataset, batch_size=min(batch_size, len(sampler)), sampler=sampler,
            num_workers=self.args.workers, pin_memory=self.device.type == 'cuda',
            collate_fn=dataset.collate_fn, worker_init_fn=seed_worker,
            generator=torch.Generator().manual_seed(self.args.seed),
        )

    def begin_balanced_epoch(self, trainer):
        self.train_loader.sampler.set_epoch(trainer.epoch)
        plan = self.sampling_plan
        LOGGER.info(
            f'Epoch {trainer.epoch + 1} balanced input: '
            f'{plan.robot_count} robot images from {len(plan.groups)} originals + {plan.web_count} web images'
        )
        if plan.web_offsets:
            count = sum(
                (trainer.epoch + plan.web_offsets[image]) % 2
                for image in plan.web_for_epoch(trainer.epoch)
                if image in plan.web_offsets
            )
            LOGGER.info(f'Epoch {trainer.epoch + 1} web variants: {count} augmented + {plan.web_count - count} originals')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=DEFAULT_DATA)
    parser.add_argument('--model', type=Path, default=DEFAULT_MODEL)
    parser.add_argument('--robot-per-source', type=int, choices=(1, 2), default=1)
    parser.add_argument('--web-per-epoch', type=int, help='Rotate this many web originals per epoch (default: all)')
    parser.add_argument('--epochs', type=int, default=100)
    parser.add_argument('--patience', type=int, default=100,
                        help='Stop after this many epochs without validation improvement (0 disables)')
    parser.add_argument('--batch', type=int, default=4)
    parser.add_argument('--imgsz', type=int, default=640)
    parser.add_argument('--device', default='0' if torch.cuda.is_available() else 'cpu')
    parser.add_argument('--workers', type=int, default=0)
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--lr0', type=float, default=.001, help='Initial AdamW learning rate')
    parser.add_argument('--warmup-epochs', type=float, default=3., help='Set to 0 to disable warmup')
    parser.add_argument('--project', type=Path, default=ROOT / 'runs/door_balanced_training')
    parser.add_argument('--name', default='door_balanced')
    parser.add_argument('--plan-only', action='store_true', help='Print sample counts without training')
    args = parser.parse_args()
    data = args.data.resolve()
    if not data.is_file():
        parser.error(f'Dataset configuration does not exist: {data}')
    if not math.isfinite(args.lr0) or args.lr0 <= 0:
        parser.error('Use a positive finite learning rate')
    if not math.isfinite(args.warmup_epochs) or args.warmup_epochs < 0:
        parser.error('Use zero or more finite warmup epochs')
    try:
        plan = DoorSamplingPlan(data.with_name('manifest.jsonl'), args.robot_per_source, args.seed, args.web_per_epoch)
    except ValueError as exc:
        parser.error(str(exc))
    sampler_info = {'robot_originals': len(plan.groups), 'robot_per_epoch': plan.robot_count,
                    'web_per_epoch': plan.web_count, 'total_per_epoch': len(plan)}
    if plan.web_count < len(plan.web):
        sampler_info['web_originals_available'] = len(plan.web)
    if plan.web_variants:
        sampler_info['web_variants_available'] = sum(map(len, plan.web_variants.values()))
    print(json.dumps(sampler_info, indent=2))
    if args.plan_only:
        return
    if not args.model.is_file():
        parser.error(f'Local checkpoint does not exist: {args.model}')
    if min(args.epochs, args.batch, args.imgsz) < 1 or args.workers < 0:
        parser.error('Use positive epochs, batch and imgsz, and zero or more workers')
    if args.patience < 0:
        parser.error('Use zero or more epochs for patience')
    if args.device != 'cpu' and not args.device.isdecimal():
        parser.error('Choose cpu or a single CUDA device index')
    if args.device.isdecimal() and int(args.device) >= torch.cuda.device_count():
        parser.error('CUDA device unavailable in this Python environment')

    trainer = BalancedDoorTrainer(
        plan,
        {
            'model': str(args.model.resolve()), 'data': str(data), 'epochs': args.epochs, 'patience': args.patience,
            'batch': args.batch, 'imgsz': args.imgsz, 'workers': args.workers, 'device': args.device, 'seed': args.seed,
            'project': str(args.project.resolve()), 'name': args.name,
            'optimizer': 'AdamW', 'lr0': args.lr0, 'warmup_epochs': args.warmup_epochs, 'amp': False,
            # Multi-image transforms choose extra images directly from the dataset, outside the sampler.
            'rect': False, 'mosaic': 0., 'mixup': 0., 'copy_paste': 0., 'cutmix': 0., 'close_mosaic': 0,
        },
    )
    trainer.train()


if __name__ == '__main__':
    main()
