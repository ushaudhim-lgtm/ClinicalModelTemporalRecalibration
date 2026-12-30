# common helper functions used by all notebooks in this project
# student: Usha Oudeacoumar (20057009)

import os
import re
import json
import urllib.request

import numpy as np
import pandas as pd
import pdfplumber
from scipy.optimize import minimize_scalar
from sklearn.metrics import roc_auc_score, brier_score_loss
from sklearn.linear_model import LogisticRegression
from sklearn.isotonic import IsotonicRegression

# folders used everywhere
RAW_DIR = "../data/raw"
META_DIR = "../data/metadata"
PROC_DIR = "../data/processed"
CONFIG_DIR = "../configs"
MODELS_DIR = "../models"
OUT_TABLES = "../outputs/tables"
OUT_FIGS = "../outputs/figures"
OUT_REPORTS = "../outputs/reports"

STUDY_YEARS = [2011, 2012, 2013, 2014, 2015, 2016, 2017, 2018, 2019]
DEV_YEARS = [2011, 2012, 2013, 2014]
EVAL_YEARS = [2015, 2016, 2017, 2018, 2019]

# file names on the cdc ftp site, these are not the same every year so just hardcode them
DATA_FILES = {
    2011: "ed2011.zip",
    2012: "ED2012.zip",
    2013: "ED2013.zip",
    2014: "ED2014.zip",
    2015: "ED2015.zip",
    2016: "ed2016.zip",
    2017: "ED2017.zip",
    2018: "ED2018.zip",
    2019: "ED2019.zip",
}

DOC_FILES = {
    2011: "doc11.pdf",
    2012: "doc12_ed.pdf",
    2013: "doc13_ed.pdf",
    2014: "doc14_ed.pdf",
    2015: "doc15_ed.pdf",
    2016: "doc16_ed.pdf",
    2017: "doc17_ed-508.pdf",
    2018: "doc18-ed-508.pdf",
    2019: "doc19-ed-508.pdf",
}

DATA_BASE_URL = "https://ftp.cdc.gov/pub/Health_Statistics/nchs/Datasets/NHAMCS"
DOC_BASE_URL = "https://ftp.cdc.gov/pub/Health_Statistics/NCHS/Dataset_Documentation/NHAMCS"


def download_file(url, out_path):
    """download a single file if it is not already there"""
    if os.path.exists(out_path):
        print("already have", out_path)
        return
    print("downloading", url)
    urllib.request.urlretrieve(url, out_path)


def raw_file_path(yr):
    """path of the unzipped fixed width file for a year, always upper case EDyyyy"""
    return os.path.join(RAW_DIR, "ED" + str(yr))


def doc_file_path(yr):
    """path of the codebook pdf for a year"""
    return os.path.join(META_DIR, DOC_FILES[yr])


# ---------------- codebook parsing ----------------
# the codebook pdf has a table like: item_no field_len location [NAME] description...
# we need this to know where each column starts/ends in the raw fixed width file

item_line_pat = re.compile(r"^(\d+)\s+(\d+)\s+(\d+(?:-\d+)?)\s+\[([^\]]+)\]")


def parse_codebook(pdf_path):
    """read the codebook pdf and return a list of (name, start_col, end_col)"""

    with pdfplumber.open(pdf_path) as pdf:
        start_page = None
        for i, pg in enumerate(pdf.pages):
            txt = pg.extract_text() or ""
            if "LOCATION" in txt and "LENGTH" in txt:
                start_page = i
                break

        end_page = len(pdf.pages) - 1
        zero_count = 0
        for i in range(start_page, len(pdf.pages)):
            txt = pdf.pages[i].extract_text() or ""
            if "OUTPATIENT DEPARTMENT MICRO-DATA FILE" in txt.upper():
                end_page = i - 1
                break
            lines = txt.split("\n")
            has_item = any(item_line_pat.match(l) for l in lines)
            if has_item:
                zero_count = 0
            else:
                zero_count += 1
                if zero_count >= 2:
                    end_page = i - 2
                    break

        all_lines = []
        for i in range(start_page, end_page + 1):
            txt = pdf.pages[i].extract_text() or ""
            all_lines += txt.split("\n")

    out = []
    for l in all_lines:
        m = item_line_pat.match(l)
        if not m:
            continue
        item_no, length_str, loc, name = m.groups()
        length = int(length_str)
        if "-" in loc:
            s, e = loc.split("-")
            s, e = int(s), int(e)
        else:
            s = e = int(loc)
        implied_len = e - s + 1
        # pdf has typos sometimes, if the gap is silly just trust field length instead
        if implied_len != length and (implied_len <= 0 or implied_len > 20):
            e = s + length - 1
        out.append((name.strip(), s, e))
    return out


