"""Режими потужності: щоденний індекс доступності й автоматичний пошук стрибків.

Індекс доби = медіана відношення факт / модель на супутниковому опроміненні (повна
потужність) по годинах з qc_ok, де модель очікує ≥ 2 МВт. На хмарних днях похибка
супутника велика, тому медіана; аварійні години вже відкинуті QC.
Стрибок — дата, де медіани вікон «до» і «після» відрізняються більше ніж на `min_change`.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date

import numpy as np
import pandas as pd

from pvfb.model import geometry_fit, pvmodel


def daily_index(panel: pd.DataFrame, p: pvmodel.PlantParams, min_sim_mw: float = 2.0) -> pd.Series:
    h = panel[panel["qc_ok"] & panel["ghi_sat"].notna() & panel["temp_air"].notna()]
    h = h[h["elev_mid"] > 10]
    sim = geometry_fit.simulate_hours(h, replace(p, availability=1.0)).to_numpy()
    ratio = pd.Series(h["mw"].to_numpy() / np.where(sim > 0, sim, np.nan), index=h.index)
    ok = sim >= min_sim_mw
    return ratio[ok].groupby(h.loc[ok, "market_day"]).median().rename("availability_index")


@dataclass(frozen=True)
class Step:
    day: date
    before: float
    after: float

    @property
    def change(self) -> float:
        return self.after / self.before - 1


def detect_steps(index: pd.Series, window: int = 14, min_change: float = 0.15) -> list[Step]:
    """Дати стрибків рівня в щоденному індексі (вікна по `window` днів з даними)."""
    s = index.dropna().sort_index()
    vals = s.to_numpy()
    n = len(vals)
    score = np.full(n, 0.0)
    for i in range(window, n - window + 1):
        before = np.median(vals[i - window : i])
        after = np.median(vals[i : i + window])
        score[i] = np.log(after / before) if before > 0 and after > 0 else 0.0
    threshold = np.log1p(min_change)
    steps: list[Step] = []
    i = 0
    while i < n:
        if abs(score[i]) >= threshold:
            # найсильніша точка в цьому кластері
            j = i
            while j < n and abs(score[j]) >= threshold and np.sign(score[j]) == np.sign(score[i]):
                j += 1
            k = i + int(np.argmax(np.abs(score[i:j])))
            steps.append(
                Step(
                    day=s.index[k],
                    before=float(np.median(vals[k - window : k])),
                    after=float(np.median(vals[k : k + window])),
                )
            )
            i = j
        else:
            i += 1
    return steps
