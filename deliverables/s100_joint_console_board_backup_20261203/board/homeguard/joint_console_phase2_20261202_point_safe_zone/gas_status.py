"""Share the console's live gas readings with the local voice process."""

import json
from math import isfinite
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from time import monotonic
from unicodedata import normalize


SNAPSHOT = Path(f'/run/user/{os.getuid()}/s100-gas-telemetry.json')
MAX_AGE = 1.5
SENSOR = r'mq[-‐‑–—]?[27二两七]'
GAS_QUERY = re.compile(
    r'(?:请问|请|帮我)?(?:查询|查一下|查|查看|播报|告诉我)?'
    r'(?:现在|当前|目前)?(?:小车的?)?'
    rf'(?:(?P<sensors>{SENSOR}(?:(?:和|与|跟|及|以及|,|、){SENSOR})?)(?:的)?(?:传感器)?|(?:气体)?传感器)'
    r'(?:的)?(?:参考)?浓度(?:分别|各自|各)?(?:是?多少|是多少ppm)?(?:呀|啊|呢|吗)?'
)


def gas_request(prompt):
    text = re.sub(r'\s+', '', normalize('NFKC', prompt).lower()).strip('。!?,，')
    match = GAS_QUERY.fullmatch(text)
    if match is None:
        return ()
    if match['sensors'] is None:
        return ('mq2', 'mq7')
    keys = ('mq2' if word[-1] in '2二两' else 'mq7' for word in re.findall(SENSOR, match['sensors']))
    return tuple(dict.fromkeys(keys))


def publish_snapshot(status, now):
    reading = status.reading
    mq7 = status.mq7
    data = {
        'captured': now,
        'mq2': {'ppm': reading.propane_ppm, 'below_range': reading.propane_below_range} if reading else None,
        'mq7': {'ppm': mq7.reference_ppm} if mq7.mv is not None else None,
    }
    temporary = None
    try:
        with NamedTemporaryFile(mode='w', encoding='utf-8', dir=SNAPSHOT.parent,
                                prefix='.s100-gas-', delete=False) as output:
            temporary = Path(output.name)
            json.dump(data, output, allow_nan=False)
        temporary.replace(SNAPSHOT)
    except OSError:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def read_snapshot():
    try:
        data = json.loads(SNAPSHOT.read_text(encoding='utf-8'))
        captured = data['captured']
        if type(captured) in (int, float) and isfinite(captured) and 0 <= monotonic() - captured <= MAX_AGE:
            return data
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        pass
    return None


def gas_reply(sensors):
    data = read_snapshot()
    if data is None:
        return '暂未收到最新的气体传感器数据，请确认联合控制台正在采集。'
    answers = []
    for key in sensors:
        name = key.upper()
        record = data.get(key)
        if not isinstance(record, dict):
            answers.append(f'{name}暂无有效读数')
        elif key == 'mq2' and record.get('below_range') is True:
            answers.append('MQ2浓度低于300 PPM')
        elif type(ppm := record.get('ppm')) is int and 0 <= ppm <= 99_999:
            answers.append(f'{name}浓度为{ppm} PPM')
        else:
            answers.append(f'{name}暂无浓度读数')
    return '，'.join(answers) + '。'
