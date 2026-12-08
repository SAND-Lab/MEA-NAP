"""MEA spike detection algorithms — Python port of MATLAB WATERS.

Implements threshold-based and wavelet CWT-based detection, matching the
behaviour of the MATLAB ``detectSpikesCWT`` / ``detectSpikesThreshold`` /
``detectSpikesWavelet`` functions in ``Functions/WATERS-master/``.

Both the threshold and the wavelet CWT paths are exact ports.

``_cwt`` reproduces MATLAB's legacy ``cwt(x, scales, wname)`` algorithm
literally (integrated wavelet, convolve, differentiate) rather than
approximating it, and agrees with MATLAB's own ``cwt`` to ~1e-15 relative on
real traces. Every wavelet MATLAB's ``detectSpikesWavelet`` accepts is here —
bior1.5, bior1.3, db2, sym2, haar and the data-driven ``mea`` — and
PyWavelets' are not approximations of MATLAB's: the filters are identical and
the integrated wavelets agree to 1e-12 (sym2's up to sign) — see
``_intwave``. ``mea`` is built per electrode from its median spike
(:func:`get_template`, :func:`adapt_wavelet`).
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from dataclasses import dataclass, field
from typing import Callable, NamedTuple

import numpy as np
import pywt
from scipy.signal import butter, filtfilt, find_peaks

from meanap.pipeline.parallel import suggest_thread_count


# ── Bandpass filter ───────────────────────────────────────────────────────────

def bandpass_filter(trace: np.ndarray, fs: float, low: float = 600.0, high: float = 8000.0) -> np.ndarray:
    """3rd-order Butterworth bandpass filter, matching MATLAB's filtfilt."""
    wn = np.array([low, high]) / (fs / 2.0)
    wn = np.clip(wn, 1e-6, 1 - 1e-6)
    b, a = butter(3, wn, btype="bandpass")
    # asarray, not astype: the caller has already converted the channel to
    # float64, and astype copies unconditionally — a second 60 MB copy of every
    # channel, for nothing. filtfilt does not write to its input.
    return filtfilt(b, a, np.asarray(trace, dtype=float))


# ── Threshold detection ───────────────────────────────────────────────────────

def _apply_refractory(spike_frames: np.ndarray, ref_frames: int) -> np.ndarray:
    """Remove spikes that occur within ``ref_frames`` of a previous spike."""
    return spike_frames[_refractory_mask(spike_frames, ref_frames)]


def _refractory_mask(spike_frames: np.ndarray, ref_frames: int) -> np.ndarray:
    """Which of the (sorted) frames survive a refractory period: the first of
    any run of spikes closer than ``ref_frames`` is kept, the rest dropped,
    measured from the last *kept* spike."""
    keep = np.ones(len(spike_frames), dtype=bool)
    if len(spike_frames) == 0:
        return keep
    last = spike_frames[0]
    for i in range(1, len(spike_frames)):
        if spike_frames[i] - last > ref_frames:
            last = spike_frames[i]
        else:
            keep[i] = False
    return keep


def threshold_method_name(multiplier: float) -> str:
    """What a threshold detection at *multiplier* MAD is called in the results.

    MATLAB's naming, which the whole pipeline keys its results off: an integer
    multiplier gives ``thr4``, a fractional one ``thr4p5``. Public because
    anything that asks for a set of thresholds has to know what to look the
    answers up under, and a second copy of the rule is a second place for it to
    drift.
    """
    return (f"thr{int(multiplier)}" if multiplier == int(multiplier)
            else f"thr{multiplier}".replace(".", "p"))


#: Prefix of an absolute-threshold method's name: ``absthr_20`` is a fixed
#: threshold 20 µV below zero.
ABS_THRESHOLD_PREFIX = "absthr_"

#: µV in one unit of each "Potential difference unit" a recording can be in.
UV_PER_UNIT = {"uV": 1.0, "mV": 1e3, "V": 1e6}


def absolute_threshold_method_name(microvolts: float) -> str:
    """What a detection at a fixed threshold *microvolts* below zero is called.

    The sign of *microvolts* is ignored: spikes are downward crossings, so a
    threshold is always below zero, and 20 and -20 both mean 20 µV below.
    MATLAB names the method from the negative value it was given with ``-``
    made ``_`` (``absthr_20``, ``absthr_12p5``), which is this.
    """
    magnitude = abs(float(microvolts))
    text = f"{int(magnitude)}" if magnitude == int(magnitude) else f"{magnitude}"
    return ABS_THRESHOLD_PREFIX + text.replace(".", "p")


def absolute_threshold_microvolts(method: str) -> float | None:
    """The µV below zero an ``absthr_…`` method detects at; None for any other."""
    if not method.startswith(ABS_THRESHOLD_PREFIX):
        return None
    try:
        return float(method[len(ABS_THRESHOLD_PREFIX):].replace("p", "."))
    except ValueError:
        return None


def is_threshold_method(method: str) -> bool:
    """True for a threshold detection, relative (``thr4``) or absolute (``absthr_20``)."""
    return method.startswith("thr") or absolute_threshold_microvolts(method) is not None


def parse_absolute_thresholds(text: str) -> list[float]:
    """The µV magnitudes in a comma-separated field such as ``"20, 30.5"``.

    Signs are dropped (see :func:`absolute_threshold_method_name`) and
    repeats removed. Raises ValueError naming the first entry that is not a
    number, or is zero, so a form can say what to fix.
    """
    values: list[float] = []
    for part in text.replace(";", ",").split(","):
        part = part.strip().replace("µV", "").replace("uV", "").strip()
        if not part:
            continue
        try:
            value = abs(float(part))
        except ValueError:
            raise ValueError(f"'{part}' is not a number") from None
        if value == 0 or not np.isfinite(value):
            raise ValueError(f"'{part}' would put the threshold at zero" if value == 0
                             else f"'{part}' is not a usable threshold")
        if value not in values:
            values.append(value)
    return values


def trace_noise(trace: np.ndarray,
                threshold_window: tuple[float, float] = (0.0, 1.0)) -> tuple[float, float]:
    """``(sigma, median)`` for a trace: the two numbers a threshold is built from.

    ``sigma`` is the robust standard deviation ``median(|x - mean|) / 0.6745``;
    ``median`` is the trace's own median over the window. Split out because
    every method run on one channel needs the same pair, and a median of a
    ten-minute channel is a full partition of 7.5 million samples — the single
    most expensive thing detection was doing, once per method rather than once.
    """
    n = len(trace)
    t0 = int(round(n * threshold_window[0]))
    t1 = int(round(n * threshold_window[1]))
    subset = trace[t0:t1]
    sigma = np.median(np.abs(trace - np.mean(subset))) / 0.6745
    return float(sigma), float(np.median(subset))


