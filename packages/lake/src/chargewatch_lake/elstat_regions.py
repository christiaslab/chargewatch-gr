"""Simplified offline polygons for the 13 Greek ELSTAT NUTS-2 administrative regions.

Coordinates are stored as ``(longitude, latitude)`` rings in WGS84. Polygons are
ordered with island and peninsular regions cleanly separated so ray-casting
point-in-polygon assignment runs with zero native GIS dependencies.
"""

from __future__ import annotations

from dataclasses import dataclass

Point = tuple[float, float]  # (longitude, latitude)
Ring = tuple[Point, ...]


@dataclass(frozen=True)
class ElstatRegion:
    """One ELSTAT NUTS-2 region with one or more bounding rings."""

    code: str
    name: str
    polygons: tuple[Ring, ...]


# Priority order: distinct island/peninsula polygons before broad mainland blocks
# so shared sea gaps never shadow island boundaries.
ELSTAT_REGIONS: tuple[ElstatRegion, ...] = (
    ElstatRegion(
        code="EL43",
        name="Crete",
        polygons=(
            # Crete and Gavdos
            (
                (23.40, 35.75),
                (26.42, 35.75),
                (26.42, 34.72),
                (23.40, 34.72),
            ),
        ),
    ),
    ElstatRegion(
        code="EL62",
        name="Ionian Islands",
        polygons=(
            # Corfu, Paxoi, Diapontia
            (
                (19.25, 39.96),
                (20.06, 39.96),
                (20.06, 39.68),
                (20.14, 39.48),
                (20.28, 39.12),
                (19.25, 39.12),
            ),
            # Lefkada and Meganisi
            (
                (20.50, 38.87),
                (20.78, 38.87),
                (20.82, 38.56),
                (20.50, 38.56),
            ),
            # Kefalonia and Ithaca
            (
                (20.28, 38.55),
                (20.82, 38.55),
                (20.82, 38.02),
                (20.28, 38.02),
            ),
            # Zakynthos and Strofades
            (
                (20.55, 37.98),
                (21.04, 37.98),
                (21.04, 37.18),
                (20.55, 37.18),
            ),
        ),
    ),
    ElstatRegion(
        code="EL41",
        name="North Aegean",
        polygons=(
            # Lemnos and Agios Efstratios
            (
                (24.88, 40.06),
                (25.56, 40.06),
                (25.56, 39.42),
                (24.88, 39.42),
            ),
            # Lesvos
            (
                (25.78, 39.44),
                (26.68, 39.44),
                (26.68, 38.90),
                (25.78, 38.90),
            ),
            # Chios, Psara, Oinousses
            (
                (25.48, 38.66),
                (26.32, 38.66),
                (26.32, 38.10),
                (25.48, 38.10),
            ),
            # Samos, Ikaria, Fourni
            (
                (25.92, 37.92),
                (27.16, 37.92),
                (27.16, 37.50),
                (25.92, 37.50),
            ),
        ),
    ),
    ElstatRegion(
        code="EL42",
        name="South Aegean",
        polygons=(
            # Cyclades (west border stays east of Sounio/Makronisos and south of Evia)
            (
                (24.20, 37.76),
                (24.64, 37.76),
                (24.66, 38.04),
                (26.12, 38.04),
                (26.12, 36.22),
                (24.18, 36.22),
            ),
            # Dodecanese main arc (Patmos to Rhodes, Karpathos, Kasos)
            (
                (26.12, 37.48),
                (28.48, 37.48),
                (28.48, 35.28),
                (26.12, 35.28),
            ),
            # Kastellorizo (Megisti)
            (
                (29.40, 36.26),
                (29.72, 36.26),
                (29.72, 36.02),
                (29.40, 36.02),
            ),
        ),
    ),
    ElstatRegion(
        code="EL30",
        name="Attica",
        polygons=(
            # Mainland Attica peninsula + Salamina + Aegina + Megara + East Attica
            (
                (23.08, 38.02),
                (23.22, 38.22),
                (23.56, 38.25),
                (23.76, 38.35),
                (24.08, 38.26),
                (24.16, 37.62),
                (23.38, 37.62),
                (23.24, 37.86),
                (23.08, 37.94),
            ),
            # Troizinia, Poros, Hydra, Spetses (administered by Attica)
            (
                (23.08, 37.62),
                (23.62, 37.62),
                (23.62, 37.20),
                (23.08, 37.20),
            ),
            # Kythira and Antikythira (administered by Attica)
            (
                (22.86, 36.42),
                (23.38, 36.42),
                (23.38, 35.80),
                (22.86, 35.80),
            ),
        ),
    ),
    ElstatRegion(
        code="EL51",
        name="Eastern Macedonia and Thrace",
        polygons=(
            # Mainland Drama, Kavala, Xanthi, Rodopi, Evros + Thasos + Samothraki
            (
                (23.82, 41.58),
                (26.66, 41.78),
                (26.66, 40.68),
                (25.95, 40.32),
                (24.45, 40.32),
                (24.40, 40.62),
                (23.88, 40.76),
                (23.82, 41.05),
            ),
        ),
    ),
    ElstatRegion(
        code="EL52",
        name="Central Macedonia",
        polygons=(
            # Thessaloniki, Chalkidiki, Serres, Kilkis, Pella, Imathia, Pieria
            (
                (21.82, 40.92),
                (22.15, 41.22),
                (23.82, 41.42),
                (23.88, 40.76),
                (24.42, 40.62),
                (24.42, 39.88),
                (22.58, 39.96),
                (22.34, 40.06),
                (22.12, 40.16),
                (21.96, 40.42),
            ),
        ),
    ),
    ElstatRegion(
        code="EL53",
        name="Western Macedonia",
        polygons=(
            # Florina, Kastoria, Kozani, Grevena
            (
                (20.76, 40.10),
                (20.92, 40.92),
                (21.82, 40.92),
                (21.96, 40.42),
                (22.12, 40.16),
                (21.92, 39.96),
                (21.38, 39.84),
                (20.96, 39.92),
            ),
        ),
    ),
    ElstatRegion(
        code="EL54",
        name="Epirus",
        polygons=(
            # Ioannina, Thesprotia, Preveza, Arta
            (
                (19.98, 39.78),
                (20.58, 40.38),
                (20.76, 40.10),
                (20.96, 39.92),
                (21.34, 39.84),
                (21.36, 39.18),
                (21.14, 39.04),
                (20.72, 38.90),
                (20.14, 39.42),
            ),
        ),
    ),
    ElstatRegion(
        code="EL61",
        name="Thessaly",
        polygons=(
            # Larissa, Magnesia, Trikala, Karditsa
            (
                (21.34, 39.84),
                (21.92, 39.96),
                (22.34, 40.06),
                (22.72, 39.94),
                (23.42, 39.08),
                (22.88, 39.02),
                (22.24, 39.04),
                (21.36, 39.18),
            ),
            # Northern Sporades (Skiathos, Skopelos, Alonnisos)
            (
                (23.36, 39.46),
                (24.32, 39.46),
                (24.32, 39.04),
                (23.36, 39.04),
            ),
        ),
    ),
    ElstatRegion(
        code="EL63",
        name="Western Greece",
        polygons=(
            # Aetolia-Acarnania
            (
                (20.78, 38.94),
                (21.14, 39.04),
                (21.52, 39.12),
                (21.96, 38.44),
                (21.74, 38.34),
                (21.02, 38.28),
                (20.82, 38.62),
            ),
            # Achaea and Elis (Ilia)
            (
                (21.08, 38.02),
                (21.76, 38.34),
                (22.34, 38.18),
                (22.26, 37.84),
                (21.96, 37.60),
                (21.66, 37.38),
                (21.34, 37.54),
                (21.08, 37.84),
            ),
        ),
    ),
    ElstatRegion(
        code="EL64",
        name="Central Greece",
        polygons=(
            # Phthiotis, Evrytania, Phocis, Boeotia, and Euboea (Evia)
            (
                (21.52, 39.12),
                (22.24, 39.04),
                (22.88, 39.02),
                (23.48, 39.06),
                (24.66, 38.12),
                (24.60, 37.92),
                (24.10, 37.98),
                (24.08, 38.26),
                (23.76, 38.35),
                (23.56, 38.25),
                (23.22, 38.22),
                (23.08, 38.02),
                (22.42, 38.30),
                (21.96, 38.44),
            ),
            # Skyros
            (
                (24.38, 39.04),
                (24.78, 39.04),
                (24.78, 38.74),
                (24.38, 38.74),
            ),
        ),
    ),
    ElstatRegion(
        code="EL65",
        name="Peloponnese",
        polygons=(
            # Corinthia, Argolis (incl. Epidavros coast), Arcadia, Laconia, Messenia
            (
                (22.34, 38.18),
                (23.08, 38.06),
                (23.08, 37.86),
                (23.22, 37.78),
                (23.22, 37.62),
                (23.08, 37.62),
                (23.08, 37.20),
                (23.16, 36.42),
                (22.40, 36.34),
                (21.62, 36.72),
                (21.62, 37.38),
                (21.96, 37.60),
                (22.26, 37.84),
            ),
        ),
    ),
)
