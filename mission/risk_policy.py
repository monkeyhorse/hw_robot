"""Hardware-independent response policy applied to recorded observations."""
from perception.base import DetectionResult


def halt_reason(target_type: str, result: DetectionResult | None) -> str | None:
    if result is None or target_type not in ('gas','smoke'):
        return None
    if result.state == 'ABNORMAL':
        return '环境风险报警，停止后续巡检并等待人工确认'
    if result.state == 'UNCERTAIN':
        return '环境风险观测无法确认，停止后续巡检；不能把失联或干扰当作正常'
    return None
