#!/usr/bin/env python3
"""Apply SCWRF's small, version-pinned native WRF diagnostics patch.

The patch is intentionally fail-closed: every upstream anchor must match exactly
once, so a changed WRF source version cannot silently receive a partial patch.
"""
from pathlib import Path
import sys

root = Path(sys.argv[1])
def patch(rel, old, new):
    p = root / rel
    s = p.read_text()
    n = s.count(old)
    if n != 1:
        raise SystemExit(f"{rel}: expected one patch anchor, found {n}: {old[:100]!r}")
    p.write_text(s.replace(old, new, 1))

def patch_all(rel, old, new, expected):
    p = root / rel
    s = p.read_text()
    n = s.count(old)
    if n != expected:
        raise SystemExit(f"{rel}: expected {expected} repeated anchors, found {n}: {old[:100]!r}")
    p.write_text(s.replace(old, new))

# Registry-backed 2-D history fields. rh02 places them on the same history
# stream as the existing hourly NWP maxima.
patch("Registry/Registry.EM_COMMON",
'''state    real    UP_HELI_MAX      ij     misc        1         -      rh02       "UP_HELI_MAX"    "MAX UPDRAFT HELICITY"    "m2 s-2"''',
'''state    real    UP_HELI_MAX      ij     misc        1         -      rh02       "UP_HELI_MAX"    "MAX UPDRAFT HELICITY"    "m2 s-2"
state    real    UP_HELI_0_3KM_MAX ij     misc        1         -      rh        "UP_HELI_0_3KM_MAX" "MAX 0-3 KM UPDRAFT HELICITY" "m2 s-2"
state    real    LTG_RATE_MAX_1H   ij     misc        1         -      rh        "LTG_RATE_MAX_1H" "MAX TOTAL LIGHTNING FLASH RATE" "flashes s-1"''')

# Thread the new UH maximum through the dynamical-core helicity calculation.
patch("dyn_em/module_first_rk_step_part2.F",
'''                              grid%up_heli_max,                    &
                              grid%ph_2,grid%phb,''',
'''                              grid%up_heli_max,                    &
                              grid%up_heli_0_3km_max,               &
                              grid%ph_2,grid%phb,''')

patch("dyn_em/module_diffusion_em.F",
'''    SUBROUTINE cal_helicity ( config_flags, u, v, w, uh, up_heli_max,&
                                   ph, phb,''',
'''    SUBROUTINE cal_helicity ( config_flags, u, v, w, uh, up_heli_max, up_heli_0_3km_max,&
                                   ph, phb,''')
patch("dyn_em/module_diffusion_em.F",
'''    :: uh, up_heli_max''',
'''     :: uh, up_heli_max, up_heli_0_3km_max''')
patch("dyn_em/module_diffusion_em.F",
'''    REAL, DIMENSION( its-3:ite+2, jts-3:jte+2 )  :: mm''',
'''    REAL, DIMENSION( its-3:ite+2, jts-3:jte+2 )  :: mm, uh03''')
patch("dyn_em/module_diffusion_em.F",
'''    :: zl, zu, uh_smth''',
'''     :: zl, zu, zlo, zhi, uh_smth, uh03_smth''')
patch("dyn_em/module_diffusion_em.F",
'''    :: use_column''',
'''     :: use_column, use_column03''')
# uh03 is a local array and the smoother reads one point past the computed
# range at the domain edge, so clear all of it first.
patch("dyn_em/module_diffusion_em.F",
'''    DO j = j_start, j_end
    DO i = i_start, i_end
      use_column(i,j) = .true.''',
'''    uh03 = 0.
    DO j = j_start, j_end
    DO i = i_start, i_end
      use_column(i,j) = .true.''')

patch("dyn_em/module_diffusion_em.F",
'''      use_column(i,j) = .true.
      uh(i,j) = 0.''',
'''      use_column(i,j) = .true.
      use_column03(i,j) = .true.
      uh(i,j) = 0.
      uh03(i,j) = 0.''')
patch("dyn_em/module_diffusion_em.F",
'''      IF ( zl .GE. 2000. .AND. zu .LE. 5000. ) THEN
        IF ( wavg(i,k,j) .GT. 0. .AND. wavg(i,k+1,j) .GT. 0. ) THEN
          uh(i,j) = uh(i,j) + ( ( wavg(i,k,j) * rvort(i,k,j) + &
                    wavg(i,k+1,j) * rvort(i,k+1,j) ) * 0.5 ) &
                    * ( zu - zl )
        ELSE
          use_column(i,j) = .false.
          uh(i,j) = 0.
        ENDIF
      ENDIF''',
'''      IF ( zl .GE. 2000. .AND. zu .LE. 5000. ) THEN
        IF ( wavg(i,k,j) .GT. 0. .AND. wavg(i,k+1,j) .GT. 0. ) THEN
          uh(i,j) = uh(i,j) + ( ( wavg(i,k,j) * rvort(i,k,j) + &
                    wavg(i,k+1,j) * rvort(i,k+1,j) ) * 0.5 ) &
                    * ( zu - zl )
        ELSE
          use_column(i,j) = .false.
          uh(i,j) = 0.
        ENDIF
      ENDIF

! The same WRF vorticity and vertical-velocity calculation, integrated over
! the 0-3 km AGL layer. Clip partial layers at both bounds.
      zlo = MAX(zl, 0.)
      zhi = MIN(zu, 3000.)
      IF ( zhi .GT. zlo ) THEN
        IF ( wavg(i,k,j) .GT. 0. .AND. wavg(i,k+1,j) .GT. 0. ) THEN
          uh03(i,j) = uh03(i,j) + ( ( wavg(i,k,j) * rvort(i,k,j) + &
                       wavg(i,k+1,j) * rvort(i,k+1,j) ) * 0.5 ) &
                       * ( zhi - zlo )
        ELSE
          use_column03(i,j) = .false.
          uh03(i,j) = 0.
        ENDIF
      ENDIF''')
