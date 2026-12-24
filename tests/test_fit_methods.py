"""Tests for the fit_method optimizer-method passthrough."""

from numpy import isfinite
from numpy.random import default_rng
from pandas import Series, date_range
from scipy.stats import fisk, gamma, norm

from spei import SI
from spei.dist import Dist

FIT_METHODS = ["MLE", "MM", "L-BFGS-B", "Nelder-Mead"]
OPTIMIZER_METHODS = ["L-BFGS-B", "Nelder-Mead", "Powell", "CG", "BFGS", "SLSQP"]


def _gamma_loglik(data: Series, fitted: Dist) -> float:
    if fitted.pars is not None:
        return float(
            gamma.logpdf(
                data.values, *fitted.pars, loc=fitted.loc, scale=fitted.scale
            ).sum()
        )
    return float(gamma.logpdf(data.values, loc=fitted.loc, scale=fitted.scale).sum())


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


def test_fit_method_lbfgsb_near_normal() -> None:
    """Regression test for #113: on near-normal data the L-BFGS-B gamma fit
    reaches a log-likelihood at least as high as the plain MLE fit, which can
    stall far below the achievable optimum."""
    data = Series(default_rng(0).normal(100, 5, 200))
    ll_lbfgsb = _gamma_loglik(data, Dist(data, dist=gamma, fit_method="L-BFGS-B"))
    ll_mle = _gamma_loglik(data, Dist(data, dist=gamma, fit_method="MLE"))
    assert ll_lbfgsb >= ll_mle, (
        f"L-BFGS-B log-likelihood {ll_lbfgsb} should be >= MLE {ll_mle}"
    )


def test_fit_method_lbfgsb_constant_series() -> None:
    """A constant series does not crash the optimizer path; the fit falls back
    and returns finite parameters. Norm is used because gamma is degenerate on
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


def test_optimizer_methods_not_worse_than_mle() -> None:
    """An optimizer method never returns a worse fit than the plain MLE fit
    (the better log-likelihood of both is kept)."""
    data = Series(default_rng(0).normal(100, 5, 200))
    ll_mle = _gamma_loglik(data, Dist(data, dist=gamma, fit_method="MLE"))
    for fit_method in OPTIMIZER_METHODS:
        ll = _gamma_loglik(data, Dist(data, dist=gamma, fit_method=fit_method))
        assert ll >= ll_mle - 1e-6, f"{fit_method}: {ll} < MLE {ll_mle}"


def test_fit_method_lbfgsb_norm_loc() -> None:
    """The loc cap only applies to distributions with a loc-dependent lower
    support bound; for norm (full real support) the optimum loc (the mean)
    exceeds min(data) and must remain reachable."""
    data = Series(default_rng(42).normal(100, 5, 200))
    fitted = Dist(data, dist=norm, fit_method="L-BFGS-B")
    assert abs(fitted.loc - float(data.mean())) < 0.5


def test_fit_method_lbfgsb_negative_data() -> None:
    """The optimizer path engages on data containing negative values: loc is
    started below min(data) so the NLL is finite at the starting point."""
    data = Series(default_rng(42).gamma(2.0, 3.0, 200) - 10.0)
    assert float(data.min()) < 0
    fitted = Dist(data, dist=fisk, fit_method="L-BFGS-B")
    assert fitted.pars is not None
    assert all(isfinite(p) for p in (*fitted.pars, fitted.loc, fitted.scale))
    assert fitted.loc < float(data.min())
