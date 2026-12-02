$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$env:PROCESSOR_ARCHITECTURE='AMD64'
$vivado='E:/Xilinx/Vivado/2018.3/bin'
python (Join-Path $PSScriptRoot 'make_fft_vectors.py')
if($LASTEXITCODE -ne 0){throw 'Could not generate vectors'}
Push-Location (Join-Path $root 'evidence')
try {
    & "$vivado/xvlog.bat" ../rtl/radar_frame_capture.v ../sim/tb_fft2d.v
    if($LASTEXITCODE -ne 0){throw 'xvlog failed'}
    & "$vivado/xelab.bat" tb_fft2d -s fft_verify
    if($LASTEXITCODE -ne 0){throw 'xelab failed'}
    & "$vivado/xsim.bat" fft_verify --runall --log fft_reference.log
    if($LASTEXITCODE -ne 0 -or @(Select-String -Path fft_reference.log -Pattern FFT_REFERENCE_PASS).Count -ne 11){
        throw 'FFT reference test failed'
    }
} finally {Pop-Location}
