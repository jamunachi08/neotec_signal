"""Ledger Pulse: a whole-ledger "turbulence" score.

For each day (or week) we build a vector y_t of net movements per account
group. Against a trailing window we estimate the mean mu and covariance Sigma,
then measure the squared Mahalanobis distance

	d_t = (y_t - mu)' Sigma^-1 (y_t - mu)

Small companies have few observations relative to the number of account
groups, so Sigma is shrunk towards a scaled identity (Ledoit-Wolf, 2004), which
keeps it invertible and stable.

Because d_t is roughly chi-square with k degrees of freedom (k = number of
groups), the score is reported on a 0-100 scale as the percentile of d_t
within the window's own history of distances, and the "driver" of each alert
is the per-group contribution (y - mu)_i * [Sigma^-1 (y - mu)]_i, which sums to d_t.
"""

from __future__ import annotations

import numpy as np


def ledoit_wolf(x: np.ndarray) -> tuple[np.ndarray, float]:
	"""Shrunk covariance of rows-as-observations matrix x (n x k)."""
	n, k = x.shape
	xc = x - x.mean(axis=0)
	s = xc.T @ xc / n
	mu = np.trace(s) / k
	f = mu * np.eye(k)
	d2 = np.sum((s - f) ** 2) / k
	b_bar = 0.0
	for i in range(n):
		row = xc[i:i + 1].T @ xc[i:i + 1]
		b_bar += np.sum((row - s) ** 2)
	b_bar = b_bar / (n * n) / k
	b2 = min(b_bar, d2)
	shrink = b2 / d2 if d2 > 0 else 1.0
	return shrink * f + (1 - shrink) * s, float(shrink)


def mahalanobis(y: np.ndarray, mu: np.ndarray, cov: np.ndarray) -> tuple[float, np.ndarray]:
	diff = y - mu
	inv = np.linalg.pinv(cov)
	w = inv @ diff
	contrib = diff * w
	return float(diff @ w), contrib


def scale_matrix(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
	"""Scale each column by its robust spread (median absolute deviation) so
	large accounts do not dominate. Returns (scaled, scale)."""
	med = np.median(x, axis=0)
	mad = np.median(np.abs(x - med), axis=0) * 1.4826
	std = x.std(axis=0)
	scale = np.where(mad > 0, mad, np.where(std > 0, std, 1.0))
	return x / scale, scale


def pulse_series(matrix, labels, window: int = 120, min_obs: int = 30):
	"""Compute pulse for every row after `min_obs` rows.

	matrix: list of lists (T x k) of movements per group in time order.
	labels: k group names.
	Returns a list (len T) of dicts {index, distance, score, drivers} or None
	for rows without enough history.
	"""
	x = np.asarray(matrix, dtype=float)
	t_len, k = x.shape
	out: list = [None] * t_len
	history: list[float] = []
	for t in range(t_len):
		start = max(0, t - window)
		hist = x[start:t]
		if len(hist) < min_obs:
			continue
		scaled, scale = scale_matrix(hist)
		cov, _ = ledoit_wolf(scaled)
		mu = scaled.mean(axis=0)
		y = x[t] / scale
		dist, contrib = mahalanobis(y, mu, cov)
		# percentile of this distance against previous distances (self-calibrating)
		ref = history[-window:]
		if ref:
			score = 100.0 * sum(1 for h in ref if h <= dist) / (len(ref) + 1)
		else:
			score = 50.0
		history.append(dist)
		total = float(np.sum(np.abs(contrib))) or 1.0
		order = np.argsort(-np.abs(contrib))
		drivers = [{"group": labels[i], "share": float(abs(contrib[i]) / total),
			"direction": "up" if (y[i] - mu[i]) > 0 else "down",
			"movement": float(x[t][i]), "typical": float(mu[i] * scale[i])}
			for i in order[: min(5, k)] if abs(contrib[i]) > 0]
		out[t] = {"index": t, "distance": dist, "score": round(score, 1), "drivers": drivers}
	return out


def level(score: float | None, warn: float = 85.0, alert: float = 95.0) -> str:
	if score is None:
		return "insufficient"
	if score >= alert:
		return "turbulent"
	if score >= warn:
		return "elevated"
	return "calm"