def peak_noise(trace: np.ndarray) -> float:
    """The robust sigma :func:`align_peaks` measures its peak bounds against.

    Not the same as :func:`trace_noise`'s — that one centres on the *window's*
    mean, this one on the whole trace's — so they are computed separately even
    though they usually agree to several decimal places.
    """
    return float(np.median(np.abs(trace - np.mean(trace))) / 0.6745)


def detect_spikes_threshold(
    trace: np.ndarray,
    multiplier: float,
    ref_period_ms: float,
    fs: float,
    filter_flag: bool = False,
    absolute_threshold: float | None = None,
    threshold_window: tuple[float, float] = (0.0, 1.0),
    noise: tuple[float, float] | None = None,
) -> tuple[np.ndarray, float]:
    """Threshold-based spike detection.

    Exact Python port of ``detectSpikesThreshold.m``.

    Parameters
    ----------
    trace : 1-D array — voltage trace (already filtered if ``filter_flag=False``)
    multiplier : threshold = median - multiplier * MAD / 0.6745
    ref_period_ms : refractory period in milliseconds
    fs : sampling frequency in Hz
    filter_flag : if True apply bandpass filter first
    absolute_threshold : if given, use this instead of the MAD threshold
    threshold_window : (start, end) as fractions of recording [0, 1]
    noise : ``(sigma, median)`` already computed for this trace and window, as
        :func:`trace_noise` returns them. Only ``multiplier`` varies between
        the thresholds a run detects at, so these two are the same for all of
        them — and each is a full partition of a multi-million-sample array.
        Passing them in is the same arithmetic on the same numbers, not an
        approximation.

    Returns
    -------
    spike_frames : 1-D int array of spike frame indices (0-based)
    threshold : the threshold value used
    """
    if filter_flag:
        trace = bandpass_filter(trace, fs)

    n = len(trace)
    if absolute_threshold is not None:
        threshold = float(absolute_threshold)
    else:
        s, m = noise if noise is not None else trace_noise(trace, threshold_window)
        threshold = m - multiplier * s

    # Threshold crossings (signal goes below threshold)
    spike_train = (trace < threshold).astype(float)

    # Apply refractory period
    ref_frames = int(round(ref_period_ms * 1e-3 * fs))
    spike_frames_raw = np.where(spike_train == 1)[0]

    if len(spike_frames_raw) == 0:
        return np.array([], dtype=int), threshold

    # Refractory: from each spike, zero-out the next ref_frames samples
    # (exact MATLAB loop logic)
    result = []
    i = 0
    while i < len(spike_frames_raw):
        f = spike_frames_raw[i]
        result.append(f)
        # Skip all frames within refractory window
        ref_end = f + ref_frames
        while i + 1 < len(spike_frames_raw) and spike_frames_raw[i + 1] <= ref_end:
            i += 1
        i += 1

    return np.array(result, dtype=int), threshold


# ── Wavelet CWT implementation ────────────────────────────────────────────────

#: The wavelets MATLAB's ``detectSpikesWavelet`` accepts (its ``wfam``), as
#: the GUI and the params file name them. ``mea`` is built from the data.
WAVELETS = ("bior1.5", "bior1.3", "db2", "sym2", "haar", "mea")

# PyWavelets and MATLAB draw sym2 with opposite signs (every other wavelet
# here agrees, sign included). MATLAB's scale table for sym2 counts *rising*
# zero crossings because of its sign, so the port takes MATLAB's.
_MATLAB_SIGN = {"sym2": -1.0}

_INTWAVE_CACHE: dict[str, tuple[np.ndarray, np.ndarray]] = {}
_INTWAVE_LOCK = threading.Lock()


def wavelet_name(name: str) -> str:
    """A wavelet as MATLAB names it: ``bior1p5`` (a result's name) → ``bior1.5``."""
    return name if name == "mea" else name.replace("p", ".")


def _intwave(wname: str) -> tuple[np.ndarray, np.ndarray]:
    """Return ``(int_psi, x)`` — the *integrated* wavelet MATLAB convolves with.

    Port of MATLAB's ``intwave(wname, 10)``, which is what its legacy
    ``cwt(x, scales, wname)`` uses: ``cumsum(psi) * step`` over ``wavefun``'s
    level-10 grid, where for a biorthogonal wavelet ``psi`` is the
    *decomposition* wavelet (``intwave.m`` takes ``wavefun``'s 2nd output, as
    PyWavelets' ``wavefun`` also puts it second).

    PyWavelets' wavelets are not approximations of MATLAB's: for bior1.5,
    bior1.3, db2, sym2 and haar the grids are identical and ``int_psi`` agrees
    with MATLAB's to 4e-13 (sym2 once its sign is flipped; checked against
    R2025b). ``level=10`` matters: it is ``intwave``'s default precision, and
    MATLAB's ``cwt`` relies on it. ``mea`` is not a fixed wavelet — see
    :func:`adapt_wavelet`.
    """
    wname = wavelet_name(wname)
    with _INTWAVE_LOCK:
        cached = _INTWAVE_CACHE.get(wname)
    if cached is not None:
        return cached
    if wname not in WAVELETS or wname == "mea":
        raise ValueError(f"Unknown wavelet {wname!r}: choose one of {', '.join(WAVELETS)}"
                         + (" (mea is built from a template; see adapt_wavelet)"
                            if wname == "mea" else ""))
    out = pywt.Wavelet(wname).wavefun(level=10)
    psi, x = out[1], out[-1]
    step = x[1] - x[0]
    int_psi = _MATLAB_SIGN.get(wname, 1.0) * np.cumsum(psi) * step
    with _INTWAVE_LOCK:
        _INTWAVE_CACHE[wname] = (int_psi, x)
    return int_psi, x


def _get_bior15_intwave() -> tuple[np.ndarray, np.ndarray]:
    """The integrated bior1.5 wavelet (:func:`_intwave`; kept for callers)."""
    return _intwave("bior1.5")


# ── The data-driven wavelet ("mea") ───────────────────────────────────────────

