"""Module for fitting distributions to data and performing statistical tests."""

import logging
from dataclasses import dataclass, field
from functools import partial
from typing import Literal

import numpy as np
from numpy import isfinite, std
from pandas import Series
from scipy.optimize import minimize
from scipy.stats import kstest

from ._typing import ContinuousDist, FitMethod

# scipy.optimize.minimize methods that accept bounds.
_BOUNDED_METHODS = {
    "L-BFGS-B",
    "TNC",
    "SLSQP",
    "trust-constr",
    "Nelder-Mead",
    "Powell",
}

logger = logging.getLogger(__name__)


@dataclass
class Dist:
    """Represents a distribution associated with data.

    Parameters
    ----------
    data : Series
        The input data for fitting the distribution.
    dist : ContinuousDist
        The SciPy continuous distribution associated to be fitted.
    prob_zero : bool, default=False
        Flag indicating whether the probability of zero values in the series is
        calculated by the occurence.
    data_window : Optional[Series], default=None
        Subset of data for fitting more data (if provided).
    loc : float
        Location of the distribution
    scale : float
        Scale of the distribution
    pars : Optional[List[float]]
        Attribute storing additional distribution parameters (if applicable).
    p0 : float
        The probability of zero values in the data. Only calculated if prob_zero=True.
    fit_method : FitMethod, default="MLE"
        The method used for fitting the distribution. The default is "MLE"
        (Maximum Likelihood Estimate); "MM" (Method of Moments) is also
        available. Any other value is passed as method= to
        scipy.optimize.minimize.

    Notes
    -----
    The `fit_dist` method uses the `dist.fit` function from Scipy to estimate
    distribution parameters. If the fitted distribution requires additional
    parameters beyond `loc` and `scale`, they are stored in the `pars` attribute.
    Fit results are logged at DEBUG level on the "spei.dist" logger.

    """

    data: Series = field(init=True, repr=False)
    dist: ContinuousDist
    loc: float = field(init=False, repr=True)
    scale: float = field(init=False, repr=True)
    pars: list[float] | None = field(init=False, repr=False)
    prob_zero: bool = field(default=False, init=True, repr=False)
    p0: float = field(default=0.0, init=False, repr=False)
    data_window: Series | None = field(default=None, init=True, repr=False)
    fit_method: FitMethod = field(default="MLE", init=True, repr=False)

    def __post_init__(self):
        """Post initializes the Dist class by fitting the distribution."""
        data_fit = self.data_window if self.data_window is not None else self.data
        pars, loc, scale = self.fit_dist(
            data=data_fit, dist=self.dist, fit_method=self.fit_method
        )
        self.loc = loc
        self.scale = scale
        self.pars = pars

        if self.prob_zero:
            self.p0 = (data_fit == 0.0).sum() / len(data_fit)

    @staticmethod
    def fit_dist(
        data: Series,
        dist: ContinuousDist,
        fit_method: FitMethod = "MLE",
    ) -> tuple[list[float] | None, float, float]:
        """Fits a Scipy continuous distribution to the data.

        Parameters
        ----------
        data : Series
            The input data for fitting.
        dist : ContinuousDist
            The continuous distribution to be fitted.
        fit_method : FitMethod, optional
            The method used for fitting the distribution. "MLE" (Maximum
            Likelihood Estimate, the default) and "MM" (Method of Moments)
            are passed to Scipy's dist.fit; any other value is passed as
            method= to scipy.optimize.minimize, minimizing the negative
            log-likelihood from a method-of-moments starting point with loc
            started below the data minimum. A finite optimizer result is
            accepted even when the optimizer reports no convergence (e.g.
            maxiter reached); the default "MLE" fit is used as a fallback
            only when the optimization raises an error or returns non-finite
            parameters or an infinite negative log-likelihood. Fit results
            are logged at DEBUG level.

        Returns
        -------
        Tuple
            Tuple containing distribution parameters (pars, loc, scale).

        """
        if fit_method == "MM":
            *pars, loc, scale = dist.fit(data, method="MM")
        elif fit_method == "MLE":
            *pars, loc, scale = dist.fit(
                data,
                scale=std(data),  # initial guess
                method="MLE",
            )
        else:
            x = np.asarray(data, dtype=float)
            n_pars = dist.numargs
            scale0 = std(x)
            x_min = float(np.min(x))
            if n_pars:
                x0_shapes = [(np.mean(x) / scale0) ** 2] * n_pars
            else:
                x0_shapes = []
            # Start loc below the data minimum so the NLL is finite at x0 for
            # distributions with a loc-dependent lower support bound (gamma,
            # fisk, beta, ...), and cap loc at the support boundary for bounded
            # methods so the search cannot wander into the infinite-NLL region.
            # Distributions with full real support (e.g. norm) keep loc
            # unconstrained, since their optimum loc can exceed min(x).
            try:
                lower, _ = dist.support(*x0_shapes)
            except (TypeError, ValueError):
                lower = -np.inf
            if np.isfinite(lower):
                loc_cap = float(np.nextafter(x_min - lower * scale0, -np.inf))
                loc0 = x_min - lower * scale0 - max(scale0, 1e-8)
            else:
                loc_cap = None
                loc0 = 0.0
            x0 = x0_shapes + [loc0, scale0]
            loc_bound = (None, loc_cap) if loc_cap is not None else (None, None)
            bounds = [(1e-8, None)] * n_pars + [loc_bound, (1e-8, None)]

            def nll(theta):
                *shapes, loc, scale = theta
                value = -dist.logpdf(x, *shapes, loc=loc, scale=scale).sum()
                return value if isfinite(value) else np.inf

            kw = {"bounds": bounds} if fit_method in _BOUNDED_METHODS else {}
            try:
                res = minimize(nll, x0, method=fit_method, **kw)
            except ValueError as e:
                logger.debug("Optimizer %r raised: %s", fit_method, e)
                res = None
            if (
                res is not None
                and all(isfinite(v) for v in res.x)
                and isfinite(nll(res.x))
            ):
                # Accept a finite result even when res.success is False
                # (e.g. maxiter reached).
                *pars, loc, scale = res.x
            else:
                logger.debug(
                    "Optimizer %r returned no usable fit; falling back to MLE.",
                    fit_method,
                )
                *pars, loc, scale = dist.fit(
                    data,
                    scale=std(data),  # initial guess
                    method="MLE",
                )
        logger.debug(
            "Fit %s with fit_method=%r: pars=%s, loc=%.6g, scale=%.6g",
            dist.name,
            fit_method,
            [float(p) for p in pars] or None,
            float(loc),
            float(scale),
        )
        return (pars or None), loc, scale

    def cdf(self) -> Series:
        """Compute cumulative density function of a Scipy Continuous Distribution."""
        if self.pars is not None:
            cdf = self.dist.cdf(
                self.data.values, *self.pars, loc=self.loc, scale=self.scale
            )
        else:
            cdf = self.dist.cdf(self.data.values, loc=self.loc, scale=self.scale)

        if self.prob_zero:
            cdf = self.p0 + (1 - self.p0) * cdf
            cdf[self.data == 0.0] = self.p0

        return Series(cdf, index=self.data.index, dtype=float)

    def pdf(self) -> Series:
        """Compute probability density function of a Scipy Continuous Distribution."""
        data_pdf = self.data.sort_values()
        if self.pars is not None:
            pdf = self.dist.pdf(
                data_pdf.values, *self.pars, loc=self.loc, scale=self.scale
            )
        else:
            pdf = self.dist.pdf(data_pdf.values, loc=self.loc, scale=self.scale)

        if self.prob_zero:
            pdf = (1 - self.p0) * pdf
            pdf[self.data == 0.0] = self.p0

        return Series(pdf, index=data_pdf.index, dtype=float)

    def ppf(self, q: float) -> Series:
        """Compute the percent point function (inverse of cdf) at q."""
        if self.pars is not None:
            ppf = self.dist.ppf(q, *self.pars, loc=self.loc, scale=self.scale)
        else:
            ppf = self.dist.ppf(q, loc=self.loc, scale=self.scale)

        return Series(ppf, index=self.data.index, dtype=float)

    def ks_test(
        self,
        method: Literal["auto", "exact", "approx", "asymp"] = "auto",
    ) -> float:
        """Fit a distribution and perform the two-sided Kolmogorov-Smirnov test.

        The two-sided test is usefull to asses the  goodness of fit of a distribution.
        The null hypothesis is that the data and distributions are identical, the
        alternative is that they are not identical.

        Parameters
        ----------
        method : Literal['auto', 'exact', 'approx', 'asymp'], optional
            Defines the distribution used for calculating the p-value. The
            following options are available (default is 'auto'): 'auto' selects
            one of the other options, 'exact' uses the exact distribution of
            test statistic, 'approx' approximates the two-sided probability
            with twice the one-sided probability, 'asymp' uses asymptotic
            distribution of test statistic

        Returns
        -------
        float
            p-value

        References
        ----------
        Onnen, H.: Intro to Probability Distributions and Distribution
        Fitting with Pythons  SciPy, 2021.

        """
        # Create a callable CDF with parameters bound
        # In scipy >= 1.18.0, passing distribution name as string with args
        # no longer works for distributions like norm where loc/scale are
        # keyword-only arguments in the underlying implementation
        if self.pars is not None:
            cdf_func = partial(
                self.dist.cdf, *self.pars, loc=self.loc, scale=self.scale
            )
        else:
            cdf_func = partial(self.dist.cdf, loc=self.loc, scale=self.scale)

        kstest_result = kstest(rvs=self.data, cdf=cdf_func, method=method)
        # rej_h0 = kstest_result.pvalue < alpha
        return kstest_result.pvalue
