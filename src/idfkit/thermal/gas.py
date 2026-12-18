"""
Gas properties for window glazing cavities.

Temperature-dependent correlations for common fill gases used in insulated
glazing units (IGUs). Properties are based on EnergyPlus engineering reference
and ISO 15099 standard.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, TypeAlias

__all__ = [
    "TYPICAL_GAP_R_VALUES",
    "Gas",
    "GasMixture",
    "GasProperties",
    "GasType",
    "gas_gap_resistance",
    "get_gas_properties",
    "typical_gap_r_value",
]

# Standard gas types supported by EnergyPlus
GasType = Literal["Air", "Argon", "Krypton", "Xenon"]


@dataclass(frozen=True, slots=True)
class GasProperties:
    """Temperature-dependent gas properties.

    Properties are computed as polynomials of temperature:
        property(T) = a + b*T + c*T²

    where T is in Kelvin.

    Attributes:
        conductivity_a: Thermal conductivity coefficient a (W/m·K)
        conductivity_b: Thermal conductivity coefficient b (W/m·K²)
        conductivity_c: Thermal conductivity coefficient c (W/m·K³)
        viscosity_a: Dynamic viscosity coefficient a (kg/m·s)
        viscosity_b: Dynamic viscosity coefficient b (kg/m·s·K)
        viscosity_c: Dynamic viscosity coefficient c (kg/m·s·K²)
        specific_heat_a: Specific heat coefficient a (J/kg·K)
        specific_heat_b: Specific heat coefficient b (J/kg·K²)
        specific_heat_c: Specific heat coefficient c (J/kg·K³)
        molecular_weight: Molecular weight (g/mol)
    """

    conductivity_a: float
    conductivity_b: float
    conductivity_c: float
    viscosity_a: float
    viscosity_b: float
    viscosity_c: float
    specific_heat_a: float
    specific_heat_b: float
    specific_heat_c: float
    molecular_weight: float

    def conductivity(self, temperature_k: float) -> float:
        """Calculate thermal conductivity at given temperature.

        Args:
            temperature_k: Temperature in Kelvin

        Returns:
            Thermal conductivity in W/m·K
        """
        t = temperature_k
        return self.conductivity_a + self.conductivity_b * t + self.conductivity_c * t * t

    def viscosity(self, temperature_k: float) -> float:
        """Calculate dynamic viscosity at given temperature.

        Args:
            temperature_k: Temperature in Kelvin

        Returns:
            Dynamic viscosity in kg/m·s
        """
        t = temperature_k
        return self.viscosity_a + self.viscosity_b * t + self.viscosity_c * t * t

    def specific_heat(self, temperature_k: float) -> float:
        """Calculate specific heat at given temperature.

        Args:
            temperature_k: Temperature in Kelvin

        Returns:
            Specific heat in J/kg·K
        """
        t = temperature_k
        return self.specific_heat_a + self.specific_heat_b * t + self.specific_heat_c * t * t


# Gas property correlations from EnergyPlus Engineering Reference
# Based on ISO 15099 and WINDOW/THERM calculations
_GAS_PROPERTIES: dict[str, GasProperties] = {
    "AIR": GasProperties(
        conductivity_a=2.873e-3,
        conductivity_b=7.760e-5,
        conductivity_c=0.0,
        viscosity_a=3.723e-6,
        viscosity_b=4.940e-8,
        viscosity_c=0.0,
        specific_heat_a=1002.737,
        specific_heat_b=1.2324e-2,
        specific_heat_c=0.0,
        molecular_weight=28.97,
    ),
    "ARGON": GasProperties(
        conductivity_a=2.285e-3,
        conductivity_b=5.149e-5,
        conductivity_c=0.0,
        viscosity_a=3.379e-6,
        viscosity_b=6.451e-8,
        viscosity_c=0.0,
        specific_heat_a=521.9285,
        specific_heat_b=0.0,
        specific_heat_c=0.0,
        molecular_weight=39.948,
    ),
    "KRYPTON": GasProperties(
        conductivity_a=9.443e-4,
        conductivity_b=2.826e-5,
        conductivity_c=0.0,
        viscosity_a=2.213e-6,
        viscosity_b=7.777e-8,
        viscosity_c=0.0,
        specific_heat_a=248.0907,
        specific_heat_b=0.0,
        specific_heat_c=0.0,
        molecular_weight=83.80,
    ),
    "XENON": GasProperties(
        conductivity_a=4.538e-4,
        conductivity_b=1.723e-5,
        conductivity_c=0.0,
        viscosity_a=1.069e-6,
        viscosity_b=7.414e-8,
        viscosity_c=0.0,
        specific_heat_a=158.3397,
        specific_heat_b=0.0,
        specific_heat_c=0.0,
        molecular_weight=131.30,
    ),
}


@dataclass(frozen=True, slots=True)
class GasMixture:
    """A mixture of fill gases, as ``WindowMaterial:GasMixture`` describes one.

    Its properties follow the ISO 15099 mixing rules that EnergyPlus applies: molar-weighted
    molecular weight and molar specific heat, and the Chapman-Enskog style weighted sums for
    viscosity and for the monatomic and internal parts of the conductivity. A mixture of a single
    gas has that gas's properties. It offers the same ``conductivity``, ``viscosity``,
    ``specific_heat`` and ``molecular_weight`` as [GasProperties][idfkit.thermal.gas.GasProperties],
    so [gas_gap_resistance][idfkit.thermal.gas.gas_gap_resistance] takes either.

    Examples:
        >>> mix = GasMixture.from_fractions({"Argon": 0.9, "Air": 0.1})
        >>> round(mix.molecular_weight, 2)
        38.85

    The fractions are used as given, not normalised and whatever they sum to, as EnergyPlus 24.1 uses
    a ``WindowMaterial:GasMixture``'s: a run with fractions summing to 1.05 or 0.9 reports a U-factor
    that only the unnormalised fractions reproduce, and sums of 0.7 or 0.5 run without a message.

    Attributes:
        components: ``(gas, mole fraction)`` pairs; each fraction is finite and not negative, and
            at least one is positive.
    """

    components: tuple[tuple[GasProperties, float], ...]

    def __post_init__(self) -> None:
        if not self.components:
            msg = "A gas mixture needs at least one component"
            raise ValueError(msg)
        if not all(math.isfinite(fraction) for _, fraction in self.components):
            msg = f"Gas mixture fractions must be finite, got {[f for _, f in self.components]}"
            raise ValueError(msg)
        if any(fraction < 0 for _, fraction in self.components):
            msg = f"Gas mixture fractions must not be negative, got {[f for _, f in self.components]}"
            raise ValueError(msg)
        if not any(fraction > 0 for _, fraction in self.components):
            msg = f"A gas mixture needs a positive fraction, got {[f for _, f in self.components]}"
            raise ValueError(msg)

    @classmethod
    def from_fractions(cls, fractions: Mapping[str, float] | Mapping[GasProperties, float]) -> GasMixture:
        """Build a mixture from mole fractions keyed by gas type name or by ``GasProperties``.

        Raises:
            ValueError: If a gas type is unknown, a fraction is negative or not finite, or no
                fraction is positive.
        """
        components: list[tuple[GasProperties, float]] = []
        for gas, fraction in fractions.items():
            props = get_gas_properties(gas) if isinstance(gas, str) else gas
            components.append((props, float(fraction)))
        return cls(tuple(components))

    def _present(self) -> list[tuple[GasProperties, float]]:
        return [(gas, fraction) for gas, fraction in self.components if fraction > 0]

    @property
    def molecular_weight(self) -> float:
        """Mole-fraction-weighted molecular weight in g/mol."""
        return sum(gas.molecular_weight * fraction for gas, fraction in self._present())

    def specific_heat(self, temperature_k: float) -> float:
        """Specific heat in J/kg·K: the molar specific heats weighted by mole fraction."""
        molar = sum(gas.specific_heat(temperature_k) * gas.molecular_weight * x for gas, x in self._present())
        return molar / self.molecular_weight

    def viscosity(self, temperature_k: float) -> float:
        """Dynamic viscosity in kg/m·s (ISO 15099 mixing rule)."""
        present = self._present()
        mu = [gas.viscosity(temperature_k) for gas, _ in present]
        mw = [gas.molecular_weight for gas, _ in present]
        total = 0.0
        for i, (_, x_i) in enumerate(present):
            down = 1.0
            for j, (_, x_j) in enumerate(present):
                if j != i:
                    phi = (1.0 + math.sqrt(mu[i] / mu[j]) * (mw[j] / mw[i]) ** 0.25) ** 2 / (
                        2.0 * math.sqrt(2.0) * math.sqrt(1.0 + mw[i] / mw[j])
                    )
                    down += phi * x_j / x_i
            total += mu[i] / down
        return total

    def conductivity(self, temperature_k: float) -> float:
        """Thermal conductivity in W/m·K (ISO 15099 mixing rule).

        The monatomic part of each gas's conductivity, 15/4 · R/M · μ, and the remainder from
        internal degrees of freedom are mixed separately and summed.
        """
        present = self._present()
        mw = [gas.molecular_weight for gas, _ in present]
        k_mono = [_R_UNIVERSAL * 3.75 / gas.molecular_weight * gas.viscosity(temperature_k) for gas, _ in present]
        k_int = [gas.conductivity(temperature_k) - k_mono[i] for i, (gas, _) in enumerate(present)]
        total = 0.0
        for i, (_, x_i) in enumerate(present):
            down_mono = 1.0
            down_int = 1.0
            for j, (_, x_j) in enumerate(present):
                if j == i:
                    continue
                phi = (1.0 + math.sqrt(k_mono[i] / k_mono[j]) * (mw[i] / mw[j]) ** 0.25) ** 2 / (
                    2.0 * math.sqrt(2.0) * math.sqrt(1.0 + mw[i] / mw[j])
                )
                psi = phi * (1.0 + 2.41 * (mw[i] - mw[j]) * (mw[i] - 0.142 * mw[j]) / (mw[i] + mw[j]) ** 2)
                down_mono += psi * x_j / x_i
                down_int += phi * x_j / x_i
            total += k_mono[i] / down_mono + k_int[i] / down_int
        return total


# Universal gas constant in J/(kmol·K), so R/M with M in g/mol (= kg/kmol) is J/(kg·K)
_R_UNIVERSAL = 8314.46

Gas: TypeAlias = str | GasProperties | GasMixture
"""A fill gas: a standard gas type name, a ``GasProperties`` or a ``GasMixture``."""


def _resolve_gas(gas: Gas) -> GasProperties | GasMixture:
    return get_gas_properties(gas) if isinstance(gas, str) else gas


def get_gas_properties(gas_type: str) -> GasProperties:
    """Get gas properties for a standard gas type.

    Args:
        gas_type: Gas type name (Air, Argon, Krypton, Xenon)

    Returns:
        GasProperties dataclass with temperature-dependent correlations

    Raises:
        ValueError: If gas type is not recognized
    """
    key = gas_type.upper()
    if key not in _GAS_PROPERTIES:
        valid = ", ".join(_GAS_PROPERTIES.keys())
        msg = f"Unknown gas type '{gas_type}'. Valid types: {valid}"
        raise ValueError(msg)
    return _GAS_PROPERTIES[key]


def gas_gap_resistance(
    gas_type: Gas,
    thickness: float,
    temperature_k: float = 293.15,
    delta_t: float = 15.0,
    emissivity_1: float = 0.84,
    emissivity_2: float = 0.84,
    tilt: float = 90.0,
) -> float:
    """Calculate thermal resistance of a gas-filled gap.

    Uses simplified ISO 15099 correlation for vertical gaps. For more accurate
    results, the full iterative TARCOG algorithm should be used.

    Args:
        gas_type: The fill gas: a gas type name (Air, Argon, Krypton, Xenon), a
            [GasProperties][idfkit.thermal.gas.GasProperties] (a custom gas) or a
            [GasMixture][idfkit.thermal.gas.GasMixture].
        thickness: Gap thickness in meters
        temperature_k: Mean gap temperature in Kelvin (default: 20°C)
        delta_t: Temperature difference across gap in K (default: 15K)
        emissivity_1: Emissivity of surface 1 (default: 0.84 for clear glass)
        emissivity_2: Emissivity of surface 2 (default: 0.84 for clear glass)
        tilt: Tilt angle from horizontal in degrees (default: 90° vertical)

    Returns:
        Thermal resistance in m²·K/W

    Raises:
        ValueError: If thickness or emissivities are not positive, the gas type is unknown, or the
            gas's conductivity, viscosity, specific heat or molecular weight is not positive.
    """
    if thickness <= 0:
        msg = f"Gap thickness must be positive, got {thickness}"
        raise ValueError(msg)
    if emissivity_1 <= 0 or emissivity_2 <= 0:
        msg = f"Emissivities must be positive, got emissivity_1={emissivity_1}, emissivity_2={emissivity_2}"
        raise ValueError(msg)

    props = _resolve_gas(gas_type)

    # Gas properties at mean temperature
    k = props.conductivity(temperature_k)
    mu = props.viscosity(temperature_k)
    cp = props.specific_heat(temperature_k)

    if not (k > 0 and mu > 0 and cp > 0 and props.molecular_weight > 0):
        msg = (
            f"Gas properties must be positive at {temperature_k} K, got conductivity {k:g}, viscosity {mu:g}, "
            f"specific heat {cp:g} and molecular weight {props.molecular_weight:g}"
        )
        raise ValueError(msg)

    # Density from ideal gas law (approximately)
    # rho = P * M / (R * T), at 101325 Pa
    rho = 101325 * props.molecular_weight / (_R_UNIVERSAL * temperature_k)

    # Prandtl number
    pr = mu * cp / k

    # Grashof number for natural convection
    g = 9.81  # m/s²
    beta = 1.0 / temperature_k  # Ideal gas approximation
    gr = (g * beta * delta_t * thickness**3 * rho**2) / (mu**2)

    # Rayleigh number
    ra = gr * pr

    # Nusselt number correlation for vertical enclosure (tilt = 90°)
    # Simplified Wright correlation
    if tilt >= 60:
        # Vertical or near-vertical
        nu = max(1.0, 0.0673838 * ra**0.333)
    else:
        # More horizontal - use different correlation
        nu = max(1.0, 0.0605 * ra**0.333 * (1 + (0.104 * ra**0.293) / (1 + (6310 / ra) ** 1.36)))

    # Convective resistance
    h_cv = nu * k / thickness
    r_cv = 1.0 / h_cv

    # Radiative resistance
    sigma = 5.67e-8  # Stefan-Boltzmann constant
    e_eff = 1.0 / (1.0 / emissivity_1 + 1.0 / emissivity_2 - 1.0)
    h_rad = 4.0 * sigma * e_eff * temperature_k**3
    r_rad = 1.0 / h_rad if h_rad > 0 else math.inf

    # Total gap resistance (parallel convection and radiation)
    r_total = 1.0 / (1.0 / r_cv + 1.0 / r_rad)

    return r_total


# Typical R-values (m²·K/W) of 6 to 15 mm gaps between clear glass (emissivity 0.84), keyed by gas
# type and gap thickness in mm: gas_gap_resistance at its default conditions (20 °C mean
# temperature, 15 K across the gap), so typical_gap_r_value is continuous where it leaves the table.
TYPICAL_GAP_R_VALUES: dict[str, dict[float, float]] = {
    gas: {mm: gas_gap_resistance(gas, mm / 1000) for mm in (6, 9, 12, 15)} for gas in _GAS_PROPERTIES
}


def typical_gap_r_value(gas_type: str, thickness_mm: float) -> float:
    """Get typical R-value for a gas gap at standard conditions.

    Interpolates the clear-glass values in ``TYPICAL_GAP_R_VALUES``, which cover gaps
    of 6 to 15 mm and are [gas_gap_resistance][idfkit.thermal.gas.gas_gap_resistance]
    at those thicknesses. Outside that range, and for a gas type the table lacks, it
    returns ``gas_gap_resistance`` for clear glass, so the result has no step at
    the table's edges.

    Args:
        gas_type: Gas type (Air, Argon, Krypton, Xenon)
        thickness_mm: Gap thickness in millimeters

    Returns:
        Thermal resistance in m²·K/W
    """
    key = gas_type.upper()
    table = TYPICAL_GAP_R_VALUES.get(key)
    if not table:
        return gas_gap_resistance(gas_type, thickness_mm / 1000)

    thicknesses = sorted(table.keys())
    if not thicknesses[0] <= thickness_mm <= thicknesses[-1]:
        return gas_gap_resistance(gas_type, thickness_mm / 1000)

    # Linear interpolation between the two tabulated thicknesses around thickness_mm
    upper = max(1, bisect_left(thicknesses, thickness_mm))
    t, t_next = thicknesses[upper - 1], thicknesses[upper]
    r1, r2 = table[t], table[t_next]
    return r1 + (thickness_mm - t) / (t_next - t) * (r2 - r1)
