"""Geometry for standard unshifted helical gears and schematic rolling bearings (mm)."""

import math

from .errors import SolidWorksError


def gear_plan(
    teeth,
    module_mm,
    helix_deg,
    hand,
    width_mm,
    bore_mm=0.0,
    pressure_deg=20.0,
    phase_deg=0.0,
    allowance_mm=0.0,
    sections=7,
    mate_teeth=None,
    center_distance_mm=None,
):
    if not all(
        math.isfinite(x) for x in (module_mm, width_mm, bore_mm, helix_deg, pressure_deg, phase_deg, allowance_mm)
    ):
        raise SolidWorksError("Non-finite gear dimension.")
    if not (
        type(teeth) is int
        and 12 <= teeth <= 600
        and 0 < helix_deg < 60
        and 0 < pressure_deg < 45
        and 3 <= sections <= 65
        and hand in ("left", "right")
        and module_mm > 0
        and width_mm > 0
        and 0 <= allowance_mm < module_mm * math.pi / 4
    ):
        raise SolidWorksError(
            "Check gear dimensions, teeth (12..600), helix (0..60), hand, flank allowance and sections (3..65)."
        )
    beta = math.radians(helix_deg)
    pitch = module_mm * teeth / (2 * math.cos(beta))
    root = pitch - 1.25 * module_mm
    tip = pitch + module_mm
    if not 0 <= bore_mm < 2 * (root - 0.2 * module_mm):
        raise SolidWorksError("Bore leaves no rim.")
    at = math.atan(math.tan(math.radians(pressure_deg)) / math.cos(beta))
    base = pitch * math.cos(at)
    if (mate_teeth is None) != (center_distance_mm is None):
        raise SolidWorksError("Provide mate_teeth and center_distance_mm together.")
    if mate_teeth is not None:
        center = pitch * (1 + mate_teeth / teeth)
        if mate_teeth < 1 or not math.isclose(center, center_distance_mm, abs_tol=0.01):
            raise SolidWorksError(f"Expected a {center:g} mm centre distance.")
    start = max(root - 0.2 * module_mm, base + 0.0005 * module_mm)
    t0 = math.sqrt((start / base) ** 2 - 1)
    t1 = math.sqrt((tip / base) ** 2 - 1)
    half = math.pi / (2 * teeth) + math.tan(at) - at - allowance_mm / pitch
    if half - t1 + math.atan(t1) <= 0 or half - t0 + math.atan(t0) >= math.pi / teeth:
        raise SolidWorksError("Pointed or overlapping tooth profiles.")
    twist = math.tan(beta) / pitch * (1 if hand == "right" else -1)
    if abs(twist * width_mm) / (sections - 1) > 0.35:
        raise SolidWorksError("Increase sections to resolve twist.")

    def point(t, theta, side):
        radius = base * math.hypot(1, t)
        angle = theta + side * (half - t + math.atan(t))
        return [radius * math.cos(angle), radius * math.sin(angle)]

    def foot(pt):
        return [(root - 0.2 * module_mm) * x / start for x in pt]

    layers = []
    ts = [t0 + (t1 - t0) * i / 12 for i in range(13)]
    for k in range(sections):
        y = width_mm * (k / (sections - 1) - 0.5)
        theta = math.radians(phase_deg) + y * twist
        left = [point(t, theta, -1) for t in ts]
        right = [point(t, theta, 1) for t in reversed(ts)]
        extend = start > root - 0.2 * module_mm + 1e-8
        profile = ([foot(left[0])] if extend else []) + [
            left[0],
            {"spline": left[1:]},
            {"center": [0, 0], "arc": right[0], "ccw": True},
            {"spline": right[1:]},
        ]
        # loft_sketches picks the first line/arc. Start at the root chord even
        # when the involute reaches the root without a radial extension.
        profile.insert(0, foot(right[-1]) if extend else right[-1])
        layers.append((y, profile))
    # Integrate transverse involute thickness over the portion outside the root.
    area = 0.0
    for j in range(512):
        r = root + (tip - root) * (j + 0.5) / 512
        t = math.sqrt(max(0.0, (r / base) ** 2 - 1))
        area += 2 * r * (half - t + math.atan(t)) * (tip - root) / 512
    return dict(
        pitch_diameter_mm=2 * pitch,
        root_diameter_mm=2 * root,
        tip_diameter_mm=2 * tip,
        twist_deg=math.degrees(twist * width_mm),
        tooth_volume_mm3=area * width_mm,
        layers=layers,
    )


