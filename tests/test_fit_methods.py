"""Tests for the fit_method optimizer-method passthrough.

Covers both the synthetic issue #113 scenario (near-normal gamma data) and
the real-data De Bilt SPI-3 benchmark. To assess additional scipy.optimize
minimize methods later, append them to EXTRA_MINIMIZE_METHODS below and run
only those tests with e.g.  pytest tests/test_fit_methods.py -k extra
"""

import logging
from pathlib import Path

import numpy as np
import pandas as pd
from numpy import isfinite
from numpy.random import default_rng
from pandas import Series, date_range
from scipy.stats import fisk, gamma, norm

from spei import SI
from spei._typing import FitMethod
from spei.dist import Dist

# Optimizer methods still in the FitMethod Literal (src/spei/_typing.py),
# plus any extra methods to assess separately (not in the Literal).
FIT_METHODS = list(FitMethod.__args__)  # type: ignore[attr-defined]
EXTRA_MINIMIZE_METHODS: list[str] = []
MINIMIZE_METHODS = [x for x in FIT_METHODS if x not in ("MLE", "MM")]
ALL_MINIMIZE_METHODS = MINIMIZE_METHODS + EXTRA_MINIMIZE_METHODS

DATA = Path(__file__).parent / "data/B11C0329_EAGMARYP.csv"


def _spei_warnings(caplog) -> list[str]:
    """WARNING messages logged on the spei.dist logger."""
    return [
        r.getMessage()
        for r in caplog.records
        if r.name == "spei.dist" and r.levelname == "WARNING"
    ]


def _loglik(dist, x, fitted) -> float:
    return float(
        dist.logpdf(x, *(fitted.pars or []), loc=fitted.loc, scale=fitted.scale).sum()
    )


def _debilt_spi3_feb(window: int = 70) -> Series:
    """De Bilt SPI-3 February group that reproduces issue #113 (MLE stalls ~2275
    log-likelihood units below the normal fit with a 70-year window)."""
    df = pd.read_csv(DATA, index_col=0, parse_dates=True, sep=";")
    prec = df["Prec [m/d] 081_JOURE"].dropna().multiply(1e3)
    spi3 = prec.rolling(90, min_periods=90).sum().dropna()
    sub = spi3.loc[spi3.index.year < spi3.index.year[0] + window]
    return sub[sub.index.month == 2].dropna()


def test_fit_methods_run_gamma() -> None:
    """Each fit method runs on gamma data and returns finite parameters."""
    data = Series(default_rng(42).gamma(2.0, 3.0, 200))
    for fit_method in FIT_METHODS:
        fitted = Dist(data, dist=gamma, fit_method=fit_method)
        assert fitted.pars is not None, fit_method
        assert all(isfinite(p) for p in (*fitted.pars, fitted.loc, fitted.scale)), (
            fit_method
        )


def test_fit_methods_norm_pars_none() -> None:
    """Norm has no shape parameters, so pars is None for every fit method."""
    data = Series(default_rng(42).normal(100, 5, 200))
    for fit_method in FIT_METHODS:
        fitted = Dist(data, dist=norm, fit_method=fit_method)
        assert fitted.pars is None, fit_method
        assert isfinite(fitted.loc) and isfinite(fitted.scale), fit_method


def test_fit_method_near_normal_beats_mle(caplog) -> None:
    """Synthetic issue #113 scenario: on near-normal data every passthrough
    method must reach at least the MLE fit's log-likelihood (a finite but
    poor local optimum is not acceptable) and log no warnings."""
    data = Series(default_rng(0).normal(100, 5, 200))
    x = np.asarray(data, dtype=float)
    ll_mle = _loglik(gamma, x, Dist(data, dist=gamma, fit_method="MLE"))
    for fit_method in ALL_MINIMIZE_METHODS:
        with caplog.at_level(logging.WARNING, logger="spei.dist"):
            fitted = Dist(data, dist=gamma, fit_method=fit_method)
        assert not _spei_warnings(caplog), fit_method
        assert all(isfinite(p) for p in (*fitted.pars, fitted.loc, fitted.scale)), (
            fit_method
        )
        ll = _loglik(gamma, x, fitted)
        assert ll >= ll_mle - 1e-6, f"{fit_method}: LL {ll:.3f} < MLE {ll_mle:.3f}"


def test_fit_method_debilt_feb70_beats_mle() -> None:
    """Real-data issue #113 regression: De Bilt SPI-3 February group over a
    70-year window, where the default MLE gamma fit stalls far below the
    achievable log-likelihood. Each passthrough method must not do worse
    than MLE."""
    data = _debilt_spi3_feb()
    x = np.asarray(data, dtype=float)
    ll_mle = _loglik(gamma, x, Dist(data, dist=gamma, fit_method="MLE"))
    ll_norm = float(norm.logpdf(x, loc=x.mean(), scale=x.std()).sum())
    assert ll_norm - ll_mle > 1.0, "expected the #113 stall to reproduce here"
    for fit_method in ALL_MINIMIZE_METHODS:
        fitted = Dist(data, dist=gamma, fit_method=fit_method)
        ll = _loglik(gamma, x, fitted)
        assert isfinite(ll), fit_method
        assert ll >= ll_mle - 1e-6, f"{fit_method}: LL {ll:.3f} < MLE {ll_mle:.3f}"


