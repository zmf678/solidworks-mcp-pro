"""Signed rotations in a shared assembly frame. No COM objects here."""

import math

from .errors import SolidWorksError


def vector(x):
    if (
        not isinstance(x, (list, tuple))
        or len(x) != 3
        or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in x)
    ):
        raise SolidWorksError("Give a finite 3-vector.")
    return list(x)


def rotation_delta(a, b, axis):
    """Skew part and trace of B A^T. Arrays store the columns of A and B."""
    r = [[sum(b[3 * k + i] * a[3 * k + j] for k in range(3)) for j in range(3)] for i in range(3)]
    s = [(r[2][1] - r[1][2]) / 2, (r[0][2] - r[2][0]) / 2, (r[1][0] - r[0][1]) / 2]
    c = (sum(r[i][i] for i in range(3)) - 1) / 2
    angle = math.degrees(math.atan2(sum(x * y for x, y in zip(s, axis)), c))
    drift = math.dist(axis, [sum(row[j] * axis[j] for j in range(3)) for row in r])
    return angle, math.degrees(2 * math.asin(min(1.0, drift / 2)))


def on_axis(pose, point):
    return [pose[i + 9] * 1000 + sum(pose[3 * j + i] * point[j] for j in range(3)) for i in range(3)]


def different(before, after):
    return any(abs(a - b) > 1e-9 for a, b in zip(before[:12], after[:12]))


class MotionAudit:
    """One tracker per named component, with optional ratio to the driving dimension."""

    def __init__(self, start, watch, must_move, must_stay, unit, angle_tol, center_tol):
        self.start = self.last = start
        self.total = 0.0
        self.spec = {}
        self.angles = {}
        self.must = set(must_move or [])
        self.fixed = set(must_stay or [])
        self.at = angle_tol
        self.ct = center_tol
        if not all(math.isfinite(t) and t >= 0 for t in (angle_tol, center_tol)):
            raise SolidWorksError("Invalid motion tolerance.")
        if self.must & self.fixed:
            raise SolidWorksError("A component cannot be both fixed and required to move.")
        if watch and unit != "deg":
            raise SolidWorksError("Use watch with an angle dimension.")
        for row in watch or []:
            if (
                not isinstance(row, dict)
                or not row.get("component")
                or set(row) - {"component", "axis", "point_mm", "ratio"}
            ):
                raise SolidWorksError("watch expects {component, axis?, point_mm?, ratio?}.")
            key = row["component"]
            axis = vector(row.get("axis", [0, 0, 1]))
            length = math.hypot(*axis)
            ratio = row.get("ratio")
            if key in self.spec or not length or (ratio is not None and not math.isfinite(ratio)):
                raise SolidWorksError(f"Invalid observation for {key}.")
            self.spec[key] = ([x / length for x in axis], vector(row.get("point_mm", [0, 0, 0])), ratio)
            self.angles[key] = 0.0
        unknown = (set(self.spec) | self.must | self.fixed) - start.keys()
        if unknown:
            raise SolidWorksError(f"Unknown motion components: {sorted(unknown)}.")
        self.enabled = bool(self.spec or self.must or self.fixed)
        self.ratio_checked = any(ratio is not None for _, _, ratio in self.spec.values())

    def step(self, now, increment):
        self.total += increment
        problems = []
        observations = []
        moved = {n for n in now if different(self.last[n], now[n])}
        for name in sorted(self.fixed):
            if different(self.start[name], now[name]):
                problems.append(f"{name}: fixed component moved")
        if abs(increment) > 1e-8:
            problems.extend(f"{n}: no movement" for n in sorted(self.must - moved))
        for name, (axis, point, ratio) in self.spec.items():
            delta, tilt = rotation_delta(self.last[name], now[name], axis)
            self.angles[name] += delta
            drift = math.dist(on_axis(self.start[name], point), on_axis(now[name], point))
            if drift > self.ct or tilt > self.at:
                problems.append(f"{name}: axis moved")
            result = dict(
                component=name, delta_deg=delta, angle_deg=self.angles[name], tilt_deg=tilt, center_drift_mm=drift
            )
            if ratio is not None:
                expected = self.total * ratio
                error = self.angles[name] - expected
                result.update(
                    expected_deg=expected,
                    error_deg=error,
                    observed_ratio=self.angles[name] / self.total if abs(self.total) > 1e-9 else None,
                )
                if abs(increment * ratio) >= 180 - 1e-8:
                    problems.append(f"{name}: ambiguous step, sample more often")
                elif abs(error) > self.at:
                    problems.append(f"{name}: ratio or direction mismatch")
            observations.append(result)
        self.last = now
        return observations, problems