def load_year_raw(yr):
    """load one year of nhamcs ed data as a dataframe of strings, using the codebook layout"""
    layout = parse_codebook(doc_file_path(yr))
    names = [x[0] for x in layout]
    colspecs = [(x[1] - 1, x[2]) for x in layout]
    df = pd.read_fwf(raw_file_path(yr), colspecs=colspecs, names=names, dtype=str)
    df["yr"] = yr
    return df


# ---------------- outcome ----------------
ADMIT_COLS = ["ADMITHOS", "OBSHOS"]
TRANSFER_COLS = ["TRANNH", "TRANPSYC", "TRANOTH"]
DEATH_COLS = ["DOA", "DIEDED"]


def add_admit_flag(df):
    """add admit column (1/0) based on the admithos/obshos checkbox items"""
    admit = pd.Series(0, index=df.index)
    for c in ADMIT_COLS:
        admit = admit | (pd.to_numeric(df[c], errors="coerce") == 1).astype(int)
    df = df.copy()
    df["admit"] = admit.astype(int)
    return df


def filter_adults(df):
    """keep only age 18 and up"""
    age = pd.to_numeric(df["AGE"], errors="coerce")
    return df[age >= 18].copy()


def save_json(obj, path):
    with open(path, "w") as f:
        json.dump(obj, f, indent=2)


def load_json(path):
    with open(path) as f:
        return json.load(f)


# ---------------- metrics (discrimination + calibration) ----------------

def calc_cal_intercept_slope(y_true, y_prob):
    """fit logit(y) ~ a + b*logit(p), a=0 and b=1 would be perfect calibration"""
    p = np.clip(y_prob, 1e-6, 1 - 1e-6)
    logit_p = np.log(p / (1 - p)).reshape(-1, 1)
    lr = LogisticRegression(C=np.inf)
    lr.fit(logit_p, y_true)
    intercept = lr.intercept_[0]
    slope = lr.coef_[0][0]
    return intercept, slope


def calc_ece(y_true, y_prob, n_bins=10):
    """expected calibration error, bins predictions 0-1 and compares to actual rate"""
    y_true = np.asarray(y_true)
    y_prob = np.asarray(y_prob)
    bin_edges = np.linspace(0, 1, n_bins + 1)
    ece = 0.0
    n = len(y_true)
    for i in range(n_bins):
        lo, hi = bin_edges[i], bin_edges[i + 1]
        in_bin = (y_prob > lo) & (y_prob <= hi) if i > 0 else (y_prob >= lo) & (y_prob <= hi)
        if in_bin.sum() == 0:
            continue
        avg_pred = y_prob[in_bin].mean()
        avg_true = y_true[in_bin].mean()
        ece += (in_bin.sum() / n) * abs(avg_pred - avg_true)
    return ece


def get_all_metrics(y_true, y_prob):
    """one call that gives back auroc, brier, cal intercept/slope and ece"""
    auroc = roc_auc_score(y_true, y_prob)
    brier = brier_score_loss(y_true, y_prob)
    cal_intercept, cal_slope = calc_cal_intercept_slope(y_true, y_prob)
    ece = calc_ece(y_true, y_prob)
    return {
        "auroc": auroc,
        "brier": brier,
        "cal_intercept": cal_intercept,
        "cal_slope": cal_slope,
        "ece": ece,
    }


# ---------------- recalibration methods ----------------
# all of these take the calibration data (y_cal, p_cal - the model's original
# predicted probabilities) and give back something that can turn a NEW
# prediction p into a recalibrated prediction. the model itself never gets
# retrained for any of these.

