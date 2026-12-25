# SCWRF

A Southern California weather model running on a 3-km grid with forecasts initialized from HRRR.

## Data assimilation

SCWRF currently runs WRFDA radar assimilation for NEXRAD Level II radial velocity and reflectivity. Experimental conventional surface-observation assimilation is also wired into that same WRFDA analysis:

- ASOS/METAR reports are retrieved from the Iowa Environmental Mesonet for California, Arizona, and Nevada.
- Reports are time- and location-filtered, checked for plausible values, and converted to WRFDA LITTLE_R.
- WRFDA OBSPROC converts LITTLE_R into `ob.ascii`, which is supplied alongside the existing radar observations.
- The feature is **off by default**. Scheduled forecasts continue using the existing radar-only analysis.

### Test METAR preprocessing

1. Run **Actions → metar-assimilation-smoke-test → Run workflow** with a UTC cycle (`YYYYMMDDHH`).
2. Confirm that the workflow creates both `obs.little_r` and `ob.ascii` and inspect the uploaded diagnostics.
3. For a manual forecast experiment, run **Actions → wrf-forecast** and enable `enable_metar_assimilation`. Leave it off if the smoke test fails.

The manual forecast option is experimental; verify the WRFDA observation counts and analysis impact before using it routinely. It does not change the scheduled forecast behavior.

If any calculations are incorrect, or things need to be fixed, please open an issue.
