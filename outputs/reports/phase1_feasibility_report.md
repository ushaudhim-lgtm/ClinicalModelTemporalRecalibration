# Phase 1 Dataset Feasibility Report — NHAMCS ED 2011–2019

Status: **Feasible with documented modifications.** Proceeding to Phase 2
(harmonisation) is supported by the evidence below, subject to the
limitations and required harmonisation steps listed in Section 6.

## 1. Data acquisition

All 9 study years (2011–2014 development, 2015–2019 evaluation) were
downloaded from the CDC NHAMCS public FTP server:
- Raw fixed-width ED files: `data/raw/ED2011`…`ED2019`
  (source: `https://ftp.cdc.gov/pub/Health_Statistics/nchs/Datasets/NHAMCS/`)
- Codebook PDFs: `data/metadata/doc11.pdf`, `doc12_ed.pdf`…`doc19-ed-508.pdf`
  (source: `https://ftp.cdc.gov/pub/Health_Statistics/NCHS/Dataset_Documentation/NHAMCS/`)

No credentialing was required (public-use files), consistent with the spec.

## 2. Fixed-width layout parsing

Each year's codebook PDF documents a different column layout (no stable
schema across years), so layouts were parsed programmatically from the
official "ITEM NO. / FIELD LENGTH / FILE LOCATION / [ITEM NAME]" table in
each PDF (`src/codebook_parser.py`), rather than assumed or hand-copied.

**Validation:** for all 9 years, the parsed layout's maximum column position
exactly equals the actual fixed-width file's line length (985, 1404, 1389,
2608, 2642, 2454, 2454, 2458, 2380 characters for 2011–2019 respectively).

**Known residual data-quality issues (documented, not silently patched):**
- The 2011 codebook PDF bundles a duplicate Outpatient Department (OPD)
  record-format section immediately after the ED section, reusing ED item
  numbers/names. Excluded by stopping at the OPD section header.
- The source PDFs contain genuine transcription typos in a small number of
  items (e.g. 2012 item 210 `EINSFASTE` location printed as `429-4230`
  instead of `429-430`; 2012 item 3 `ARRTIME` field length printed as `2`
  instead of `4`). A conservative heuristic resolves ~20 such cases across
  all years by preferring whichever of {location range, field length} is
  not implausible.
- A handful of residual column gaps/overlaps (≤7 per year) remain in
  drug-ingredient sub-fields (`RX*`, `DRUGID*`, `PRESCR*`, `CONTSUB*`) and
  hospital discharge diagnosis fields (`HDDIAG*`). **None of the candidate
  predictors or the outcome definition are affected** — these fields are
  either out of scope (drug ingredient detail) or excluded as target leakage
  (hospital discharge diagnoses, recorded after the ED encounter concludes).

## 3. Variable availability (year-by-year matrix)

See `outputs/tables/variable_availability_matrix.csv`
(`src/variable_harmonisation.py`).

- 1,148 distinct variable names appear across 2011–2019.
- 331 variables are present in **all 9 years**.
- 79 variables appear in only a single year (survey-specific one-off items).
- 21 variables present in >1 year have inconsistent field length across
  years. Inspected individually — all are genuine, explainable coding
  changes, not parsing artifacts:
  - `DIAG1/DIAG2/DIAG4/DIAG5/HDDIAG1-5`: length 5→4, reflecting the
    US healthcare system's October 2015 transition from ICD-9-CM to
    ICD-10-CM coding.
  - `EDWT`/`PATWT` (survey weights): length grows (6→9, 6→11 digits) from
    2016 onward as population-based weights increased in magnitude.
  - `INJURY`/`NUMDIS`/`NUMGIV`/`NUMMED`: length 1→2 after 2011 (expanded
    value range, e.g. more than 9 medications codeable).
  - `ARRTIME`, `INTENT`, `LOS`, `BLANK1-3`: minor length/position
    corrections already resolved by the parser's typo-handling logic
    (see Section 2); not genuine coding changes.

## 4. Target population and outcome

**Adult filtering (age ≥ 18):** `src/data_validation.apply_adult_inclusion`.
Adults consistently represent ~76–79% of all ED encounters across all 9
years — stable, no year-specific collection anomaly.