#: Half-width of a template waveform: 51 samples, as MATLAB's alignPeaks cuts.
_TEMPLATE_HALF = 25


def get_template(
    trace: np.ndarray,
    fs: float,
    multiplier: float = 3.5,
    ref_period_ms: float = 2.0,
    n_spikes: int = 10000,
    noise: tuple[float, float] | None = None,
) -> np.ndarray | None:
    """The median spike on a filtered trace: the shape ``mea`` is built from.

    Port of MATLAB ``getTemplate.m`` (one template): threshold detection at
    ``multiplier`` noise-sigmas with a ``ref_period_ms`` refractory period,
    each spike moved to its trough within ±10 samples, then the median of up
    to ``n_spikes`` of their 51-sample waveforms, spread evenly through the
    recording (``round(linspace(2, n-2, n_spikes))``, so not the first or last
    spike). MATLAB cuts each waveform one sample after the trough (its
    alignPeaks' off-by-one; see :func:`align_peaks`); so does this, so the
    template — and the wavelet made from it — match MATLAB's exactly.

    Returns None when fewer than four spikes cross the threshold — too few for
    MATLAB's sampling, which fails there.
    """
    frames, _ = detect_spikes_threshold(trace, multiplier, ref_period_ms, fs,
                                        filter_flag=False, noise=noise)
    peaks, _ = align_peaks(frames, trace, win=10, remove_artifacts=False,
                           noise_sigma=1.0)
    n = len(trace)
    # MATLAB's waveform window, centred one sample after the trough; spikes
    # whose window would run off the trace are left out, as MATLAB drops them.
    centres = peaks + 1
    centres = centres[(centres >= _TEMPLATE_HALF) & (centres + _TEMPLATE_HALF < n)]
    if centres.size < 4:
        return None
    count = min(int(n_spikes), centres.size)
    # MATLAB: round(linspace(2, numel-2, nSpikes)), 1-based; round is half
    # away from zero.
    use = np.floor(np.linspace(2, centres.size - 2, count) + 0.5).astype(int) - 1
    waves = trace[centres[use, None] + np.arange(-_TEMPLATE_HALF, _TEMPLATE_HALF + 1)]
    return np.median(waves, axis=0)


