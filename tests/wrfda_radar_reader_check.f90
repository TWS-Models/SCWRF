! Standalone fixed-width compatibility check for WRFDA ob.radar input.
! The READ format descriptors and header offsets mirror
! wrf-model/WRFDA: da/da_obs_io/da_read_obs_radar.inc.
program wrfda_radar_reader_check
  implicit none
  character(len=512) :: filename
  character(len=120) :: line
  character(len=12) :: platform, station_name
  character(len=19) :: date_char
  character(len=5) :: station_platform
  integer :: ios, unit, nr, n, j, k, nobs, nlevels, levels, fm
  integer :: total_columns, total_levels, rv_valid, rf_echo, rf_no_echo
  integer :: rv_qc, rf_qc
  real :: station_lon, station_lat, station_elev
  real :: obs_lat, obs_lon, obs_elev
  real :: height, rv, rv_error, rf, rf_error

  if (command_argument_count() /= 1) then
    write(*,'(A)') 'Usage: wrfda_radar_reader_check ob.radar'
    error stop 2
  end if
  call get_command_argument(1, filename)

  open(newunit=unit, file=trim(filename), status='old', action='read', iostat=ios)
  if (ios /= 0) error stop 'Cannot open ob.radar'

  read(unit,'(A)',iostat=ios) line
  if (ios /= 0) error stop 'Cannot read TOTAL NUMBER header'
  read(line(15:17),'(I3)',iostat=ios) nr
  if (ios /= 0 .or. nr < 1) error stop 'Invalid radar count in columns 15:17'

  read(unit,'(A)',iostat=ios) line
  if (ios /= 0) error stop 'Missing separator after radar count'

  total_columns=0
  total_levels=0
  rv_valid=0
  rf_echo=0
  rf_no_echo=0

  do n=1,nr
    read(unit,'(A)',iostat=ios) line
    if (ios /= 0 .or. len_trim(line) /= 0) error stop 'Expected blank line before radar header'
    read(unit,'(A)',iostat=ios) line
    if (ios /= 0) error stop 'Missing radar header'

    read(line(1:5),'(A5)',iostat=ios) station_platform
    if (ios /= 0) error stop 'Bad station platform field'
    read(line(8:19),'(A12)',iostat=ios) station_name
    if (ios /= 0) error stop 'Bad station name field'
    read(line(20:27),'(F8.3)',iostat=ios) station_lon
    if (ios /= 0) error stop 'Bad station longitude field'
    read(line(30:37),'(F8.3)',iostat=ios) station_lat
    if (ios /= 0) error stop 'Bad station latitude field'
    read(line(40:47),'(F8.1)',iostat=ios) station_elev
    if (ios /= 0) error stop 'Bad station elevation field'
    read(line(50:68),'(A19)',iostat=ios) date_char
    if (ios /= 0) error stop 'Bad station date field'
    read(line(69:74),'(I6)',iostat=ios) nobs
    if (ios /= 0 .or. nobs < 0) error stop 'Bad station column count'
    read(line(75:80),'(I6)',iostat=ios) nlevels
    if (ios /= 0 .or. nlevels < 1) error stop 'Bad station level count'

    read(unit,'(A)',iostat=ios) line
    if (ios /= 0) error stop 'Missing radar separator'
    read(unit,'(A)',iostat=ios) line
    if (ios /= 0) error stop 'Missing radar field labels'

    do j=1,nobs
      read(unit,'(A12,3X,A19,2X,2(F12.3,2X),F8.1,2X,I6)',iostat=ios) &
        platform, date_char, obs_lat, obs_lon, obs_elev, levels
      if (ios /= 0) then
        write(*,'(A,2I8)') 'Bad column record (radar,column): ',n,j
        error stop 3
      end if
      read(platform(4:6),'(I3)',iostat=ios) fm
      if (ios /= 0 .or. fm /= 128) error stop 'Unsupported/malformed FM platform code'
      if (levels /= nlevels) error stop 'Column level count differs from radar header'

      do k=1,levels
        read(unit,'(3X,F12.1,2(F12.3,I4,F12.3,2X))',iostat=ios) &
          height, rv, rv_qc, rv_error, rf, rf_qc, rf_error
        if (ios /= 0) then
          write(*,'(A,3I8)') 'Bad level record (radar,column,level): ',n,j,k
          error stop 4
        end if
        if (rv_qc == 0 .and. rv /= -888888.0) rv_valid=rv_valid+1
        if (rf_qc == 0 .and. rf /= -888888.0) then
          if (abs(rf + 999.99) < 0.01) then
            rf_no_echo=rf_no_echo+1
          else
            rf_echo=rf_echo+1
          end if
        end if
        total_levels=total_levels+1
      end do
      total_columns=total_columns+1
    end do

    write(*,'(A,A12,A,I0,A,I0)') 'Parsed radar ',station_name, &
      ': columns=',nobs,', levels/column=',nlevels
  end do

  close(unit)
  write(*,'(A,I0)') 'WRFDA-format parse SUCCESS; radars=',nr
  write(*,'(A,I0)') 'Columns=',total_columns
  write(*,'(A,I0)') 'Level records=',total_levels
  write(*,'(A,I0)') 'Usable radial-velocity values=',rv_valid
  write(*,'(A,I0)') 'Usable reflectivity echoes=',rf_echo
  write(*,'(A,I0)') 'Non-precipitating reflectivity sentinels=',rf_no_echo
end program wrfda_radar_reader_check
