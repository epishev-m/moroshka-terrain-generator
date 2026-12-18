"""Single floor socket trial. X=0 is the mating face, Z=0 the print bed."""
import json
from pathlib import Path

import cadquery as cq

from geometry import export

ROOT = Path(__file__).resolve().parent


def socket_tool(profile, size):
    depth, width, height = size
    side = profile["depth_half_width_mm"]
    bottom = profile["bottom_mm"]
    opening = profile["height_mm"]
    if not (0 < bottom < bottom + opening < height and side[0][0] == 0
            and all(0 <= x < depth and 0 < y < width / 2 for x, y in side)):
        raise ValueError("Socket must stay inside the coupon except at X=0")
    # Extend the mouth through the mating face for a clean Boolean cut.
    half = [(-1, side[0][1]), *side]
    outline = half + [(x, -y) for x, y in reversed(half)]
    return cq.Workplane("XY", origin=(0, 0, bottom)).polyline(outline).close().extrude(opening).val()


def coupon(profile):
    depth, width, height = profile["size_mm"]
    tool = socket_tool(profile, profile["size_mm"])
    body = cq.Workplane("XY").box(depth, width, height, centered=(False, True, False))
    return body.cut(tool).val()


if __name__ == "__main__":
    name = "sf_floor_coupon_v1"
    profile = json.loads((ROOT / "profiles" / f"{name}.json").read_text(encoding="utf-8"))
    folder = ROOT / "out" / "coupons" / name
    folder.mkdir(parents=True, exist_ok=True)
    qa = export(coupon(profile), folder / "coupon")
    qa["fit"] = "unverified"
    (folder / "qa.json").write_text(json.dumps(qa, indent=2), encoding="utf-8")
    print(qa)
