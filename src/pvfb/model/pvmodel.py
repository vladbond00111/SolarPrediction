"""Фізична модель станції: опромінення → потужність AC (pvlib).

Ланцюжок: положення Сонця (середина години) → декомпозиція GHI (Erbs, якщо немає DNI/DHI)
→ транспозиція на площину модулів (Perez) → затінення рядів рядами (геометрія GCR, лише
пряма складова) → кутові втрати (IAM, ASHRAE) → температура
модуля (Faiman, з вітром) → DC (PVWatts) → AC (PVWatts-інвертор з обмеженням).

Вхідні ряди — середні за **попередню** годину з міткою кінця години (Open-Meteo, CAMS 1h,
`aemo.to_hourly`), тому Сонце рахуємо на середину інтервалу: t − 30 хв.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np
import pandas as pd
import pvlib

from pvfb.config import Station


@dataclass(frozen=True)
class PlantParams:
    lat: float
    lon: float
    altitude_m: float = 780.0
    tilt_deg: float = 30.0
    azimuth_deg: float = 0.0  # pvlib: 0 = північ (південна півкуля, модулі на північ)
    dc_mwp: float = 24.0
    ac_mw: float = 20.0
    availability: float = 1.0  # частка робочого обладнання (режим B ≈ 0,6): масштабує DC і AC
    dc_loss: float = 0.10  # забруднення, дроти, mismatch, деградація — підбирається
    gamma_pdc: float = -0.0040  # 1/°C, полікремній 2016 р.
    eta_inv_nom: float = 0.97
    albedo: float = 0.20
    u0: float = 25.0  # Faiman, W/m²K
    u1: float = 6.84  # Faiman, W/m²K per m/s
    gcr: float | None = None  # None = без затінення рядів
    shade_factor: float = 1.0  # множник геометричної частки тіні (електричний ефект, байпаси)

    @classmethod
    def from_station(cls, st: Station, **overrides) -> PlantParams:
        base = cls(
            lat=st.lat,
            lon=st.lon,
            tilt_deg=st.tilt_deg if st.tilt_deg is not None else 30.0,
            azimuth_deg=st.azimuth_pvlib_deg,
            dc_mwp=st.dc_capacity_mwp,
            ac_mw=st.ac_capacity_mw,
            dc_loss=st.dc_loss,
            gcr=st.gcr,
            shade_factor=st.shade_factor,
        )
        return replace(base, **overrides)

    @classmethod
    def for_day(cls, st: Station, day, **overrides) -> PlantParams:
        """Параметри з урахуванням режиму потужності на ринкову добу `day`."""
        r = st.regime_on(day)
        avail = r.availability if r is not None and r.availability is not None else 1.0
        return cls.from_station(st, availability=avail, **overrides)


def solar_position(times: pd.DatetimeIndex, p: PlantParams, step: str = "1h") -> pd.DataFrame:
    """Положення Сонця на середину інтервалів, що закінчуються в `times`."""
    mid = times - pd.Timedelta(step) / 2
    loc = pvlib.location.Location(p.lat, p.lon, altitude=p.altitude_m)
    sp = loc.get_solarposition(mid)
    sp.index = times
    return sp


def elevation_at(times: pd.DatetimeIndex, p: PlantParams) -> np.ndarray:
    """Миттєва видима висота Сонця (°) у моменти `times`."""
    loc = pvlib.location.Location(p.lat, p.lon, altitude=p.altitude_m)
    return loc.get_solarposition(times)["apparent_elevation"].to_numpy()


def clearsky(times: pd.DatetimeIndex, p: PlantParams, step: str = "1h") -> pd.DataFrame:
    """Ясне небо (Ineichen з кліматологічною каламутністю Linke) на середину інтервалу."""
    mid = times - pd.Timedelta(step) / 2
    loc = pvlib.location.Location(p.lat, p.lon, altitude=p.altitude_m)
    cs = loc.get_clearsky(mid, model="ineichen")
    cs.index = times
    return cs


def row_shade_fraction(zenith: pd.Series, solar_azimuth: pd.Series, p: PlantParams) -> np.ndarray:
    """Частка висоти ряду в тіні попереднього ряду (0…1) для нескінченних рядів.

    Проєкція висоти Сонця на площину, перпендикулярну рядам: tan βp = tan β / cos(Δaz).
    Тінь верхнього краю попереднього ряду закриває знизу частку
    fs = 1 − (pitch / L) · sin βp / sin(βp + tilt), де pitch / L = 1 / GCR.
    """
    if not p.gcr:
        return np.zeros(len(zenith))
    elev = np.radians(90.0 - np.asarray(zenith, dtype=float))
    rel = np.radians(np.asarray(solar_azimuth, dtype=float) - p.azimuth_deg)
    bp = np.arctan2(np.tan(np.clip(elev, 1e-6, np.radians(89.9))), np.cos(rel))
    tilt = np.radians(p.tilt_deg)
    fs = 1.0 - (1.0 / p.gcr) * np.sin(bp) / np.sin(bp + tilt)
    # Сонце під горизонтом або «за спиною» в проєкції — тіні на лицьовій поверхні немає
    fs = np.where((elev <= 0) | (bp >= np.pi / 2), 0.0, fs)
    return np.clip(fs, 0.0, 1.0)


def poa(
    times: pd.DatetimeIndex,
    ghi: pd.Series,
    p: PlantParams,
    dni: pd.Series | None = None,
    dhi: pd.Series | None = None,
    step: str = "1h",
) -> pd.DataFrame:
    """Опромінення площини модулів: poa_global і ефективне (з IAM) у W/m²."""
    sp = solar_position(times, p, step)
    zenith = sp["apparent_zenith"]
    ghi = ghi.clip(lower=0).fillna(0)
    # DNI/DHI джерела там, де є; інакше (або в окремих пропущених годинах) — декомпозиція Erbs
    dec = pvlib.irradiance.erbs(ghi, zenith, times)
    both = (dni is not None) and (dhi is not None)
    use_src = (dni.notna() & dhi.notna()) if both else pd.Series(False, index=times)
    dni = (dni if both else dec["dni"]).where(use_src, dec["dni"]).clip(lower=0).fillna(0)
    dhi = (dhi if both else dec["dhi"]).where(use_src, dec["dhi"]).clip(lower=0).fillna(0)
    # Сонце біля/за горизонтом посередині години: прямої складової не рахуємо (уся — розсіяна)
    low = zenith > 87
    dni = dni.where(~low, 0.0)
    dhi = dhi.where(~low, ghi)

    dni_extra = pvlib.irradiance.get_extra_radiation(times)
    airmass = pvlib.atmosphere.get_relative_airmass(zenith.clip(upper=89.9))
    tot = pvlib.irradiance.get_total_irradiance(
        p.tilt_deg,
        p.azimuth_deg,
        zenith,
        sp["azimuth"],
        dni,
        ghi,
        dhi,
        dni_extra=dni_extra,
        airmass=airmass,
        albedo=p.albedo,
        model="perez",
    )
    aoi = pvlib.irradiance.aoi(p.tilt_deg, p.azimuth_deg, zenith, sp["azimuth"])
    iam = pvlib.iam.ashrae(aoi)
    shade = np.minimum(1.0, p.shade_factor * row_shade_fraction(zenith, sp["azimuth"], p))
    direct = tot["poa_direct"].fillna(0) * (1 - shade)
    diffuse = tot["poa_diffuse"].fillna(0)
    return pd.DataFrame(
        {
            "poa_global": (direct + diffuse).clip(lower=0),
            "poa_eff": (direct * iam + diffuse).clip(lower=0),
            "shade": shade,
        },
        index=times,
    )


def ac_power(
    poa_df: pd.DataFrame,
    p: PlantParams,
    temp_air: pd.Series | float = 20.0,
    wind_speed: pd.Series | float = 1.0,
) -> pd.Series:
    """POA → потужність AC, МВт (обмежена `ac_mw × availability`)."""
    temp_cell = pvlib.temperature.faiman(poa_df["poa_global"], temp_air, wind_speed, p.u0, p.u1)
    pdc0 = p.dc_mwp * p.availability * (1 - p.dc_loss)
    pdc = pvlib.pvsystem.pvwatts_dc(poa_df["poa_eff"], temp_cell, pdc0=pdc0, gamma_pdc=p.gamma_pdc)
    pac0 = p.ac_mw * p.availability
    pac = pvlib.inverter.pvwatts(pdc, pdc0=pac0 / p.eta_inv_nom, eta_inv_nom=p.eta_inv_nom)
    return pd.Series(np.clip(np.nan_to_num(pac, nan=0.0), 0, pac0), index=poa_df.index)


def simulate(
    times: pd.DatetimeIndex,
    ghi: pd.Series,
    p: PlantParams,
    dni: pd.Series | None = None,
    dhi: pd.Series | None = None,
    temp_air: pd.Series | float = 20.0,
    wind_speed: pd.Series | float = 1.0,
    step: str = "1h",
) -> pd.Series:
    """Повний ланцюжок для рядів з міткою кінця інтервалу; повертає МВт."""
    if isinstance(temp_air, pd.Series):
        temp_air = temp_air.fillna(20.0)
    if isinstance(wind_speed, pd.Series):
        wind_speed = wind_speed.fillna(1.0)
    return ac_power(poa(times, ghi, p, dni, dhi, step), p, temp_air, wind_speed)


def simulate_clearsky(times: pd.DatetimeIndex, p: PlantParams, step: str = "1h") -> pd.Series:
    """Очікувана потужність при ясному небі (для QC, режимів і clear-sky індексу)."""
    cs = clearsky(times, p, step)
    return simulate(times, cs["ghi"], p, cs["dni"], cs["dhi"], step=step)
