"""Generate the one-beacon accuracy report from independent synthetic placements.

Run from the src/ folder:
    python3 -m vision.apps.beaconEvaluationApp
It renders every scene of the beacon simulator, maps it as the beacon would and prints the table
of errors by zone (near, middle, far). The truth is used only here, never by the mapper.
"""

import math

import numpy as np

from vision.fusion.beaconMap import BeaconMapper
from vision.geometry.beaconTable import loadProfile
from vision.simulation.beaconScenes import BeaconSimulator


# near, middle or far: horizontal distance from the beacon. position is in the internal frame,
# whose y is the opposite of the displayed one, so y is added.
def distanceZone(x: float, y: float, position: list, limits: list) -> str:
    distance: float = math.hypot(x - position[0], y + position[1])
    return "near" if distance < limits[0] else "middle" if distance < limits[1] else "far"


# Renders every scene, maps it as the beacon would, and prints the table of errors by zone.
def main() -> None:
    # 1. Simulator, mapper, settings of the report and an empty row per zone
    layout: dict = loadProfile("layout")
    simulator: BeaconSimulator = BeaconSimulator(layout)
    mapper: BeaconMapper = BeaconMapper(simulator.calibration, layout)
    settings: dict = loadProfile("evaluation")
    radius: float = settings["matchRadiusMm"]
    limits: list = settings["zoneLimitsMm"]
    position: list = simulator.setup["cameraPosition"]
    rows: dict[str, dict] = {zone: {"truth": 0,
                                    "xy": [],
                                    "range": [],
                                    "angle": [],
                                    "exact": 0,
                                    "uncertain": 0,
                                    "wrong": 0,
                                    "miss": 0,
                                    "duplicate": 0,
                                    "extra": 0}
                             for zone in ("near", "middle", "far")}

    for timestamp, (name, truth) in enumerate(simulator.scenes.items()):
        # 2. Map the scene. "Lost references" only checks that the beacon withholds its position
        observation = mapper.observe(simulator.render(name), "B1", timestamp)
        if name == "Lost references":
            print(f"Calibration dropout: {'withheld' if observation.pose is None else 'FAILED'}")
            continue
        piles = observation.piles

        # 3. Pair piles with the truth one to one, closest first, within matchRadiusMm, and add up
        #    the errors of each pair
        pairs = sorted((math.hypot(pile.x - target.x, pile.y - target.y), i, j)
                       for i, target in enumerate(truth)
                       for j, pile in enumerate(piles))
        matchedTruth: set[int] = set()
        matchedPiles: set[int] = set()
        for error, i, j in pairs:
            if i in matchedTruth or j in matchedPiles or error > radius:
                continue

            # Errors of the pair, in the zone of the truth. The yaw of a stone is a line, not an
            # arrow, so the angle error is folded into 0 to 90. A lower bound is wrong only if it
            # is above the truth; an exact count must match it. "range" compares the distances to
            # the corner (0, 0) of the table, not to the beacon
            target, pile = truth[i], piles[j]
            row = rows[distanceZone(target.x, target.y, position, limits)]
            row["xy"].append(error)
            row["range"].append(abs(math.hypot(pile.x, pile.y) - math.hypot(target.x, target.y)))
            row["angle"].append(abs((pile.yaw - target.yaw + 90) % 180 - 90))
            if pile.count > target.count or (pile.exact and pile.count != target.count):
                row["wrong"] += 1
            else:
                row["exact" if pile.exact else "uncertain"] += 1
            matchedTruth.add(i)
            matchedPiles.add(j)

        # 4. Piles of the truth not found, and found piles without a truth. A found pile near a
        #    truth already paired is a duplicate; anywhere else it is an extra
        for i, target in enumerate(truth):
            row = rows[distanceZone(target.x, target.y, position, limits)]
            row["truth"] += 1
            row["miss"] += int(i not in matchedTruth)
        for j, pile in enumerate(piles):
            if j not in matchedPiles:
                duplicate = any(math.hypot(pile.x - truth[i].x, pile.y - truth[i].y) <= radius
                                for i in matchedTruth)
                zone: str = distanceZone(pile.x, pile.y, position, limits)
                rows[zone]["duplicate" if duplicate else "extra"] += 1

    # 5. The table: median / 95th percentile of each error, then the counts
    print("Zone | Truth | XY mm | Range mm | Yaw deg | "
          "Exact | Uncertain | Wrong | Miss | Duplicate | Extra")
    for zone, row in rows.items():
        stats: list[str] = []
        for key in ("xy", "range", "angle"):
            if not row[key]:
                stats.append("—")
                continue
            median, percentile95 = np.percentile(row[key], [50, 95])
            stats.append(f"{median:.2f} / {percentile95:.2f}")
        counts = [row[key] for key in ("exact", "uncertain", "wrong", "miss", "duplicate", "extra")]
        print(" | ".join(map(str, [zone, row["truth"], *stats, *counts])))


if __name__ == "__main__":
    main()