**Outcome definition:** NHAMCS has no single categorical disposition field.
"Visit disposition" is a block of mutually-independent 0/1 checkbox items.
After inspecting the codebook descriptions (`src/outcome_definition.py`):

- `ADMITTED = 1` if `ADMITHOS` (admit to this hospital) **or** `OBSHOS`
  (admit to observation unit, then hospitalized) = 1.
- Transfers (`TRANNH`, `TRANPSYC`, `TRANOTH`) and deaths (`DOA`, `DIEDED`)
  are tracked separately and are **not** counted as admissions, per the
  spec's requirement to not treat every non-discharge disposition as an
  admission.
- All 8 variables needed for this definition are present in all 9 years.

**Annual adult admission counts** (`outputs/tables/admission_outcome_by_year_adults.csv`):

| Year | Adult encounters | Admitted | Prevalence |
|------|------------------:|---------:|-----------:|
| 2011 | 24,466 | 3,648 | 14.9% |
| 2012 | 23,275 | 3,059 | 13.1% |
| 2013 | 19,403 | 2,327 | 12.0% |
| 2014 | 18,228 | 1,983 | 10.9% |
| 2015 | 16,393 | 1,724 | 10.5% |
| 2016 | 15,242 | 1,556 | 10.2% |
| 2017 | 12,793 | 1,519 | 11.9% |
| 2018 | 15,827 | 2,177 | 13.8% |
| 2019 | 14,899 | 1,896 | 12.7% |

Sample sizes and admission event counts are sufficient for stable annual
model evaluation and recalibration (>1,500 admissions/year in every year).

## 5. Missingness (candidate predictors, adult encounters)

See `outputs/tables/missingness_by_year.csv`. Treating NHAMCS sentinel codes
(-9 Blank, -8 Unknown, -7 Not applicable) as missing:

- `AGE`, `SEX`, `ETHIM`, `RACER`: 0% missing all years (imputed/derived vars).
- Vitals (`TEMPF`, `PULSE`, `RESPR`, `BPSYS`, `BPDIAS`, `ARREMS`, `POPCT`):
  3–9% missing, stable across years — no blanket complete-case deletion
  needed; a documented missing-data strategy (e.g. multiple imputation or
  missingness indicators) is appropriate.
- `RFV1` (reason for visit): <0.4% missing all years.
- `IMMEDR` (triage acuity): **0% missing in 2011, jumping to ~20–24% missing
  2012–2019.** Root cause confirmed by inspecting both years' codebooks and
  raw value distributions: the item's collection/processing method changed
  starting in 2009 (checkbox-based in 2005-08 vs. recoded triage level
  thereafter), and 2012+ introduced explicit -8/-9 unknown/blank codes that
  2011 did not use in the same way (2011 used a residual code `07` instead).
  **This requires an explicit harmonisation rule before IMMEDR can be used
  as a feature across the full study period** — flagged for Phase 2, not
  silently resolved here.
- `PAINSCALE`: not collected at all in 2011 (100% missing — variable absent
  from that year's codebook); ~23–33% missing 2012–2019, with a gradual
  upward missingness trend worth monitoring.

## 6. Survey design variables

`PATWT` (patient visit weight), `EDWT` (ED visit weight), `CSTRATM` (masked
stratum), `CPSUM` (masked primary sampling unit) are present in **all 9
years**, supporting design-aware (survey-weighted) estimation per spec
Section 9. Weight magnitude changes over time (see Section 3) must be
accounted for when combining years in modelling but do not affect
within-year weighted estimation.

## 7. Feasibility verdict

**Feasible with modifications.** Recommended before Phase 2 proceeds:

1. Resolve the `IMMEDR` 2011-vs-2012+ coding discontinuity (either exclude
   2011 from models using triage acuity, or define an explicit harmonised
   recode).
2. Exclude `DIAG*`/`HDDIAG*`/length-affected discharge/drug sub-fields from
   the candidate feature set (already excluded as target leakage per spec
   Section 3.5, independent of the parsing caveats above).
3. Decide and document a missingness-handling strategy for vitals and
   `PAINSCALE` (not complete-case deletion, per spec Section 3.3).
4. Carry the residual drug-field column gaps/overlaps as a known limitation;
   they do not block model development since those fields are out of scope.

No change to the core research question (temporal recalibration of ED
admission prediction, NHAMCS 2011–2019) is required.
