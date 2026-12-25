"""Tests for the fit_method optimizer-method passthrough."""

import logging

from numpy import isfinite
from numpy.random import default_rng
from pandas import Series, date_range
from scipy.stats import fisk, gamma, norm

from spei import SI
from spei.dist import Dist

FIT_METHODS = ["MLE", "MM", "L-BFGS-B", "Nelder-Mead"]


def _spei_warnings(caplog) -> list[str]:
    """WARNING messages logged on the spei.dist logger."""
    return [
        r.getMessage()
        for r in caplog.records
        if r.name == "spei.dist" and r.levelname == "WARNING"
    ]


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


def test_fit_method_lbfgsb_near_normal_logs_warning(caplog) -> None:
    """On near-normal data the basic L-BFGS-B gamma fit goes wrong (without
    bounds it does not fix the #113 stall); the problem is visible as a
    WARNING on the spei.dist logger."""
    data = Series(default_rng(0).normal(100, 5, 200))
    with caplog.at_level(logging.WARNING, logger="spei.dist"):
        Dist(data, dist=gamma, fit_method="L-BFGS-B")
    assert any("L-BFGS-B" in m for m in _spei_warnings(caplog))


def test_fit_method_lbfgsb_constant_series() -> None:
    """A constant series does not crash the optimizer path; the raw result
    has finite parameters. Norm is used because gamma is degenerate on
    constant data (even the plain MLE fit raises there)."""
    data = Series([5.0] * 50)
    fitted = Dist(data, dist=norm, fit_method="L-BFGS-B")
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


def test_fit_method_lbfgsb_norm_logs_warning(caplog) -> None:
    """Without bounds the basic L-BFGS-B fit diverges even for norm data
    (loc far from the mean); the problem is logged as a WARNING."""
    data = Series(default_rng(42).normal(100, 5, 200))
    with caplog.at_level(logging.WARNING, logger="spei.dist"):
        Dist(data, dist=norm, fit_method="L-BFGS-B")
    assert any("L-BFGS-B" in m for m in _spei_warnings(caplog))


def test_fit_method_lbfgsb_negative_data_logs_warning(caplog) -> None:
    """With loc started at 0 on data containing negative values, the NLL is
    infinite at the starting point and the fit violates the support; the
    problem is logged as a WARNING."""
    data = Series(default_rng(42).gamma(2.0, 3.0, 200) - 10.0)
    assert float(data.min()) < 0
    with caplog.at_level(logging.WARNING, logger="spei.dist"):
        Dist(data, dist=fisk, fit_method="L-BFGS-B")
    assert any("L-BFGS-B" in m for m in _spei_warnings(caplog))


def test_fit_method_mm_invalid_params_logs_warning(caplog) -> None:
    """MM can silently return invalid parameters (a negative scale) on
    near-normal data; this is logged as a WARNING."""
    data = Series(default_rng(0).normal(100, 5, 200))
    with caplog.at_level(logging.WARNING, logger="spei.dist"):
        Dist(data, dist=gamma, fit_method="MM")
    assert any("Method of moments" in m for m in _spei_warnings(caplog))


def test_fit_method_cobyla_infinite_ll_logs_warning(caplog) -> None:
    """COBYLA can report success=True with finite parameters while the
    log-likelihood at the result is -inf (support violation); the NLL check
    in the warning condition catches this case."""
    data = Series(default_rng(42).gamma(2.0, 3.0, 200) - 10.0)
    with caplog.at_level(logging.WARNING, logger="spei.dist"):
        Dist(data, dist=fisk, fit_method="COBYLA")
    assert any("COBYLA" in m for m in _spei_warnings(caplog))


def test_fit_dist_logs_debug(caplog) -> None:
    """Fit results are logged at DEBUG level on the spei.dist logger."""
    data = Series(default_rng(42).gamma(2.0, 3.0, 200))
    with caplog.at_level(logging.DEBUG, logger="spei.dist"):
        Dist(data, dist=gamma, fit_method="L-BFGS-B")
    records = [r for r in caplog.records if r.name == "spei.dist"]
    assert records, "Expected DEBUG records from the spei.dist logger"
    assert all(r.levelname == "DEBUG" for r in records)
    assert "L-BFGS-B" in caplog.text