def rectangle(x, y, u, v):
    return [[x, y], [u, y], [u, v], [x, v]]


def bearing_plan(model):
    # AC outer envelopes, schematic race and cage dimensions.
    types = {"7206AC": (15, 31, 8, 5.15, 12, 0.56), "7208AC": (20, 40, 9, 6.25, 14, 0.38)}
    if model not in types:
        raise SolidWorksError("Supported bearings: 7206AC, 7208AC.")
    r, R, h, rr, count, post = types[model]
    p = (r + R) / 2

    def race(angle):
        a = math.radians(angle)
        return [p + (rr + 0.03) * math.sin(a), (rr + 0.03) * math.cos(a)]

    rings = []
    for s in (1, -1):
        d = R if s == 1 else r
        a, b = (race(43), race(123)) if s == 1 else (race(303), race(223))
        rings.append(
            [
                [d - s * 0.85, -h],
                [d, -h + 0.85],
                [d, h - 0.85],
                [d - s * 0.85, h],
                [a[0], h],
                a,
                {"center": [p, 0], "arc": b, "ccw": s < 0},
                [b[0], -h],
            ]
        )
    cage = [rectangle(p - 1, rr + 0.12, p + 1, rr + 1.05), rectangle(p - 1, -rr - 1.05, p + 1, -rr - 0.12)]
    posts = []
    balls = []

    def ray(t, angle):
        return [t * math.cos(angle), t * math.sin(angle)]

    for i in range(count):
        a = 2 * math.pi * i / count
        posts.append({"circle": [*ray(p, a + math.pi / count), post]})
        balls.append(
            (
                [ray(p - rr, a), {"center": ray(p, a), "arc": ray(p + rr, a), "ccw": True}],
                [ray(p - rr - 1, a), ray(p + rr + 1, a)],
            )
        )
    return dict(rings=rings, cage=cage, posts=posts, balls=balls, rr=rr, envelope=[R * 2, h * 2, R * 2], bore_mm=2 * r)


# diameter: across flats, head height, nut height, washer ID / OD / thickness
SIZES = {
    6: (10, 4, 5, 6.4, 12, 1.6),
    8: (13, 5.3, 6.5, 8.4, 16, 1.6),
    10: (16, 6.5, 8, 10.5, 20, 2),
    12: (18, 7.5, 10, 13, 24, 2.5),
    16: (24, 10, 13, 17, 30, 3),
    20: (30, 12.5, 16, 21, 37, 3),
}


def hardware(kind, size, length):
    if not math.isfinite(length):
        raise SolidWorksError("Length must be finite.")
    if kind == "bearing":
        return bearing_plan(size)
    if kind == "key":
        if size not in ("8x7", "10x8", "14x9"):
            raise SolidWorksError("Key size must be 8x7, 10x8 or 14x9.")
        w, h = map(int, size.split("x"))
        if length <= w:
            raise SolidWorksError("Key length must exceed width.")
        return dict(w=w, h=h, k=(length - w) / 2)
    if kind not in ("bolt", "nut", "washer") or size not in {f"M{d}" for d in SIZES}:
        raise SolidWorksError("Use bolt, nut or washer with M6/8/10/12/16/20.")
    d = int(size[1:])
    w, h, nut, inside, outside, t = SIZES[d]
    if kind == "bolt" and length < d:
        raise SolidWorksError("Provide a shank length at least equal to the diameter.")
    profile = [[w / math.sqrt(3) * f(i * math.pi / 3 + math.pi / 6) for f in (math.cos, math.sin)] for i in range(6)]
    return dict(hex=profile, head=h, nut=nut, r=d / 2, washer=[inside / 2, outside / 2, t])