patch("dyn_em/module_diffusion_em.F",
'''      IF ( use_column(i,j) ) THEN
        IF ( uh_smth .GT. up_heli_max(i,j) ) THEN
           up_heli_max(i,j) = uh_smth
        ENDIF
      ENDIF''',
'''      IF ( use_column(i,j) ) THEN
        IF ( uh_smth .GT. up_heli_max(i,j) ) THEN
           up_heli_max(i,j) = uh_smth
        ENDIF
      ENDIF

      uh03_smth = 0.25 * uh03(i,j) + &
                  0.125 * ( uh03(i+1,j) + uh03(i-1,j) + &
                            uh03(i,j+1) + uh03(i,j-1) ) + &
                  0.0625 * ( uh03(i+1,j+1) + uh03(i+1,j-1) + &
                             uh03(i-1,j+1) + uh03(i-1,j-1) )
      IF ( use_column03(i,j) ) THEN
        IF ( uh03_smth .GT. up_heli_0_3km_max(i,j) ) THEN
          up_heli_0_3km_max(i,j) = uh03_smth
        ENDIF
      ENDIF''')
patch("dyn_em/module_diffusion_em.F",
'''        up_heli_max(ids,j) = up_heli_max(ids+1,j)''',
'''        up_heli_max(ids,j) = up_heli_max(ids+1,j)
        up_heli_0_3km_max(ids,j) = up_heli_0_3km_max(ids+1,j)''')
patch("dyn_em/module_diffusion_em.F",
'''        up_heli_max(ide,j) = up_heli_max(ide-1,j)''',
'''        up_heli_max(ide,j) = up_heli_max(ide-1,j)
        up_heli_0_3km_max(ide,j) = up_heli_0_3km_max(ide-1,j)''')
patch("dyn_em/module_diffusion_em.F",
'''        up_heli_max(i,jds) = up_heli_max(i,jds+1)''',
'''        up_heli_max(i,jds) = up_heli_max(i,jds+1)
        up_heli_0_3km_max(i,jds) = up_heli_0_3km_max(i,jds+1)''')
patch("dyn_em/module_diffusion_em.F",
'''        up_heli_max(i,jde) = up_heli_max(i,jde-1)''',
'''        up_heli_max(i,jde) = up_heli_max(i,jde-1)
        up_heli_0_3km_max(i,jde) = up_heli_0_3km_max(i,jde-1)''')

# Reset the new UH maximum on the same hourly NWP-diagnostic boundary as the
# existing 2-5 km UP_HELI_MAX field.
patch("phys/module_diag_nwp.F",
'''                     ,wspd10max                                       &
                     ,up_heli_max                                     &''',
'''                     ,wspd10max                                       &
                     ,up_heli_max,up_heli_0_3km_max                   &''')
patch("phys/module_diag_nwp.F",
'''                                                   ,up_heli_max  &
                                             ,w_up_max,w_dn_max''',
'''                                                   ,up_heli_max  &
                                         ,up_heli_0_3km_max       &
                                             ,w_up_max,w_dn_max''')
patch("phys/module_diag_nwp.F",
'''         up_heli_max(i,j) = 0.
         w_up_max(i,j)    = 0.''',
'''         up_heli_max(i,j) = 0.
         up_heli_0_3km_max(i,j) = 0.
         w_up_max(i,j)    = 0.''')

# Pass the additional field to both diagnostics routines and maintain the
# maximum total IC+CG flash rate each model step.
patch("phys/module_diagnostics_driver.F",
'''      END IF LIGHTNING''',
'''      END IF LIGHTNING

      IF ( grid%itimestep .EQ. 1 ) grid%ltg_rate_max_1h = 0.
      IF ( config_flags%lightning_option .NE. 0 .AND. &
           NINT(grid%xtime*60.) .GE. NINT(config_flags%lightning_start_seconds) ) THEN
        IF ( grid%history_interval .GT. 0 ) THEN
          IF ( MOD(NINT(grid%xtime*60.),grid%history_interval*60) .EQ. 0 ) THEN
            grid%ltg_rate_max_1h = 0.
          ENDIF
        ENDIF
        grid%ltg_rate_max_1h = MAX(grid%ltg_rate_max_1h, &
                                    grid%ic_flashrate + grid%cg_flashrate)
      ELSE
        grid%ltg_rate_max_1h = 0.
      ENDIF''')
patch_all("phys/module_diagnostics_driver.F",
'''                ,UP_HELI_MAX=grid%up_heli_max                        &
                ,W_UP_MAX=grid%w_up_max,W_DN_MAX=grid%w_dn_max''',
'''                ,UP_HELI_MAX=grid%up_heli_max                        &
                ,UP_HELI_0_3KM_MAX=grid%up_heli_0_3km_max             &
                ,W_UP_MAX=grid%w_up_max,W_DN_MAX=grid%w_dn_max''', 6)

print("SCWRF native diagnostics patch applied.")
