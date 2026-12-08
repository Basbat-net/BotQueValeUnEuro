"""Smooths the stones for the 3D twin of the dashboard, so the boxes glide instead of trembling.

Only for drawing: the robot receives the raw stones of each image (the contract), never these.
- Each stone is paired with the nearest twin of the last image (a "track" with a number).
- Position: a mix of the old and the new one (smoothing = how much of the old one stays).
- Rotation: a box looks the same turned 180 degrees about any axis, or 90 degrees about its long
  side (square ends). The new rotation is first turned to the look-alike closest to the old one,
  so the twin never spins round to show the same box, and then mixed.
- A stone that stops being seen stays a little while as a grey ghost, then goes away.
"""

from dataclasses import dataclass

import numpy as np

from vision.common.detectionTypes import StoneEstimate
from vision.common.visionTypes import DetectionSource


# One box of the 3D twin. Created by TwinSmoother.update when a stone has no track yet.
@dataclass
class TwinStone:
    trackId: int
    centerMm: np.ndarray
    rotation: np.ndarray
    source: DetectionSource
    confidence: float
    level: int
    lastSeenSeconds: float
    isGhost: bool = False


# Keeps the tracks between images. Created once by the dashboard pipeline (and the tests).
class TwinSmoother:
    # smoothing: 0 shows the raw stones, 0.9 is very smooth but late (kept at 0.95 at most).
    # matchDistanceMm: how far a stone may move between images and keep its track. ghostSeconds: how
    # long a lost stone stays as a ghost.
    def __init__(self, smoothing: float, matchDistanceMm: float, ghostSeconds: float) -> None:
        # 1. The settings and no tracks yet
        self.smoothing: float = min(max(smoothing, 0.0), 0.95)
        self.matchDistanceMm: float = matchDistanceMm
        self.ghostSeconds: float = ghostSeconds
        self.tracks: list[TwinStone] = []
        self.nextTrackId: int = 1

        # 2. The 8 turns that leave the box looking the same (in its own frame, x = long side):
        #    the identity and the half turns about each axis, and each of them after a quarter
        #    turn about x
        halfTurns: list[np.ndarray] = [np.diag(signs) for signs in ([1, 1, 1],
                                                                    [1, -1, -1],
                                                                    [-1, 1, -1],
                                                                    [-1, -1, 1])]
        quarterTurnAboutX: np.ndarray = np.array([[1.0, 0.0, 0.0],
                                                  [0.0, 0.0, -1.0],
                                                  [0.0, 1.0, 0.0]])
        quarterTurns: list[np.ndarray] = [turn @ quarterTurnAboutX for turn in halfTurns]
        self.symmetries: list[np.ndarray] = halfTurns + quarterTurns

    # The twin after one image: matched tracks move, new stones get a track, lost ones fade to
    # ghosts. nowSeconds is the capture time of the image (so the ghosts do not age while paused).
    # Returns a copy of the list of tracks.
    def update(self, stones: list[StoneEstimate], nowSeconds: float) -> list[TwinStone]:
        # 1. Match each stone to a track, or start a new one. The surest stones choose first
        unmatchedTracks: list[TwinStone] = list(self.tracks)
        updatedTracks: list[TwinStone] = []
        for stone in sorted(stones, key=lambda item: -item.confidence):
            # The closest free track within matchDistanceMm (in 3D, so stacked stones keep their own
            # track)
            distances: list[float] = [float(np.linalg.norm(track.centerMm - stone.centerMm))
                                      for track in unmatchedTracks]
            isMatched: bool = bool(distances) and min(distances) <= self.matchDistanceMm

            # No track: a new one, exactly where the stone is
            if not isMatched:
                track: TwinStone = TwinStone(self.nextTrackId,
                                             stone.centerMm.copy(),
                                             stone.rotation.copy(),
                                             stone.source,
                                             stone.confidence,
                                             stone.level,
                                             nowSeconds)
                self.nextTrackId += 1

            # A track: mix the new position in, and the new rotation once turned to the look-alike
            # closest to the old one (largest trace of old.T @ new: the smallest turn between them)
            else:
                track = unmatchedTracks.pop(int(np.argmin(distances)))
                keep: float = self.smoothing
                track.centerMm = keep * track.centerMm + (1.0 - keep) * stone.centerMm
                lookAlikes: list[np.ndarray] = [stone.rotation @ symmetry
                                                for symmetry in self.symmetries]
                closeness: list[float] = [float(np.trace(track.rotation.T @ lookAlike))
                                          for lookAlike in lookAlikes]
                aligned: np.ndarray = lookAlikes[int(np.argmax(closeness))]

                # The mix of two rotations is not a rotation: the closest one comes from its SVD
                # (a reflection, det < 0, is turned back into a rotation by flipping the last
                # column: the SVD sorts the values from largest to smallest, so that one changes
                # the result the least)
                mixed: np.ndarray = keep * track.rotation + (1.0 - keep) * aligned
                leftVectors, _, rightVectors = np.linalg.svd(mixed)
                rotation: np.ndarray = leftVectors @ rightVectors
                if np.linalg.det(rotation) < 0:
                    leftVectors[:, -1] *= -1
                    rotation = leftVectors @ rightVectors
                track.rotation = rotation

            # The rest comes from the newest image
            track.source = stone.source
            track.confidence = stone.confidence
            track.level = stone.level
            track.lastSeenSeconds = nowSeconds
            track.isGhost = False
            updatedTracks.append(track)

        # 2. Keep the tracks not seen now as ghosts for ghostSeconds
        for track in unmatchedTracks:
            if nowSeconds - track.lastSeenSeconds < self.ghostSeconds:
                track.isGhost = True
                updatedTracks.append(track)
        self.tracks = updatedTracks
        return list(self.tracks)

    # Forgets every track (another mode, or the user asked).
    def clear(self) -> None:
        self.tracks = []