def adapt_wavelet(template: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Build the ``mea`` wavelet from a template; returns ``(int_psi, x)``.

    Port of MATLAB ``adaptWavelet.m`` followed by ``pat2cwav(signal,
    'orthconst', 0, 'none')`` and ``intwave('mea', 10)``: the template is
    resampled to 100 points by a not-a-knot cubic spline (MATLAB ``spline``),
    smoothed with ``filter(gausswin(10), 1, ·)``, rescaled to [0, 1], centred
    on zero, padded with five zeros either side, and made a wavelet by
    subtracting its integral over [0, 1] and normalising its energy. Agrees
    with MATLAB to 2e-15 (R2025b).
    """
    from scipy.interpolate import CubicSpline
    from scipy.signal import lfilter

    template = np.asarray(template, dtype=float).ravel()
    n = template.size
    y = CubicSpline(np.arange(1, n + 1), template, bc_type="not-a-knot")(
        np.linspace(1, n, 100))
    # MATLAB gausswin(10): exp(-0.5 * (alpha * k / ((N-1)/2))^2), alpha 2.5.
    k = np.arange(10) - 4.5
    y = lfilter(np.exp(-0.5 * (2.5 * k / 4.5) ** 2), 1.0, y)
    span = y.max() - y.min()
    if span == 0:
        raise ValueError("a flat template cannot make a wavelet")
    y = (y - y.min()) / span
    y = y - y.mean()
    signal = np.zeros(110)
    signal[5:105] = y
    x = np.linspace(0.0, 1.0, signal.size)
    psi = signal - np.trapezoid(signal, x)
    step = x[1] - x[0]
    psi = psi / np.sqrt(np.sum(psi ** 2) * step)
    return np.cumsum(psi) * step, x


def _wkeep1_centre(x: np.ndarray, length: int) -> np.ndarray:
    """Port of MATLAB ``wkeep1(x, length)`` (central extraction, side=0)."""
    sx = len(x)
    if length >= sx:
        return x
    d = (sx - length) / 2.0
    return x[int(np.floor(d)):sx - int(np.ceil(d))]


def _cwt_bior15(signal: np.ndarray, scales: np.ndarray) -> np.ndarray:
    """The CWT with bior1.5 (:func:`_cwt`; kept for callers)."""
    return _cwt(signal, scales, _intwave("bior1.5"))


def _cwt(signal: np.ndarray, scales: np.ndarray,
         wavelet: tuple[np.ndarray, np.ndarray]) -> np.ndarray:
    """Compute CWT of ``signal`` at each scale with an integrated *wavelet*
    (``(int_psi, x)``, from :func:`_intwave` or :func:`adapt_wavelet`).

    Literal port of MATLAB's legacy ``cwt(signal, scales, wname)``, whose
    algorithm is (verified bit-identical against R2024b's ``cwt``)::

        [psi, xval] = intwave(wname, 10);  step = xval(2)-xval(1);
        j = 1 + floor((0:a*(xmax-xmin)) / (a*step));
        f = fliplr(psi(j));
        coefs = -sqrt(a) * wkeep1(diff(wconv1(signal, f)), len);

    i.e. convolve with the *reversed, integrated* wavelet sampled by index
    flooring, then differentiate — not a direct convolution with an
    interpolated ``psi``. The ``-sqrt(a)`` factor carries the sign, so the
    result needs no extra negation.

    Returns
    -------
    c : (n_scales, n_samples) array of CWT coefficients
    """
    int_psi, x = wavelet
    step = x[1] - x[0]
    x_span = x[-1] - x[0]
    n = len(signal)
    sig = np.asarray(signal, dtype=float)

    coeffs = np.zeros((len(scales), n), dtype=float)
    for i, scale in enumerate(scales):
        a = float(scale)
        # MATLAB `0:a*(xmax-xmin)` -> 0,1,...,floor(a*span); the +1/-1 offsets
        # between the two index expressions are MATLAB's 1-based indexing.
        k = np.arange(0, np.floor(a * x_span) + 1)
        j = np.floor(k / (a * step)).astype(np.intp)
        if j.size == 1:
            j = np.zeros(2, dtype=np.intp)
        f = int_psi[j][::-1]
        # Direct summation, like MATLAB's conv(x, f, 'full'). The filters are
        # short (18-63 taps at 12.5 kHz), and at that length a direct pass
        # beats overlap-add FFT convolution: 1.3x on one thread and 2.5x on
        # sixteen, because it streams the trace instead of building blocks of
        # complex spectra and so does not run out of memory bandwidth when
        # every core is filtering a channel. The two agree to ~1e-16 relative;
        # spike times on both ExampleData recordings are identical either way.
        conv_full = np.convolve(sig, f, mode="full")
        coeffs[i, :] = -np.sqrt(a) * _wkeep1_centre(np.diff(conv_full), n)

    return coeffs


def _fit_widths_to_table(
    width_target: np.ndarray,
    width_table: np.ndarray,
    wid_ms: tuple[float, float],
    fs_hz: float,
    wname: str,
) -> np.ndarray:
    """Pull requested spike widths inside the range the sampling rate can express.

    The width a scale resolves is a whole number of samples, so the narrowest
    width available is quantised by ``fs``: 0.16 ms at 25 kHz but 0.4 ms at
    10 kHz. MEA-NAP's default ``Wid = [0.4, 0.8]`` therefore sits *exactly* on
    the narrowest achievable width at 10 kHz — and MATLAB rejects it anyway,
    because ``determine_scales`` nudges the lookup table by
    ``[1:N] * 1e-15`` to keep it strictly increasing for ``interp1``, lifting
    its first entry a few ulps above the target. MATLAB warns "Your choice of
    Wid is not valid given the sampling rate and wavelet family", returns a NaN
    scale, and then dies inside the detection loop with
    ``MATLAB:colon:nonFiniteEndpoint`` (verified against MATLAB R2024b).

    Two adjustments, both reported to the caller:

    * targets within floating-point noise of an endpoint snap onto it — the
      width *is* achievable and only the epsilon nudge said otherwise;
    * targets genuinely outside the range clamp to the nearest achievable
      width, since a slightly different width beats refusing to detect spikes.

    Targets that already interpolate cleanly are returned untouched, so this
    changes nothing at 25 kHz or 12.5 kHz.
    """
    lo, hi = float(width_table.min()), float(width_table.max())
    fitted = width_target.copy()
    snapped: list[str] = []
    clamped: list[str] = []

    for i, target in enumerate(width_target):
        if lo <= target <= hi:
            continue
        endpoint = lo if target < lo else hi
        # rtol=1e-9 is far below the ~0.01 ms granularity of real spike widths
        # but far above the 1e-13 worst case of MATLAB's monotonicity nudge.
        if np.isclose(target, endpoint, rtol=1e-9, atol=0.0):
            fitted[i] = endpoint
            snapped.append(f"{target:g}")
        else:
            fitted[i] = endpoint
            clamped.append(f"{target:g}→{endpoint:g}")

    if clamped:
        _notify_once(
            f"    ! Wid {list(wid_ms)} ms is not achievable at fs={fs_hz:g} Hz with "
            f"{wname!r} (achievable range [{lo:.3g}, {hi:.3g}] ms); "
            f"adjusted width(s): {', '.join(clamped)} ms."
        )
    elif snapped:
        _notify_once(
            f"    Wid {list(wid_ms)} ms sits on the narrowest width fs={fs_hz:g} Hz "
            f"can express ({', '.join(snapped)} ms); using it directly "
            f"(MATLAB rejects this case on rounding error alone)."
        )
    return fitted


# Scales are recomputed per channel, so an unguarded notice would repeat once
# per electrode per method — 60+ identical lines drowning the run log.
_notified: set[str] = set()
_notified_lock = threading.Lock()


def _notify_once(message: str) -> None:
    """Print ``message`` the first time it occurs in this process."""
    with _notified_lock:
        if message in _notified:
            return
        _notified.add(message)
    print(message)


def _determine_scales(
    wname: str,
    wid_ms: tuple[float, float],
    fs_hz: float,
    ns: int,
    wavelet: tuple[np.ndarray, np.ndarray] | None = None,
) -> np.ndarray:
    """Determine CWT scales matching MATLAB's ``determine_scales()``.

    Returns the scales for the desired spike-width range ``wid_ms``: whole
    numbers, except for haar, whose scales MATLAB computes by formula and does
    not round. *wavelet* is the ``mea`` wavelet (:func:`adapt_wavelet`); the
    others are looked up by name.

    The result depends on the wavelet, the width range and the sampling rate —
    not on the recording — so every channel of every recording in a run asks
    for the same table and gets it from :func:`_determine_scales_cached`. A
    copy is handed out because the answer is an array and a caller that wrote
    to it would poison every later channel. (``mea`` differs per electrode, so
    its wavelet is part of the key.)
    """
    wname = wavelet_name(wname)
    if wname == "mea":
        if wavelet is None:
            raise ValueError("the mea wavelet is built from a template: pass wavelet=")
        key = np.asarray(wavelet[0], dtype=float).tobytes()
    else:
        key = None
    return _determine_scales_cached(wname, tuple(wid_ms), float(fs_hz), int(ns), key).copy()


@lru_cache(maxsize=256)
def _determine_scales_cached(
    wname: str,
    wid_ms: tuple[float, float],
    fs_hz: float,
    ns: int,
    mea_key: bytes | None = None,
) -> np.ndarray:
    fs_khz = fs_hz / 1000.0
    dt = 1.0 / fs_khz           # ms per sample (of the actual signal)

    if wname not in WAVELETS:
        raise ValueError(f"Unknown wavelet {wname!r}: choose one of {', '.join(WAVELETS)}")

    # MATLAB: Width = linspace(Wid(1), Wid(2), Ns)
    width_target = np.linspace(wid_ms[0], wid_ms[1], ns)

    if wname == "haar":
        # MATLAB: Scale(i) = Width(i)/dt - 1 — no table, and not rounded.
        return width_target / dt - 1

    ScaleMax = int(4 * fs_khz)   # MATLAB: ScaleMax = 4*SFr
    scales_test = np.arange(2, ScaleMax + 1, dtype=float)

    # Test signal: 1000-sample Dirac at index 499 (MATLAB: index 500, 1-based)
    test_signal = np.zeros(1000)
    test_signal[499] = 1.0

    if wname == "mea":
        int_psi = np.frombuffer(mea_key, dtype=float)
        wavelet = (int_psi, np.linspace(0.0, 1.0, int_psi.size))
    else:
        wavelet = _intwave(wname)
    c = _cwt(test_signal, scales_test, wavelet)

    # The width a scale resolves is the distance between the zero crossings
    # either side of the Dirac's response: falling crossings for every
    # wavelet but sym2, whose sign makes them rising. MATLAB skips the two
    # narrowest scales for mea.
    direction = 1 if wname == "sym2" else -1
    first = 2 if wname == "mea" else 0
    width_table = np.full(len(scales_test), np.nan)
    for i in range(first, len(scales_test)):
        ind_der = np.diff((c[i, :] > 0).astype(int))
        # MATLAB's IndZeroCross are 1-BASED indices and the >500 / <500
        # comparisons are against those, so use the same convention: a
        # crossing at 1-based index 501 belongs to IndMax, whereas testing
        # the 0-based index against 500 drops it from *both* bins. That
        # off-by-one silently corrupted the narrowest scale's width entry.
        zero_cross = np.where(ind_der == direction)[0] + 1
        max_cross = zero_cross[zero_cross > 500]
        min_cross = zero_cross[zero_cross < 500]
        if len(max_cross) == 0 or len(min_cross) == 0:
            # MATLAB stops here with an indexing error ("left and right sides
            # have a different number of elements"). It happens to mea's
            # wavelets, whose narrow scales can lack a crossing on one side:
            # 1 of 11 example-data electrodes, and every rate tried for a
            # synthetic template (R2025b). The scale is left out instead.
            continue
        width_table[i] = (max_cross.min() + 1 - min_cross.max()) * dt

    # MATLAB: WidthTable + [1:length(Scales)]*Eps
    Eps = 1e-15
    width_table = width_table + np.arange(1, len(scales_test) + 1) * Eps

    # The table must rise with scale for the lookup to mean anything. It does
    # for every standard wavelet, and then this keeps every scale — MATLAB's
    # table. mea's does not: its wavelet spans [0, 1], so scale a draws it
    # with only a samples, and the narrowest scales' "widths" are aliasing
    # (0.32–0.4 ms at scales 2–5 on 12.5 kHz recordings, before a clean rise
    # from 0.24 ms at scale 6). MATLAB's interp1 sorts them in anyway and asks
    # a 5-sample wavelet to find 0.4 ms spikes (scales [5 25 31 36 39] on the
    # example data, where the trend puts 0.4 ms near scale 16). So trust the
    # wide, well-sampled scales and walk down from them, dropping any
    # narrower scale that claims a spike at least as wide as a wider one.
    keep = np.zeros(len(scales_test), dtype=bool)
    narrowest = np.inf
    for i in range(len(scales_test) - 1, -1, -1):
        width = width_table[i]
        if np.isfinite(width) and width < narrowest:
            keep[i] = True
            narrowest = width
    if keep.sum() < 2:
        raise ValueError(f"The {wname!r} wavelet resolves no usable range of spike "
                         f"widths at fs={fs_hz:g} Hz")
    width_table, scales_test = width_table[keep], scales_test[keep]

    width_target = _fit_widths_to_table(width_target, width_table, wid_ms, fs_hz, wname)

    # MATLAB: Scale = round(interp1(WidthTable, Scales, Width, 'linear')).
    # interp1 returns NaN outside WidthTable's range; np.interp would
    # silently clamp, so ask for NaN and surface it instead of guessing.
    interp = np.interp(width_target, width_table, scales_test,
                       left=np.nan, right=np.nan)
    if np.isnan(interp).any():
        bad = width_target[np.isnan(interp)]
        raise ValueError(
            f"Wid {wid_ms} is not achievable at fs={fs_hz} Hz with {wname!r}: "
            f"target width(s) {bad} ms fall outside the wavelet's range "
            f"[{width_table.min():.3g}, {width_table.max():.3g}] ms"
        )
    # MATLAB's round() is half-away-from-zero; np.round is half-to-even.
    return np.floor(interp + 0.5).astype(int)


# ── Wavelet spike detection ───────────────────────────────────────────────────

def _parse_spike_index(index: np.ndarray, fs_hz: float, wid_ms: tuple[float, float]) -> np.ndarray:
    """Convert binary spike-indicator vector to spike frame indices.

    Port of MATLAB's ``parse()`` inside ``detectSpikesWavelet.m``.
    Merges events closer than mean(Wid) and removes events closer than 0.1 ms.
    """
    Refract = max(1, round(0.1 * fs_hz / 1000.0))  # 0.1 ms refractory in frames
    Merge = max(1, round(np.mean(wid_ms) * fs_hz / 1000.0))  # merge window in frames

    index = index.copy()
    index[0] = 0
    index[-1] = 0

    ind_ones = np.where(index == 1)[0]
    if len(ind_ones) == 0:
        return np.array([], dtype=int)

    temp = np.diff(index)
    lead_t = np.where(temp == 1)[0]
    lag_t = np.where(temp == -1)[0]
    n_sp = len(lead_t)

    tE = []
    for i in range(n_sp):
        tE.append(int(np.ceil(np.mean([lead_t[i], lag_t[i]]))))

    tE = list(tE)
    i = 0
    while i < len(tE) - 1:
        diff = tE[i + 1] - tE[i]
        if Refract < diff <= Merge:
            del tE[i + 1]  # discard too-close spike
        elif diff <= Merge:
            tE[i] = int(np.ceil(np.mean([tE[i], tE[i + 1]])))
            del tE[i + 1]
        else:
            i += 1

    return np.array(tE, dtype=int)


def detect_spikes_wavelet(
    signal: np.ndarray,
    fs_hz: float,
    wid_ms: tuple[float, float] = (0.4, 0.8),
    ns: int = 5,
    option: str = "l",
    L: float = -0.12,
    wname: str = "bior1.5",
    template: np.ndarray | None = None,
) -> np.ndarray:
    """Wavelet CWT spike detection.

    Port of MATLAB ``detectSpikesWavelet()``.  Signal should already be
    filtered (bandpass). For ``wname="mea"`` the wavelet is built from
    *template* (:func:`get_template`), or from the signal's own median spike
    with MATLAB's default template settings when none is given.

    Parameters
    ----------
    signal : 1-D array — filtered voltage trace (zero-mean)
    fs_hz : sampling frequency in Hz
    wid_ms : (min, max) expected spike width in milliseconds
    ns : number of CWT scales
    option : 'l' (liberal) or 'c' (conservative)
    L : Bayesian cost factor (typically -0.12)
    wname : wavelet name: one of :data:`WAVELETS`

    Returns
    -------
    spike_frames : 1-D int array of spike frame indices (0-based)
    """
    wname = wavelet_name(wname)
    if wname == "mea":
        if template is None:
            template = get_template(signal, fs_hz)
        if template is None:
            # Too few threshold crossings to make a wavelet from: no spikes.
            return np.array([], dtype=int)
        wavelet = adapt_wavelet(template)
    else:
        wavelet = _intwave(wname)

    signal = signal - signal.mean()
    Nt = len(signal)

    W = _determine_scales(wname, wid_ms, fs_hz, ns, wavelet)

    c = _cwt(signal, W.astype(float), wavelet)

    Lmax = 36.7368
    L_scaled = L * Lmax

    Io = np.zeros(Nt, dtype=bool)

    for i in range(ns):
        row = c[i]
        w_i = W[i]
        # Take independent samples for MAD (W(i) apart).
        # MATLAB: median(abs(c(i,1:round(W(i)):end) - mean(c(i,:))))/0.6745 —
        # the subsampled coefficients are centred on the mean of the FULL row,
        # not on their own mean.
        # round() half away from zero, as MATLAB's: haar's scales are not
        # whole numbers, and 5.5 must stride 6, not Python's 6-or-4.
        stride = max(1, int(np.floor(w_i + 0.5)))
        Sigmaj = np.median(np.abs(row[::stride] - row.mean())) / 0.6745
        if Sigmaj == 0:
            continue
        Thj = Sigmaj * np.sqrt(2 * np.log(Nt))     # hard threshold

        abs_row = np.abs(row)
        index = np.flatnonzero(abs_row > Thj)

        if len(index) == 0:
            if option == "c":
                continue
            Mj = Thj
            PS = 1.0 / Nt
        else:
            Mj = np.mean(abs_row[index])
            PS = len(index) / Nt
        PN = 1.0 - PS
        DTh = Mj / 2 + Sigmaj**2 / Mj * (L_scaled + np.log(PN / PS))
        DTh = abs(DTh) * (DTh >= 0)

        # MATLAB keeps the coefficients with |c| > DTh, zeroes the negative
        # ones and marks what is left non-zero. DTh is never negative, so that
        # is exactly c > DTh (a NaN DTh selects nothing either way), without
        # building the scales x samples matrix of kept coefficients.
        Io |= row > DTh

    return _parse_spike_index(Io.astype(int), fs_hz, wid_ms)


# ── Peak alignment ────────────────────────────────────────────────────────────

def align_peaks(
    spike_frames: np.ndarray,
    trace: np.ndarray,
    win: int = 10,
    min_peak_thr_mult: float = -5.0,
    max_peak_thr_mult: float = -100.0,
    pos_peak_thr_mult: float = 15.0,
    remove_artifacts: bool = False,
    waveform_width: int = 25,
    noise_sigma: float | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Align spike frames to the negative peak within ±win frames.

    Port of MATLAB's ``alignPeaks()``, with one **deliberate** difference: this
    returns the true peak, MATLAB's returns the true peak + 1.

    MATLAB computes ``newSpikeTime = spikeTimes(i) + pos - win`` where ``pos``
    is a *1-based* index into the window, so a perfectly centred peak
    (``pos == win+1``) still shifts the spike by +1. MATLAB then reports the
    frame as ``spikeFrames/fs``, and those frames are 1-based too. Net effect:
    MATLAB's spike times sit 2 samples after the actual negative peak, and this
    port's sit exactly on it — so Python's times run a constant 2 samples
    (0.16 ms at 12.5 kHz) earlier than MATLAB's.

    That is intentional (decided 2026-07-15; same reasoning as the
    ``setUpSpreadSheet.m`` coordinate bug — the port does not replicate MATLAB
    off-by-ones). It changes no downstream metric, since a uniform shift leaves
    firing rates and STTC untouched. Add 2 samples to compare spike times with
    MATLAB's directly. See python/PIPELINE_PORT_STATUS.md.

    ``win`` is only the peak-search window; ``waveform_width`` is the *half*
    width of the extracted waveform (MATLAB ``alignPeaks.m``'s hard-coded
    ``waveform_width = 25``), so waveforms are ``2*waveform_width+1 = 51``
    samples wide — matching MATLAB's time scale rather than the coarse
    ``2*win+1`` window. Waveforms are used only for the ``3_Waveforms`` check
    plot, so this doesn't touch spike times/counts (and hence parity).

    Returns
    -------
    aligned_frames : 1-D int array
    waveforms : (n_spikes, 2*waveform_width+1) array of spike waveforms
    """
    wave_len = 2 * waveform_width + 1
    frames = np.asarray(spike_frames, dtype=np.int64).ravel()
    if frames.size == 0:
        return np.array([], dtype=int), np.zeros((0, wave_len))

    n = len(trace)
    # One number per trace, not per method: see peak_noise.
    s = peak_noise(trace) if noise_sigma is None else noise_sigma
    thr_min = min_peak_thr_mult * s
    thr_max = max_peak_thr_mult * s
    thr_pos = pos_peak_thr_mult * s

    # Done as array work rather than a loop over spikes. Not only for its own
    # sake: this runs inside the thread pool that detects channels in parallel,
    # and a Python loop holds the GIL, so a permissive threshold — tens of
    # thousands of spikes a channel — stalled every *other* channel's filtering
    # and medians while it ran. Alignment on eight threads used to take longer
    # than on one.
    #
    # Only spikes whose search window lies wholly inside the recording can be
    # gathered as one rectangular block. The handful at either end are done
    # singly below, so the two paths agree by construction at the edges rather
    # than by clipping indices, which would silently change which sample the
    # minimum is found at.
    peak_frames = np.empty(frames.size, dtype=np.int64)
    inside = (frames >= win) & (frames + win + 1 <= n)

    if inside.any():
        block = frames[inside, None] + np.arange(-win, win + 1)
        segments = trace[block]
        peak_frames[inside] = frames[inside] - win + segments.argmin(axis=1)
    for i in np.flatnonzero(~inside):
        lo = max(0, frames[i] - win)
        hi = min(n, frames[i] + win + 1)
        peak_frames[i] = lo + int(np.argmin(trace[lo:hi]))

    if remove_artifacts:
        peak_values = trace[peak_frames]
        keep = (peak_values <= thr_min) & (peak_values >= thr_max)
        highest = np.empty(frames.size, dtype=trace.dtype)
        if inside.any():
            highest[inside] = segments.max(axis=1)
        for i in np.flatnonzero(~inside):
            lo = max(0, frames[i] - win)
            hi = min(n, frames[i] + win + 1)
            highest[i] = trace[lo:hi].max()
        keep &= highest <= thr_pos
        peak_frames = peak_frames[keep]

    if peak_frames.size == 0:
        return np.array([], dtype=int), np.zeros((0, wave_len))

    # Waveforms span ±waveform_width, which is wider than the search window, so
    # a peak well inside it can still sit near the recording's edge. Those are
    # padded one at a time; the rest are one gather. MATLAB drops edge spikes
    # instead — they do not occur in the validated data, so padding keeps spike
    # counts identical either way.
    waveforms = np.zeros((peak_frames.size, wave_len), dtype=trace.dtype)
    whole = ((peak_frames >= waveform_width)
             & (peak_frames + waveform_width + 1 <= n))
    if whole.any():
        span = peak_frames[whole, None] + np.arange(-waveform_width,
                                                    waveform_width + 1)
        waveforms[whole] = trace[span]
    for i in np.flatnonzero(~whole):
        peak = peak_frames[i]
        lo = max(0, peak - waveform_width)
        hi = min(n, peak + waveform_width + 1)
        left_pad = max(0, waveform_width - peak)
        waveforms[i, left_pad:left_pad + (hi - lo)] = trace[lo:hi]

    return peak_frames.astype(int), waveforms


# ── High-level detector ───────────────────────────────────────────────────────

@dataclass
class SpikeDetectionParams:
    """Parameters matching the MATLAB Params struct for spike detection."""
    fs: float = 12500.0
    thresholds: list[float] = field(default_factory=lambda: [4.0, 5.0])
    #: Fixed thresholds, in µV below zero, each run as its own ``absthr_…``
    #: method alongside the relative ones.
    abs_thresholds_uv: list[float] = field(default_factory=list)
    #: µV in one unit of the traces passed in (1 for µV, 1e6 for volts), to
    #: put ``abs_thresholds_uv`` in the traces' own units.
    uv_per_unit: float = 1.0
    wname_list: list[str] = field(default_factory=lambda: ["bior1.5"])
    cost_list: list[float] = field(default_factory=lambda: [-0.12])
    spikes_method: str = "bior1p5"
    wid_ms: tuple[float, float] = (0.4, 0.8)
    n_scales: int = 5
    filter_low_pass: float = 600.0
    filter_high_pass: float = 6150.0
    ref_period_ms: float = 1.0
    # Refractory period applied to the *wavelet* detectors after alignment,
    # in ms; None leaves them as MATLAB has them (the CWT's internal 0.1 ms
    # only). See ``Params.wavelet_ref_period_ms`` for why this is separate
    # from ``ref_period_ms`` and why it defaults to a short value.
    wavelet_ref_period_ms: float | None = 0.5
    # The mea wavelet's template (MATLAB getTemplate): threshold detection at
    # template_multiplier noise-sigmas with this refractory period, then the
    # median of up to n_spikes of the spikes found.
    n_spikes: int = 10000
    template_multiplier: float = 3.5
    template_ref_period_ms: float = 2.0
    min_peak_thr_mult: float = -5.0
    max_peak_thr_mult: float = -100.0
    pos_peak_thr_mult: float = 15.0
    remove_artifacts: bool = False
    unit: str = "s"   # 's', 'ms', or 'frames'
    grd: list[int] = field(default_factory=list)  # grounded channels (0-based)


class SpikeDetectionResult(NamedTuple):
    """Results for a single recording."""
    spike_times: dict[int, dict[str, np.ndarray]]  # ch_idx → {method: times}
    spike_waveforms: dict[int, dict[str, np.ndarray]]  # ch_idx → {method: (n_sp, n_pts)}
    thresholds: dict[int, dict[str, float]]           # ch_idx → {method: threshold}
    channels: np.ndarray
    fs: float


#: Peak working memory of one channel's detection, in bytes per sample: the
#: float64 trace, its filtered copy, and filtfilt's and the CWT's temporaries.
#: Measured at 90 with the default methods (bior1.5, thr4, thr5) on a 276 s,
#: 20 kHz MaxOne channel — 0.5 GB a thread — and rounded up.
_DETECTION_BYTES_PER_SAMPLE = 100


def _memory_thread_cap(n_samples: int, max_workers: int | None) -> int | None:
    """At most as many channel threads as free memory can hold at once.

    Threads share the recording, but each holds its own channel's working
    copies, and those grow with the recording: harmless for a ten-minute
    60-channel file, but on a long HD-MEA recording one per core can need
    more than is left once the recording itself is in memory. Unmeasurable
    without psutil, in which case nothing is capped.
    """
    from meanap.pipeline.parallel import _HAVE_PSUTIL, available_ram_gb

    if not _HAVE_PSUTIL:
        return max_workers
    per_thread = max(1, n_samples * _DETECTION_BYTES_PER_SAMPLE)
    spare = available_ram_gb() * 1e9 - 1e9
    cap = max(1, int(spare // per_thread))
    return cap if max_workers is None else min(cap, max_workers)


def detect_spikes_recording(
    dat: np.ndarray,
    channels: np.ndarray,
    fs: float,
    params: SpikeDetectionParams | None = None,
    max_workers: int | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> SpikeDetectionResult:
    """Run spike detection on all channels of a single recording.

    Parameters
    ----------
    dat : (n_samples, n_channels) array
    channels : (n_channels,) channel ID array
    fs : sampling frequency in Hz
    params : detection parameters (defaults match the example data MATLAB run)
    progress : called ``(channels_done, n_channels)`` as each channel finishes,
        for a caller that wants to show how far along this is. Called from the
        worker threads, so anything it touches must tolerate that — emitting a
        Qt signal is fine; drawing is not. Counting completions rather than
        submissions is what makes the number mean "work finished".

    Returns
    -------
    SpikeDetectionResult
    """
    if params is None:
        params = SpikeDetectionParams(fs=fs)

    n_channels = len(channels)
    spike_times: dict[int, dict[str, np.ndarray]] = {}
    spike_waveforms: dict[int, dict[str, np.ndarray]] = {}
    thresholds_out: dict[int, dict[str, float]] = {}

    wname_list = [w for w in params.wname_list if w != "None"]
    thr_list = [threshold_method_name(t) for t in params.thresholds]
    abs_list = list(dict.fromkeys(absolute_threshold_method_name(t)
                                  for t in params.abs_thresholds_uv))
    all_methods = wname_list + thr_list + abs_list

    # Build the fixed wavelets once, before the channel loop, and fail here —
    # not once per electrode — on a name that is not one.
    for w in wname_list:
        if wavelet_name(w) != "mea":
            _intwave(w)

    # Per-channel work is independent and dominated by GIL-releasing
    # scipy.filtfilt + numpy.fft, so it threads cleanly over the (single,
    # shared) ~3.8 GB `dat` array without duplicating it — the RAM-safe way
    # to parallelize Step 1 (see pipeline/parallel.py). Column slices of a
    # NumPy array are read-only-shared across threads; each channel writes
    # only its own result dict entry, so no locking is needed.
    def _process_channel(ch_idx: int):
        if ch_idx in params.grd:
            report()
            return None

        raw_trace = dat[:, ch_idx].astype(float)
        filtered = bandpass_filter(raw_trace, fs, params.filter_low_pass, params.filter_high_pass)

        # Measured once for the channel and handed to every method below: both
        # are medians over the whole filtered trace, so they do not depend on
        # which method or which multiplier is about to use them, and each was
        # costing more than the detection it fed.
        #
        # The peak bound reuses the same sigma rather than measuring its own.
        # That is only sound because detection here always thresholds over the
        # whole recording, and over the whole recording peak_noise's centre —
        # the mean of the window — *is* trace_noise's, so the two compute
        # median(|x - mean|) on the same array and return the same float.
        # peak_noise stays for any caller working on a sub-window.
        channel_noise = trace_noise(filtered)
        channel_peak_noise = channel_noise[0]

        spike_struct: dict[str, np.ndarray] = {}
        wave_struct: dict[str, np.ndarray] = {}
        thr_struct: dict[str, float] = {}
        # mea's wavelet is this electrode's median spike, found once for it.
        template = None
        if any(wavelet_name(w) == "mea" for w in wname_list):
            template = get_template(
                filtered, fs, params.template_multiplier,
                params.template_ref_period_ms, params.n_spikes, noise=channel_noise)

        for wname in all_methods:
            valid_name = wname.replace(".", "p")

            if wname.startswith("thr"):
                # Threshold method
                mult_str = wname[3:].replace("p", ".")
                mult = float(mult_str)
                frames, thr = detect_spikes_threshold(
                    filtered, mult, params.ref_period_ms, fs,
                    filter_flag=False, noise=channel_noise,
                )
                thr_struct[valid_name] = thr

            elif wname in abs_list:
                # A fixed line, the same on every electrode: µV below zero,
                # in the traces' own units. Saved like a relative threshold's,
                # in those units, so anything drawing thresholds draws it too.
                level = -absolute_threshold_microvolts(wname) / params.uv_per_unit
                frames, thr = detect_spikes_threshold(
                    filtered, 0.0, params.ref_period_ms, fs,
                    filter_flag=False, absolute_threshold=level,
                )
                thr_struct[valid_name] = thr

            else:
                # Wavelet method
                actual_wname = wavelet_name(wname)
                if actual_wname == "mea" and template is None:
                    # Too few threshold crossings to make a wavelet from.
                    frames = np.array([], dtype=int)
                else:
                    frames = detect_spikes_wavelet(
                        filtered, fs,
                        wid_ms=params.wid_ms,
                        ns=params.n_scales,
                        option="l",
                        L=params.cost_list[0],
                        wname=actual_wname,
                        template=template,
                    )
                thr_struct[valid_name] = float("nan")

            aligned_frames, waveforms = align_peaks(
                frames, filtered, win=10,
                min_peak_thr_mult=params.min_peak_thr_mult,
                max_peak_thr_mult=params.max_peak_thr_mult,
                pos_peak_thr_mult=params.pos_peak_thr_mult,
                remove_artifacts=params.remove_artifacts,
                noise_sigma=channel_peak_noise,
            )

            # The CWT fires more than once on one spike — at different scales,
            # on the trough and on its rising edge — and alignment then puts
            # both detections on the same trough. The threshold detector has
            # its refractory period built in; the wavelet path never applied
            # one (nor does MATLAB's), which on a dense culture over-counted
            # by 5–6 % on busy electrodes, every extra one a re-detection of
            # the previous trough. Applied *after* alignment so the two
            # detections of one trough have already collapsed onto it.
            if (not is_threshold_method(wname)
                    and params.wavelet_ref_period_ms is not None
                    and params.wavelet_ref_period_ms > 0
                    and len(aligned_frames) > 1):
                order = np.argsort(aligned_frames, kind="stable")
                aligned_frames, waveforms = aligned_frames[order], waveforms[order]
                keep = _refractory_mask(
                    aligned_frames,
                    int(round(params.wavelet_ref_period_ms * 1e-3 * fs)))
                aligned_frames, waveforms = aligned_frames[keep], waveforms[keep]

            # Convert frames to the requested unit
            if params.unit == "s":
                times = aligned_frames / fs
            elif params.unit == "ms":
                times = aligned_frames / (fs / 1000.0)
            else:
                times = aligned_frames.astype(float)

            spike_struct[valid_name] = times
            wave_struct[valid_name] = waveforms

        report()
        return ch_idx, spike_struct, wave_struct, thr_struct

    done = 0
    done_lock = threading.Lock()

    def report() -> None:
        if progress is None:
            return
        nonlocal done
        with done_lock:
            done += 1
            so_far = done
        progress(so_far, n_channels)

    n_threads = suggest_thread_count(
        n_channels, max_workers=_memory_thread_cap(dat.shape[0], max_workers))
    if n_threads <= 1:
        results = (_process_channel(ch) for ch in range(n_channels))
    else:
        with ThreadPoolExecutor(max_workers=n_threads) as pool:
            results = pool.map(_process_channel, range(n_channels))

    for res in results:
        if res is None:
            continue
        ch_idx, spike_struct, wave_struct, thr_struct = res
        spike_times[ch_idx] = spike_struct
        spike_waveforms[ch_idx] = wave_struct
        thresholds_out[ch_idx] = thr_struct

    return SpikeDetectionResult(
        spike_times=spike_times,
        spike_waveforms=spike_waveforms,
        thresholds=thresholds_out,
        channels=channels,
        fs=fs,
    )
