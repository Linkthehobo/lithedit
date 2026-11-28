using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;

public sealed class HiddenDesktopProcess : IDisposable
{
    private const string DesktopName = "LithEditProbe";
    private const uint DesktopAccess = 0x0043; // READOBJECTS | CREATEWINDOW | ENUMERATE
    private static readonly IntPtr InvalidHandle = new IntPtr(-1);
    private IntPtr desktop;
    public Process Process { get; private set; }

    [StructLayout(LayoutKind.Sequential)]
    private struct SecurityAttributes
    {
        public int Length;
        public IntPtr Descriptor;
        public int Inherit;
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct StartupInfo
    {
        public int Size;
        public string Reserved, Desktop, Title;
        public int X, Y, XSize, YSize, XCount, YCount, Fill, Flags;
        public short ShowWindow, ReservedSize;
        public IntPtr ReservedData, Input, Output, Error;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct ProcessInfo
    {
        public IntPtr Process, Thread;
        public int ProcessId, ThreadId;
    }

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr CreateDesktop(string name, IntPtr device, IntPtr mode,
        uint flags, uint access, IntPtr security);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr OpenDesktop(string name, uint flags, bool inherit, uint access);

    [DllImport("user32.dll")]
    private static extern bool CloseDesktop(IntPtr handle);

    [DllImport("user32.dll")]
    public static extern IntPtr GetForegroundWindow();

    private delegate bool WindowCallback(IntPtr window, IntPtr data);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool EnumDesktopWindows(IntPtr handle, WindowCallback callback, IntPtr data);

    [DllImport("user32.dll")]
    private static extern uint GetWindowThreadProcessId(IntPtr window, out int pid);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr CreateFile(string path, uint access, uint share,
        ref SecurityAttributes security, uint disposition, uint flags, IntPtr template);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool CreateProcess(string application, StringBuilder command,
        IntPtr processSecurity, IntPtr threadSecurity, bool inherit, uint flags,
        IntPtr environment, string directory, ref StartupInfo startup, out ProcessInfo process);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern uint ResumeThread(IntPtr thread);

    [DllImport("kernel32.dll")]
    private static extern bool TerminateProcess(IntPtr process, uint code);

    [DllImport("kernel32.dll")]
    private static extern bool CloseHandle(IntPtr handle);

    [DllImport("kernel32.dll")]
    private static extern IntPtr GetStdHandle(int identifier);

    private static void Require(bool success, string operation)
    {
        if (!success)
        {
            int error = Marshal.GetLastWin32Error();
            throw new Win32Exception(error, operation + ": " + new Win32Exception(error).Message);
        }
    }

    public static HiddenDesktopProcess Start(string exe, string arguments, string directory,
        string stdout, string stderr, string stdin = "NUL", bool inheritPipes = false)
    {
        var child = new HiddenDesktopProcess();
        var security = new SecurityAttributes { Length = Marshal.SizeOf(typeof(SecurityAttributes)), Inherit = 1 };
        IntPtr input = InvalidHandle, output = InvalidHandle, error = InvalidHandle;
        ProcessInfo native = new ProcessInfo();
        try
        {
            child.desktop = CreateDesktop(DesktopName, IntPtr.Zero, IntPtr.Zero, 0, DesktopAccess, IntPtr.Zero);
            Require(child.desktop != IntPtr.Zero, "CreateDesktop");
            if (!inheritPipes)
            {
                input = CreateFile(stdin, 0x80000000, 3, ref security, 3, 0, IntPtr.Zero);
                Require(input != InvalidHandle, "Open stdin");
                output = CreateFile(stdout, 0x40000000, 3, ref security, 2, 0, IntPtr.Zero);
                Require(output != InvalidHandle, "Open stdout");
                error = CreateFile(stderr, 0x40000000, 3, ref security, 2, 0, IntPtr.Zero);
                Require(error != InvalidHandle, "Open stderr");
            }
            var startup = new StartupInfo {
                Size = Marshal.SizeOf(typeof(StartupInfo)), Desktop = @"WinSta0\" + DesktopName,
                Flags = 0x100, Input = input, Output = output, Error = error
            };
            if (inheritPipes)
            {
                startup.Input = GetStdHandle(-10);
                startup.Output = GetStdHandle(-11);
                startup.Error = GetStdHandle(-12);
            }
            // CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS | CREATE_SUSPENDED.
            Require(CreateProcess(exe, new StringBuilder("\"" + exe + "\" " + arguments),
                IntPtr.Zero, IntPtr.Zero, true, 0x08004004, IntPtr.Zero, directory, ref startup, out native),
                "CreateProcess on " + DesktopName);
            child.Process = Process.GetProcessById(native.ProcessId);
            // Keep a process handle before allowing even an immediate exit.
            var processHandle = child.Process.Handle;
            Require(ResumeThread(native.Thread) != uint.MaxValue, "ResumeThread");
            return child;
        }
        catch
        {
            if (native.Process != IntPtr.Zero) TerminateProcess(native.Process, 1);
            child.Dispose();
            throw;
        }
        finally
        {
            if (native.Thread != IntPtr.Zero) CloseHandle(native.Thread);
            if (native.Process != IntPtr.Zero) CloseHandle(native.Process);
            foreach (IntPtr handle in new[] { input, output, error })
                if (handle != InvalidHandle) CloseHandle(handle);
        }
    }

    [DllImport("kernel32.dll")]
    private static extern void SetLastError(uint error);

    private bool HasWindow(IntPtr target)
    {
        bool found = false;
        SetLastError(0);
        bool enumerated = EnumDesktopWindows(target, delegate(IntPtr window, IntPtr data)
        {
            int pid;
            GetWindowThreadProcessId(window, out pid);
            found |= pid == Process.Id;
            return true;
        }, IntPtr.Zero);
        // An empty desktop can return false without setting a last error.
        Require(enumerated || Marshal.GetLastWin32Error() == 0, "EnumDesktopWindows");
        return found;
    }

    public bool HasHiddenWindow() { return HasWindow(desktop); }

    public bool HasDefaultWindow()
    {
        IntPtr target = OpenDesktop("Default", 0, false, 0x41);
        Require(target != IntPtr.Zero, "OpenDesktop(Default)");
        try { return HasWindow(target); }
        finally { CloseDesktop(target); }
    }

    public void Dispose()
    {
        if (Process != null) Process.Dispose();
        if (desktop != IntPtr.Zero)
        {
            CloseDesktop(desktop);
            desktop = IntPtr.Zero;
        }
    }
}
