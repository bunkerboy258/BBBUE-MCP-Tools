#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <cstdio>
#include <cstdlib>
#include <cwchar>
#include <string>
#include <algorithm>

namespace
{
    /** @return 自动释放的 Windows 内核句柄 */
    struct Handle
    {
        HANDLE value = nullptr;

        ~Handle()
        {
            if (value && value != INVALID_HANDLE_VALUE)
            {
                CloseHandle(value);
            }
        }
    };

    /** @param value 命令行参数 @return 遵循 Windows 参数规则的引用文本 */
    std::wstring Quote(const std::wstring& value)
    {
        std::wstring result = L"\"";
        size_t slashes = 0;
        for (wchar_t character : value)
        {
            if (character == L'\\')
            {
                ++slashes;
                continue;
            }
            if (character == L'"')
            {
                result.append(slashes * 2 + 1, L'\\');
                result.push_back(character);
                slashes = 0;
                continue;
            }
            result.append(slashes, L'\\');
            slashes = 0;
            result.push_back(character);
        }
        result.append(slashes * 2, L'\\');
        result.push_back(L'"');
        return result;
    }

    /** @param directory 状态目录 @param result 启动检查退出码 @return 追加一条有界错误日志 */
    void LogFailure(const std::wstring& directory, DWORD result)
    {
        std::wstring path = directory + L"\\supervisor-native.log";
        Handle file{CreateFileW(path.c_str(), GENERIC_WRITE, FILE_SHARE_READ, nullptr,
            OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr)};
        if (file.value == INVALID_HANDLE_VALUE)
        {
            return;
        }
        LARGE_INTEGER length{};
        if (GetFileSizeEx(file.value, &length) && length.QuadPart > 262144)
        {
            SetFilePointer(file.value, 0, nullptr, FILE_BEGIN);
            SetEndOfFile(file.value);
        }
        SetFilePointer(file.value, 0, nullptr, FILE_END);
        SYSTEMTIME now{};
        GetSystemTime(&now);
        char line[160];
        int count = sprintf_s(line, "%04u-%02u-%02uT%02u:%02u:%02uZ service_supervision_retry exit_code=%lu\r\n",
            now.wYear, now.wMonth, now.wDay, now.wHour, now.wMinute, now.wSecond, result);
        DWORD written = 0;
        if (count > 0)
        {
            WriteFile(file.value, line, static_cast<DWORD>(count), &written, nullptr);
        }
    }
}

/** @return 当前用户的轻量独立服务守护进程退出码 */
int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR, int)
{
    if (__argc != 5 || wcscmp(__wargv[1], L"--manifest") || wcscmp(__wargv[3], L"--port"))
    {
        return 2;
    }
    wchar_t* end = nullptr;
    auto port = wcstoul(__wargv[4], &end, 10);
    if (!end || *end || port == 0 || port > 65535)
    {
        return 2;
    }
    std::wstring name = L"Local\\BBBMcpSupervisor_" + std::to_wstring(port);
    Handle mutex{CreateMutexW(nullptr, FALSE, name.c_str())};
    if (!mutex.value)
    {
        return 3;
    }
    if (GetLastError() == ERROR_ALREADY_EXISTS)
    {
        return 0;
    }
    std::wstring path(32768, L'\0');
    auto size = GetModuleFileNameW(nullptr, path.data(), static_cast<DWORD>(path.size()));
    if (!size || size >= path.size())
    {
        return 4;
    }
    path.resize(path.find_last_of(L'\\') + 1);
#ifdef BBB_MCP_FIXTURE
    path += L"BBBMcpServiceFixture.exe";
#else
    path += L"BBBMcpService.exe";
#endif
    std::wstring command = Quote(path);
    for (int i = 1; i < __argc; ++i)
    {
        command += L" " + Quote(__wargv[i]);
    }
    std::wstring state = __wargv[2];
    auto directory = state.substr(0, state.find_last_of(L"\\/"));
    DWORD delay = 250;
    for (;;)
    {
        STARTUPINFOW startup{};
        startup.cb = sizeof(startup);
        PROCESS_INFORMATION process{};
        auto launch = command;
        auto started = GetTickCount64();
        if (!CreateProcessW(path.c_str(), launch.data(), nullptr, nullptr, FALSE, CREATE_NO_WINDOW,
            nullptr, nullptr, &startup, &process))
        {
            LogFailure(directory, GetLastError());
            return 4;
        }
        CloseHandle(process.hThread);
        Handle child{process.hProcess};
        DWORD result = 0;
        if (WaitForSingleObject(child.value, INFINITE) != WAIT_OBJECT_0 || !GetExitCodeProcess(child.value, &result))
        {
            return 5;
        }
        if (result == 0)
        {
            return 0;
        }
        LogFailure(directory, result);
        if (result == 2 || result == 3 || result == 4)
        {
            return static_cast<int>(result);
        }
        delay = GetTickCount64() - started > 30000 ? 250 : std::min(15000UL, delay * 2);
        Sleep(delay);
    }
}
