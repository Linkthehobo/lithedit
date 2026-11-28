#include "viewer_crash.h"

#include <windows.h>
#include <dbghelp.h>

namespace {
wchar_t dumpPath[32768];
LPTOP_LEVEL_EXCEPTION_FILTER previousFilter;
bool installed;
volatile LONG writingDump;

LONG WINAPI CaptureViewerCrash(EXCEPTION_POINTERS* exception)
{
    if (InterlockedCompareExchange(&writingDump, 1, 0) != 0)
        return EXCEPTION_CONTINUE_SEARCH;

    bool saved = false;
    HANDLE dump = CreateFileW(dumpPath, GENERIC_WRITE, 0, nullptr, CREATE_NEW,
                              FILE_ATTRIBUTE_NORMAL, nullptr);
    if (dump != INVALID_HANDLE_VALUE)
    {
        MINIDUMP_EXCEPTION_INFORMATION info{GetCurrentThreadId(), exception, FALSE};
        // MiniDumpNormal includes the thread stacks. ThreadInfo adds thread metadata.
        saved = MiniDumpWriteDump(GetCurrentProcess(), GetCurrentProcessId(), dump,
                                  static_cast<MINIDUMP_TYPE>(MiniDumpNormal | MiniDumpWithThreadInfo),
                                  &info, nullptr, nullptr) != FALSE;
        CloseHandle(dump);
        if (!saved) DeleteFileW(dumpPath);
    }

    const char success[] = "lithedit: unhandled exception, viewer minidump written\r\n";
    const char failure[] = "lithedit: unhandled exception, viewer minidump failed\r\n";
    DWORD written;
    WriteFile(GetStdHandle(STD_ERROR_HANDLE), saved ? success : failure,
              saved ? sizeof(success) - 1 : sizeof(failure) - 1, &written, nullptr);
    return EXCEPTION_EXECUTE_HANDLER;
}
}

void InstallViewerCrashFilter()
{
    const DWORD length = GetEnvironmentVariableW(L"LITHEDIT_DUMP_PATH", dumpPath, ARRAYSIZE(dumpPath));
    if (!installed && length && length < ARRAYSIZE(dumpPath))
    {
        previousFilter = SetUnhandledExceptionFilter(CaptureViewerCrash);
        installed = true;
    }
}

void RemoveViewerCrashFilter()
{
    if (!installed) return;
    SetUnhandledExceptionFilter(previousFilter);
    installed = false;
}
