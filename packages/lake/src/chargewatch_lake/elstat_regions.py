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
                (20.725, 38.87),
                (20.725, 38.82),
                (20.74, 38.76),
                (20.82, 38.70),
                (20.82, 38.56),
                (20.50, 38.56),
            ),
            # Kalamos and Kastos
            (
                (20.86, 38.65),
                (20.94, 38.65),
                (20.94, 38.54),
                (20.86, 38.54),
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
                (23.17, 37.92),
                (23.17, 37.99),
            ),
            # Troizinia, Methana, Poros (administered by Attica; Ermionida is not)
            (
                (23.24, 37.62),
                (23.62, 37.62),
                (23.62, 37.42),
                (23.42, 37.42),
                (23.30, 37.47),
                (23.24, 37.54),
            ),
            # Hydra and Dokos (administered by Attica)
            (
                (23.29, 37.38),
                (23.62, 37.38),
                (23.62, 37.20),
                (23.29, 37.20),
            ),
            # Spetses (administered by Attica)
            (
                (23.06, 37.28),
                (23.22, 37.28),
                (23.22, 37.20),
                (23.06, 37.20),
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
                (23.865, 40.72),
                (23.865, 40.80),
                (23.97, 40.86),
                (24.06, 40.90),
                (24.04, 41.02),
                (23.92, 41.12),
                (23.82, 41.20),
            ),
        ),
    ),
    ElstatRegion(
        code="EL52",
        name="Central Macedonia",
        polygons=(
            # Thessaloniki, Chalkidiki, Serres, Kilkis, Pella, Imathia, Pieria
            (
                (21.76, 40.94),
                (21.82, 40.94),
                (22.15, 41.22),
                (23.82, 41.42),
                (23.82, 41.20),
                (23.92, 41.12),
                (24.04, 41.02),
                (24.06, 40.90),
                (23.97, 40.86),
                (23.865, 40.80),
                (23.865, 40.72),
                (24.42, 40.62),
                (24.42, 39.88),
                (22.58, 39.96),
                (22.34, 40.06),
                (22.16, 40.14),
                (22.14, 40.28),
                (21.96, 40.42),
                (21.90, 40.66),
                (21.80, 40.78),
                (21.75, 40.80),
                (21.73, 40.84),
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
                (22.14, 40.28),
                (22.16, 40.14),
                (21.96, 39.98),
                (21.92, 39.88),
                (21.70, 39.86),
                (21.38, 39.84),
                (21.14, 39.90),
                (21.02, 40.02),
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
                (21.02, 40.02),
                (21.14, 39.90),
                (21.34, 39.84),
                (21.36, 39.18),
                (21.12, 39.07),
                (21.07, 39.03),
                (20.80, 38.97),
                (20.762, 38.96),
                (20.757, 38.93),
                (20.70, 38.92),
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
                (22.62, 39.05),
                (22.52, 39.18),
                (22.40, 39.26),
                (22.18, 39.26),
                (22.10, 39.14),
                (22.06, 39.05),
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
                (20.73, 38.92),
                (20.76, 38.96),
                (20.80, 38.97),
                (21.07, 39.03),
                (21.12, 39.07),
                (21.36, 39.16),
                (21.44, 38.96),
                (21.49, 38.87),
                (21.62, 38.74),
                (21.66, 38.71),
                (21.78, 38.70),
                (21.96, 38.68),
                (22.00, 38.62),
                (21.98, 38.54),
                (21.89, 38.46),
                (21.88, 38.36),
                (21.74, 38.34),
                (21.02, 38.28),
                (20.82, 38.62),
                (20.74, 38.78),
            ),
            # Achaea and Elis (Ilia)
            (
                (21.08, 38.02),
                (21.76, 38.34),
                (22.39, 38.16),
                (22.28, 38.02),
                (22.26, 37.84),
                (21.96, 37.60),
                (21.97, 37.45),
                (21.90, 37.41),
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
                (22.06, 39.05),
                (22.10, 39.14),
                (22.18, 39.26),
                (22.40, 39.26),
                (22.52, 39.18),
                (22.62, 39.05),
                (22.88, 39.02),
                (23.48, 39.06),
                (23.86, 38.84),
                (24.22, 38.68),
                (24.28, 38.46),
                (24.66, 38.12),
                (24.60, 37.92),
                (24.10, 37.98),
                (24.08, 38.26),
                (23.76, 38.35),
                (23.56, 38.25),
                (23.22, 38.22),
                (23.08, 38.02),
                (22.42, 38.30),
                (21.88, 38.36),
                (21.89, 38.46),
                (21.62, 38.74),
                (21.49, 38.87),
                (21.44, 38.96),
                (21.36, 39.16),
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
            # Corinthia, Argolis (incl. Epidavros and Ermionida), Arcadia, Laconia, Messenia
            (
                (22.34, 38.18),
                (23.08, 38.06),
                (23.17, 37.99),
                (23.17, 37.90),
                (23.08, 37.86),
                (23.22, 37.78),
                (23.22, 37.62),
                (23.24, 37.54),
                (23.30, 37.47),
                (23.42, 37.42),
                (23.29, 37.36),
                (23.22, 37.28),
                (23.08, 37.28),
                (23.06, 37.20),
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
