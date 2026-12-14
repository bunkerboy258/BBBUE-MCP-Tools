import math


def anchor_frames(rows, boundaries=()):
    """/** @param rows\t各通道关键帧时间 @param boundaries\t额外保护帧 @return\t保留小数帧的全部锚点 */"""
    values = [float(value) for channel in rows for value in channel] + list(boundaries)
    if any(not math.isfinite(value) for value in values):
        raise ValueError('SMOOTH_NONFINITE_ANCHOR')
    return sorted(set(values))


def motion_metrics(points, rotations, fps, display_fps):
    """/** @param points\t位置采样 @param rotations\t四元数采样 @param fps\t采样率 @param display_fps\t显示帧率 @return\t平移与转动的速度及加速度 */"""
    if len(points) < 3 or len(rotations) != len(points) or fps <= 0 or display_fps <= 0:
        raise ValueError('SMOOTH_INSUFFICIENT_SAMPLES')
    steps = [tuple(b - a for a, b in zip(left, right)) for left, right in zip(points, points[1:])]
    speeds = [math.sqrt(sum(value * value for value in step)) * fps for step in steps]
    accelerations = [math.sqrt(sum((b - a) ** 2 for a, b in zip(left, right))) * fps ** 2
                     for left, right in zip(steps, steps[1:])]
    angular_steps = []
    for left, right in zip(rotations, rotations[1:]):
        dot = sum(a * b for a, b in zip(left, right))
        sign = 1.0 if dot >= 0 else -1.0
        x, y, z, w = left
        a, b, c, d = [value * sign for value in right]
        vector = (w * a - x * d - y * c + z * b,
                  w * b + x * c - y * d - z * a,
                  w * c - x * b + y * a - z * d)
        scalar = w * d + x * a + y * b + z * c
        length = math.sqrt(sum(value * value for value in vector))
        factor = 0.0
        if length > 1e-12:
            factor = math.degrees(2 * math.atan2(length, max(0.0, scalar))) / length
        angular_steps.append(tuple(value * factor for value in vector))
    angular_accelerations = [math.sqrt(sum((b - a) ** 2 for a, b in zip(left, right))) * fps ** 2
                             for left, right in zip(angular_steps, angular_steps[1:])]
    return {
        'peak_speed_cm_s': max(speeds),
        'peak_acceleration_cm_s2': max(accelerations),
        'peak_acceleration_display_frame': (accelerations.index(max(accelerations)) + 1) * display_fps / fps,
        'rms_acceleration_cm_s2': math.sqrt(sum(value ** 2 for value in accelerations) / len(accelerations)),
        'peak_angular_acceleration_deg_s2': max(angular_accelerations),
        'rms_angular_acceleration_deg_s2': math.sqrt(sum(value ** 2 for value in angular_accelerations) / len(angular_accelerations)),
    }


def quality_failures(before, after):
    """/** @param before\t原轨迹指标 @param after\t候选轨迹指标 @return\t明显恶化或非有限结果的拒绝原因 */"""
    failures = []
    for bone, metrics in before.items():
        for name in ('peak_acceleration_cm_s2', 'rms_acceleration_cm_s2',
                     'peak_angular_acceleration_deg_s2', 'rms_angular_acceleration_deg_s2'):
            original = metrics[name]
            candidate = after[bone][name]
            tolerance = 0.05 if name.startswith('rms_') else 0.20
            floor = 10.0
            if not math.isfinite(candidate) or candidate > original * (1 + tolerance) + floor:
                failures.append({'bone': bone, 'metric': name, 'before': original, 'after': candidate})
    return failures
