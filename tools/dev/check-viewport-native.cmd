@echo off
call "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\Common7\Tools\VsDevCmd.bat" -no_logo -arch=x86
if errorlevel 1 exit /b 1
for %%T in (move_gizmo_math editor_texture live_transform_identity) do (
    cl /nologo /EHsc /std:c++17 /Fobuild/viewport_%%T.obj /Febuild/viewport_%%T.exe tests/test_%%T.cpp
    if errorlevel 1 exit /b 1
    build\viewport_%%T.exe
    if errorlevel 1 exit /b 1
    echo PASS %%T
)