def test_fit_method_cobyla_constant_series() -> None:
    """A constant series does not crash the optimizer path; the raw result
    has finite parameters. Norm is used because gamma is degenerate on
    constant data (even the plain MLE fit raises there)."""
    data = Series([5.0] * 50)
    fitted = Dist(data, dist=norm, fit_method="COBYLA")
    assert fitted.pars is None
    assert isfinite(fitted.loc) and isfinite(fitted.scale)


def test_fit_method_default_mle() -> None:
    """Dist and SI default to the MLE fit method."""
    data = Series(default_rng(42).gamma(2.0, 3.0, 200))
    assert Dist(data, dist=gamma).fit_method == "MLE"
    indexed = Series(
        data.values, index=date_range("2000-01-01", periods=len(data), freq="D")
    )
    assert SI(indexed, dist=gamma, fit_freq="MS").fit_method == "MLE"


def test_fit_method_norm_matches_mle(caplog) -> None:
    """With loc started at the mean, the optimizer fits of norm data
    converge to the MLE optimum (previously they diverged from loc=0)."""
    data = Series(default_rng(42).normal(100, 5, 200))
    *_, loc, scale = norm.fit(data.values, method="MLE")
    ll_mle = norm.logpdf(data.values, loc=loc, scale=scale).sum()
    for fit_method in MINIMIZE_METHODS:
        with caplog.at_level(logging.WARNING, logger="spei.dist"):
            fitted = Dist(data, dist=norm, fit_method=fit_method)
        assert not _spei_warnings(caplog), fit_method
        ll = norm.logpdf(data.values, loc=fitted.loc, scale=fitted.scale).sum()
        assert isfinite(ll), fit_method
        assert abs(ll - ll_mle) < 1e-3, fit_method


def test_fit_method_negative_data_now_valid(caplog) -> None:
    """With loc started below the support boundary, Nelder-Mead and COBYLA
    produce valid fisk fits on negative-valued data (previously the NLL was
    infinite at loc=0 and the optimizers returned nan / -inf log-likelihood).
    SLSQP still fails here, see the warning test below."""
    data = Series(default_rng(42).gamma(2.0, 3.0, 200) - 10.0)
    assert float(data.min()) < 0
    for fit_method in ["Nelder-Mead", "COBYLA"]:
        with caplog.at_level(logging.WARNING, logger="spei.dist"):
            fitted = Dist(data, dist=fisk, fit_method=fit_method)
        assert not _spei_warnings(caplog), fit_method
        assert all(isfinite(p) for p in (*fitted.pars, fitted.loc, fitted.scale))
        assert fitted.loc < float(data.min())
        ll = fisk.logpdf(
            data.values, *fitted.pars, loc=fitted.loc, scale=fitted.scale
        ).sum()
        assert isfinite(ll), fit_method


def test_fit_method_slsqp_negative_data_logs_warning(caplog) -> None:
    """SLSQP still fails on negative-valued data even with the improved
    start (the log-likelihood at the result is -inf); the problem is logged
    as a WARNING."""
    data = Series(default_rng(42).gamma(2.0, 3.0, 200) - 10.0)
    with caplog.at_level(logging.WARNING, logger="spei.dist"):
        Dist(data, dist=fisk, fit_method="SLSQP")
    assert any("SLSQP" in m for m in _spei_warnings(caplog))


def test_fit_method_mm_invalid_params_logs_warning(caplog) -> None:
    """MM can silently return invalid parameters (a negative scale) on
    near-normal data; this is logged as a WARNING."""
    data = Series(default_rng(0).normal(100, 5, 200))
    with caplog.at_level(logging.WARNING, logger="spei.dist"):
        Dist(data, dist=gamma, fit_method="MM")
    assert any("Method of moments" in m for m in _spei_warnings(caplog))


def test_fit_dist_logs_debug(caplog) -> None:
    """Fit results are logged at DEBUG level on the spei.dist logger."""
    data = Series(default_rng(42).gamma(2.0, 3.0, 200))
    with caplog.at_level(logging.DEBUG, logger="spei.dist"):
        Dist(data, dist=gamma, fit_method="COBYLA")
    records = [r for r in caplog.records if r.name == "spei.dist"]
    assert records, "Expected DEBUG records from the spei.dist logger"
    assert all(r.levelname == "DEBUG" for r in records)
    assert "COBYLA" in caplog.text
