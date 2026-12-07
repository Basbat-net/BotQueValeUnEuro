"""Generate the one-beacon accuracy report from independent synthetic placements."""

import math

import numpy as np

from vision.fusion.beaconMap import BeaconMapper, Pile
from vision.geometry.beaconTable import loadProfile
from vision.simulation.beaconScenes import BeaconSimulator, Placement


def distanceZone(x: float, y: float, position: list, limits: list) -> str:
    """near, middle or far: horizontal distance from the beacon (position is in the internal frame)."""
    distance: float = math.hypot(x - position[0], y + position[1])
    return "near" if distance < limits[0] else "middle" if distance < limits[1] else "far"


def compare(truth: list[Placement], piles: list[Pile], position: list, rows: dict) -> None:
    """Pairs detections with the truth one to one, closest first, and adds the errors to each zone."""
    settings: dict = loadProfile("evaluation")
    radius: float = settings["matchRadiusMm"]
    limits: list = settings["zoneLimitsMm"]
    pairs = sorted(
        (math.hypot(pile.x - target.x, pile.y - target.y), i, j)
        for i, target in enumerate(truth)
        for j, pile in enumerate(piles)
    )
    matchedTruth, matchedPiles = set(), set()
    for error, i, j in pairs:
        if i in matchedTruth or j in matchedPiles or error > radius:
            continue
        target, pile = truth[i], piles[j]
        row = rows[distanceZone(target.x, target.y, position, limits)]
        row["xy"].append(error)
        row["range"].append(abs(math.hypot(pile.x, pile.y) - math.hypot(target.x, target.y)))
        row["angle"].append(abs((pile.yaw - target.yaw + 90) % 180 - 90))
        # A lower bound is wrong only if it is above the truth; an exact count must match it
        if pile.count > target.count or (pile.exact and pile.count != target.count):
            row["wrong"] += 1
        else:
            row["exact" if pile.exact else "uncertain"] += 1
        matchedTruth.add(i)
        matchedPiles.add(j)
    for i, target in enumerate(truth):
        row = rows[distanceZone(target.x, target.y, position, limits)]
        row["truth"] += 1
        row["miss"] += int(i not in matchedTruth)
    for j, pile in enumerate(piles):
        if j not in matchedPiles:
            duplicate = any(math.hypot(pile.x - truth[i].x, pile.y - truth[i].y) <= radius for i in matchedTruth)
            rows[distanceZone(pile.x, pile.y, position, limits)]["duplicate" if duplicate else "extra"] += 1


def evaluate() -> None:
    """Renders every scene, maps it as the beacon would, and prints the table of errors by zone."""
    layout = loadProfile("layout")
    simulator = BeaconSimulator(layout)
    mapper = BeaconMapper(simulator.calibration, layout)
    rows = {
        zone: {
            "truth": 0,
            "xy": [],
            "range": [],
            "angle": [],
            "exact": 0,
            "uncertain": 0,
            "wrong": 0,
            "miss": 0,
            "duplicate": 0,
            "extra": 0,
        }
        for zone in ("near", "middle", "far")
    }
    for timestamp, (name, truth) in enumerate(simulator.scenes.items()):
        observation = mapper.observe(simulator.render(name), "B1", timestamp)
        if name == "Lost references":
            print(f"Calibration dropout: {'withheld' if observation.pose is None else 'FAILED'}")
            continue
        compare(truth, observation.piles, simulator.setup["cameraPosition"], rows)
    print("Zone | Truth | XY mm | Range mm | Yaw deg | Exact | Uncertain | Wrong | Miss | Duplicate | Extra")
    for zone, row in rows.items():
        stats = [
            " / ".join(f"{n:.2f}" for n in np.percentile(row[key], [50, 95])) if row[key] else "—"
            for key in ("xy", "range", "angle")
        ]
        counts = [row[key] for key in ("exact", "uncertain", "wrong", "miss", "duplicate", "extra")]
        print(" | ".join(map(str, [zone, row["truth"], *stats, *counts])))


if __name__ == "__main__":
    evaluate()
