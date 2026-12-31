# SCWRF

A Southern California weather model using a 3.6-km Lambert Conformal grid, initialized from NOAA RAP (13-km CONUS native-level GRIB2). The regional grid is sized to cover the Central/Southern California coast from the San Luis Obispo area through Yuma, Arizona, with adjacent Pacific waters.

## Data assimilation

SCWRF currently runs WRFDA radar assimilation for NEXRAD Level II radial velocity. Reflectivity is not assimilated: WRFDA cannot do it with the generic `cv_options = 3` background error. Experimental conventional surface-observation assimilation is also wired into that same WRFDA analysis:

- ASOS/METAR reports are retrieved from the Iowa Environmental Mesonet for California, Arizona, and Nevada.
- Reports are time- and location-filtered, checked for plausible values, and converted to WRFDA LITTLE_R.
- WRFDA OBSPROC converts LITTLE_R into `ob.ascii`, which is supplied alongside the existing radar observations.
- Scheduled forecasts include these reports. NDBC buoys can be added with `enable_ndbc_assimilation`.
- `enable_satellite_amv_assimilation` (manual runs) instead reads the hourly RAP observation dump (aircraft, balloons, profilers, surface reports, satellite winds).

### Test METAR preprocessing

1. Run **Actions → metar-assimilation-smoke-test → Run workflow** with a UTC cycle (`YYYYMMDDHH`).
2. Confirm that the workflow creates both `obs.little_r` and `ob.ascii` and inspect the uploaded diagnostics.
3. For a manual forecast experiment, run **Actions → wrf-forecast** and enable `enable_metar_assimilation`. Leave it off if the smoke test fails.

The manual forecast option is experimental; verify the WRFDA observation counts and analysis impact before using it routinely. It does not change the scheduled forecast behavior.

## Rebuilding the static geographic fields

The horizontal grid has 311 west-east points by 156 south-north points at 3,600 m spacing. After changing these settings, run the **make-geo** workflow and publish the regenerated `static/geo_em.d01.nc` and domain preview before running a forecast.

If any calculations are incorrect, or things need to be fixed, please open an issue.
