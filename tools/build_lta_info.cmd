@echo off
setlocal
pushd "%~dp0.."
call "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars32.bat" >nul
if errorlevel 1 exit /b 1
if not exist build\sdk mkdir build\sdk
set "JUPITER=C:\Tools\lithtech\jupiter-src\repo"
set "OBJECTS=build\tools\tools\lithedit_tool_common.dir\RelWithDebInfo"
cl /nologo /MD /O2 /EHsc /I"%JUPITER%\libs\ltamgr" /I"%JUPITER%\sdk\inc" /Fobuild\sdk\lta_info.obj /Febuild\sdk\lta_info.exe tools\lta_info.cpp "%OBJECTS%\ltafile.obj" "%OBJECTS%\ltacompressedfile.obj" "%OBJECTS%\ltafilebuffer.obj" "%OBJECTS%\ltabitfile.obj" "%OBJECTS%\lzsswindow.obj"
set "RESULT=%ERRORLEVEL%"
popd
exit /b %RESULT%