def _logit(p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


def _sigmoid(z):
    return 1 / (1 + np.exp(-z))


def fit_intercept_only(y_cal, p_cal):
    """find the single shift a so that sigmoid(logit(p)+a) matches y_cal best"""
    z = _logit(np.asarray(p_cal))
    y = np.asarray(y_cal)

    def neg_log_lik(a):
        pred = _sigmoid(z + a)
        pred = np.clip(pred, 1e-6, 1 - 1e-6)
        return -np.sum(y * np.log(pred) + (1 - y) * np.log(1 - pred))

    result = minimize_scalar(neg_log_lik, bounds=(-10, 10), method="bounded")
    return result.x


def apply_intercept_only(p, a):
    return _sigmoid(_logit(p) + a)


def fit_intercept_slope(y_cal, p_cal):
    """same math used for the cal_intercept/cal_slope metric, reused here to
    actually build a recalibrator (this is also what platt scaling does)"""
    return calc_cal_intercept_slope(y_cal, p_cal)


def apply_intercept_slope(p, a, b):
    return _sigmoid(a + b * _logit(p))


def fit_isotonic(y_cal, p_cal):
    iso = IsotonicRegression(out_of_bounds="clip")
    iso.fit(p_cal, y_cal)
    return iso


def apply_isotonic(p, iso_model):
    return iso_model.predict(p)


# ---------------- drift detection framework ----------------
# simple threshold based check: is a new batch of predictions still trustworthy
# compared to the model's own internal validation baseline (notebook 06), and
# if not, what should be done about it. this only looks at performance metrics
# (auroc, cal_intercept, cal_slope), it does not look at feature distributions.
# thresholds picked by looking at the actual drift found in notebooks 07-10 of
# this project, see notebook 13 for how these numbers were chosen.

CAL_INTERCEPT_THRESH = 0.1   # bigger than this (either direction) = miscalibrated
CAL_SLOPE_LOW = 0.9          # slope below this = predictions too flat
CAL_SLOPE_HIGH = 1.1         # slope above this = predictions too extreme
AUROC_DROP_THRESH = 0.02     # drop from baseline bigger than this = ranking got worse
MIN_SAMPLE_SIZE = 500        # below this, there isn't enough data to trust the check


def detect_drift(baseline_metrics, new_metrics, n):
    """compare a new batch of metrics against the baseline (internal validation)
    metrics and flag whether calibration and/or discrimination have drifted"""
    if n < MIN_SAMPLE_SIZE:
        return {"enough_data": False, "cal_drift": None, "auroc_drift": None}

    cal_off = abs(new_metrics["cal_intercept"]) > CAL_INTERCEPT_THRESH
    slope_off = (new_metrics["cal_slope"] < CAL_SLOPE_LOW) or (new_metrics["cal_slope"] > CAL_SLOPE_HIGH)
    cal_drift = cal_off or slope_off

    auroc_drop = baseline_metrics["auroc"] - new_metrics["auroc"]
    auroc_drift = auroc_drop > AUROC_DROP_THRESH

    return {"enough_data": True, "cal_drift": cal_drift, "auroc_drift": auroc_drift}


def recommend_action(flags):
    """turn the drift flags into a plain recommendation. the wording here
    matches what was actually found in notebooks 07-10 of this project -
    recalibration with recent data fixes calibration drift, but neither
    recalibration nor retraining reliably fixed auroc drift in this project,
    so this does not just blindly say "retrain" when auroc drops"""
    if not flags["enough_data"]:
        return "not enough labelled data yet to check this batch, keep monitoring"

    cal_drift = flags["cal_drift"]
    auroc_drift = flags["auroc_drift"]

    if not cal_drift and not auroc_drift:
        return "no meaningful drift detected, no action needed"

    if cal_drift and not auroc_drift:
        return (
            "calibration drift only - recommend recalibrating the model using "
            "the most recent available labelled data (not the original "
            "development-period data, that was shown to not help much)"
        )

    if not cal_drift and auroc_drift:
        return (
            "the model's ranking ability (auroc) has dropped but calibration "
            "still looks fine - recalibration will not help here since it "
            "cannot change the ranking, recommend reviewing the features or "
            "model itself instead"
        )

    return (
        "both calibration and auroc have drifted - recalibrating with recent "
        "data should fix the calibration part, but based on this project's "
        "own findings, full retraining did not reliably fix the auroc drop "
        "either, so the ranking problem may need new features or a different "
        "model, not just an update"
    )


def run_drift_framework(model_name, baseline_metrics, new_metrics, n):
    """one call that does the check and gives back the recommendation plus
    the evidence used to make it, so it can be put in a table"""
    flags = detect_drift(baseline_metrics, new_metrics, n)
    recommendation = recommend_action(flags)
    return {
        "model": model_name,
        "n": n,
        **flags,
        "recommendation": recommendation,
        **new_metrics,
    }
