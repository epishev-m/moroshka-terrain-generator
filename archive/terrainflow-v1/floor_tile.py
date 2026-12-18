"""Flat square floor with identical measured socket positions on each edge."""
import argparse
import json
import math

import cadquery as cq

from floor_coupon import ROOT, socket_tool
from geometry import export


def tile(profile, socket):
    length, width, height = profile["size_mm"]
    centers = profile["edge_centers_mm"]
    if length != width or not centers:
        raise ValueError("Expected a square tile with socket positions")
    tool = socket_tool(socket, profile["size_mm"])
    body = cq.Workplane("XY").box(length, width, height, centered=False).val()
    tools = []
    for angle in (0, 90, 180, 270):
        rotated = tool.rotate((0, 0, 0), (0, 0, 1), angle)
        for u in centers:
            x, y = {0: (0, u), 90: (u, 0), 180: (length, u), 270: (u, width)}[angle]
            tools.append(rotated.translate((x, y, 0)))
    result = body.cut(*tools)
    # Each opening must remove its full internal volume, including at corners.
    removed = body.intersect(tool.translate((0, width / 2, 0))).Volume()
    if removed <= 0 or not math.isclose(body.Volume() - result.Volume(),
                                        removed * len(tools), abs_tol=1e-6):
        raise ValueError("Sockets overlap or extend past an edge")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", choices=["sf_floor_flat_3x3_v1", "sf_floor_flat_3x3_v2"],
                        default="sf_floor_flat_3x3_v1")
    name = parser.parse_args().base

    def load(stem):
        return json.loads((ROOT / "profiles" / f"{stem}.json").read_text(encoding="utf-8"))

    profile, socket = load(name), load("sf_floor_coupon_v1")
    folder = ROOT / "out" / "floors" / name
    folder.mkdir(parents=True, exist_ok=True)
    qa = export(tile(profile, socket), folder / "tile")
    qa.update(fit="unverified", sockets=4 * len(profile["edge_centers_mm"]))
    height = profile["size_mm"][2]
    qa["roof_mm"] = round(height - socket["bottom_mm"] - socket["height_mm"], 4)
    qa["relief_allowance_mm"] = profile.get("relief_allowance_mm", 0)
    (folder / "qa.json").write_text(json.dumps(qa, indent=2), encoding="utf-8")
    print(qa)
